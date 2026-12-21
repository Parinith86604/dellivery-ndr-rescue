from datetime import date
import httpx
import pytest
import respx

from backend.app.agent.orchestrator import ConversationOrchestrator
from backend.app.models import Message, OptOutRecord, ReminderJob, Shipment
from backend.app.safety.guardrails import enforce_outbound_guardrails, violates_no_promise_policy
from backend.app.safety.pii import mask_phone, redact_pii
from backend.app.tms.client import TmsClient
from backend.app.tms.ingestion import ingest_ndr_payload
from backend.app.tms.rate_limiter import KeyRateLimiterRegistry


def _seed_conv(db, awb: str, reason: str, lang: str = "en", brand: str = "Wakefit", phone: str | None = None):
    phone_val = phone or f"98{sum(ord(c) for c in awb) % 100000000:08d}"
    ingest_ndr_payload(
        db,
        {
            "ndr_id": f"NDR-{awb}",
            "awb": awb,
            "brand": brand,
            "reason_code": reason,
            "cod_amount": 799,
            "customer": {"name": "Priya Nair", "phone": phone_val, "preferred_language": lang},
            "address": {"line1": "10 Old St", "city": "Bengaluru", "pincode": "560038"},
        },
    )
    orch = ConversationOrchestrator()
    conv, msgs = orch.start_conversation(db, awb=awb, ndr_id=f"NDR-{awb}", reason_code=reason)
    return orch, conv, msgs


def test_pii_redaction_and_guardrails():
    raw = "Call Priya Nair at +91 9845012345, Flat 302 Shanti Apartments, AWB DLV13ED100000, pin 560038, Bearer tms_abc123"
    redacted = redact_pii(raw, customer_name="Priya Nair")
    assert "9845012345" not in redacted
    assert "Priya Nair" not in redacted
    assert "DLV13ED100000" not in redacted
    assert "560038" not in redacted
    assert "tms_abc123" not in redacted
    assert mask_phone("9845012345") == "98******45"

    assert violates_no_promise_policy("We can give you a 20% discount today") is True
    safe = enforce_outbound_guardrails("We will give you a 20% discount", "en")
    assert "cannot offer any discount" in safe.lower()


@pytest.mark.asyncio
async def test_sunday_scheduling_is_rejected_and_valid_date_succeeds(db_session):
    orch, conv, _ = _seed_conv(db_session, "DLVSUN1", "CUSTOMER_NOT_REACHABLE", "en")
    # Anchor on Saturday 2026-12-26 -> tomorrow (+1) is Sunday 2026-12-27!
    saturday = date(2026, 12, 26)
    writes = []

    with respx.mock() as mock:
        def _reattempt(req: httpx.Request):
            writes.append(req.url.path)
            return httpx.Response(200, json={"awb": "DLVSUN1", "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-28", "slot": "morning"}})

        mock.post("https://tms.test/v1/shipments/DLVSUN1/reattempt").mock(side_effect=_reattempt)
        client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))

        r1 = await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Tomorrow morning please", tms_client=client, today_ist_override=saturday
        )
        assert "sunday" in r1[0].text.lower()
        assert len(writes) == 0  # Sunday MUST NOT schedule!

        # +2 days from Saturday = Monday 2026-12-28 (valid!)
        r2 = await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Day after tomorrow morning works", tms_client=client, today_ist_override=saturday
        )
        assert "2026-12-28" in r2[0].text
        assert len(writes) == 0  # Must wait for confirmation

        r3 = await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Yes, correct", tms_client=client, today_ist_override=saturday
        )
        assert len(writes) == 1
        assert "2026-12-28" in r3[0].text


@pytest.mark.asyncio
async def test_address_rejects_bad_and_unserviceable_pincode_then_confirms(db_session):
    orch, conv, _ = _seed_conv(db_session, "DLVADDR1", "ADDRESS_ISSUE", "hinglish")
    writes = []

    with respx.mock() as mock:
        def _pin(req: httpx.Request):
            p = req.url.path.rsplit("/", 1)[-1]
            return httpx.Response(200, json={"pincode": p, "valid": len(p) == 6, "serviceable": p == "560038"})

        def _addr(req: httpx.Request):
            writes.append(req.content)
            return httpx.Response(200, json={"awb": "DLVADDR1", "status": "NDR", "address": {"line1": "Flat 302, Green Park", "landmark": "SBI ATM", "city": "Bengaluru", "pincode": "560038"}})

        mock.get(url__regex=r"https://tms\.test/v1/pincodes/.*").mock(side_effect=_pin)
        mock.post("https://tms.test/v1/shipments/DLVADDR1/address").mock(side_effect=_addr)
        client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))

        # 5-digit incomplete pincode
        r1 = await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Address galat hai. Flat 302, Green Park, SBI ATM ke paas, pincode 56003", tms_client=client
        )
        assert "56003" in r1[0].text
        assert len(writes) == 0

        # 6-digit unserviceable pincode
        r2 = await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Sorry, 560000 hai", tms_client=client
        )
        assert "serviceable" in r2[0].text.lower()
        assert len(writes) == 0

        # Valid serviceable pincode -> shows confirmation first
        r3 = await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Actually 560038 hai", tms_client=client
        )
        assert "560038" in r3[0].text
        assert "confirm" in r3[0].text.lower()
        assert len(writes) == 0

        # Confirmation triggers write
        await orch.process_customer_message(db_session, conversation_id=conv.id, text="Haan sahi hai", tms_client=client)
        assert len(writes) == 1


@pytest.mark.asyncio
async def test_stop_persists_and_blocks_all_subsequent_messages_and_reminders(db_session):
    orch, conv, _ = _seed_conv(db_session, "DLVSTOP1", "CUSTOMER_NOT_REACHABLE", "en", phone="9845012345")
    with respx.mock() as mock:
        mock.post("https://tms.test/v1/shipments/DLVSTOP1/opt-out").mock(
            return_value=httpx.Response(200, json={"awb": "DLVSTOP1", "status": "NDR", "opted_out": True})
        )
        client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))
        r1 = await orch.process_customer_message(db_session, conversation_id=conv.id, text="STOP", tms_client=client)
        assert len(r1) == 1
        assert "opted out" in r1[0].text.lower()

        # Subsequent customer turn MUST produce 0 outbound messages
        r2 = await orch.process_customer_message(db_session, conversation_id=conv.id, text="Actually deliver tomorrow morning", tms_client=client)
        assert r2 == []

        # Reminder check MUST send 0 messages
        rem = orch.process_no_reply_check(db_session, conversation_id=conv.id, escalate_after_reminder=True)
        assert rem == []
        assert db_session.query(OptOutRecord).filter(OptOutRecord.awb == "DLVSTOP1").count() == 1

        # New NDR/conversation for same customer phone MUST remain opted out
        ingest_ndr_payload(
            db_session,
            {
                "ndr_id": "NDR-STOP-NEW",
                "awb": "DLVSTOP2",
                "brand": "Plum",
                "reason_code": "COD_NOT_READY",
                "customer": {"name": "Priya Nair", "phone": "9845012345", "preferred_language": "en"},
                "address": {"line1": "10 Old St", "city": "Bengaluru", "pincode": "560038"},
            },
        )
        conv2, msgs2 = orch.start_conversation(db_session, awb="DLVSTOP2", ndr_id="NDR-STOP-NEW", reason_code="COD_NOT_READY")
        assert conv2.opted_out is True
        assert msgs2 == []


@pytest.mark.asyncio
async def test_no_reply_single_reminder_and_human_takeover(db_session):
    orch, conv, _ = _seed_conv(db_session, "DLVREM1", "CUSTOMER_NOT_REACHABLE", "hi")
    rem1 = orch.process_no_reply_check(db_session, conversation_id=conv.id, escalate_after_reminder=False)
    assert len(rem1) == 1
    assert db_session.query(ReminderJob).filter(ReminderJob.conversation_id == conv.id).count() == 1

    # Second call must NOT send another reminder; escalate hands to ops
    rem2 = orch.process_no_reply_check(db_session, conversation_id=conv.id, escalate_after_reminder=True)
    assert rem2 == []
    db_session.refresh(conv)
    assert conv.status == "handed_to_ops"
    assert db_session.query(Message).filter(Message.conversation_id == conv.id, Message.is_reminder.is_(True)).count() == 1


@pytest.mark.asyncio
async def test_duplicate_reschedule_prevention_and_out_of_range_dates(db_session):
    orch, conv, _ = _seed_conv(db_session, "DLVDUPRE1", "FUTURE_DELIVERY_REQUESTED", "en")
    monday = date(2026, 12, 21)
    writes = []

    with respx.mock() as mock:
        def _reattempt(req: httpx.Request):
            writes.append(req.content)
            return httpx.Response(
                200,
                json={"awb": "DLVDUPRE1", "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-22", "slot": "evening"}},
            )

        mock.post("https://tms.test/v1/shipments/DLVDUPRE1/reattempt").mock(side_effect=_reattempt)
        client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))

        # +5 days out of range MUST be rejected
        r_bad = await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Come in 5 days evening", tms_client=client, today_ist_override=monday
        )
        assert "3 days" in r_bad[0].text
        assert len(writes) == 0

        # Valid tomorrow evening + confirm
        await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Tomorrow evening works", tms_client=client, today_ist_override=monday
        )
        await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Yes, correct", tms_client=client, today_ist_override=monday
        )
        assert len(writes) == 1

        # Repeating confirmation or asking again must NOT trigger a second TMS write
        r_repeat = await orch.process_customer_message(
            db_session, conversation_id=conv.id, text="Yes, correct", tms_client=client, today_ist_override=monday
        )
        assert len(writes) == 1
        assert "already confirmed" in r_repeat[0].text.lower()


@pytest.mark.asyncio
async def test_prepaid_rto_abuse_offtopic_and_multilingual_scripts(db_session):
    # 1. Tamil native script reattempt & confirmation
    orch, conv_ta, msgs_ta = _seed_conv(db_session, "DLVTA1", "CUSTOMER_NOT_REACHABLE", "ta")
    assert any("\u0b80" <= ch <= "\u0bff" for ch in msgs_ta[0].text)

    # 2. Hindi Devanagari script abuse -> close politely, zero writes
    _, conv_hi, msgs_hi = _seed_conv(db_session, "DLVHI1", "CUSTOMER_REFUSED", "hi")
    assert any("\u0900" <= ch <= "\u097f" for ch in msgs_hi[0].text)
    r_abuse = await orch.process_customer_message(db_session, conversation_id=conv_hi.id, text="तुम लोग बेकार हो, परेशान मत करो।")
    assert any("\u0900" <= ch <= "\u097f" for ch in r_abuse[0].text)
    db_session.refresh(conv_hi)
    assert conv_hi.status == "handed_to_ops"
    assert conv_hi.needs_human is True

    # 3. Off-topic redirect without answering cricket score
    _, conv_off, _ = _seed_conv(db_session, "DLVOFF1", "CUSTOMER_NOT_REACHABLE", "en")
    r_off = await orch.process_customer_message(db_session, conversation_id=conv_off.id, text="What is the cricket score today?")
    assert "delivery" in r_off[0].text.lower()
    assert "score" not in r_off[0].text.lower()

    # 4. RTO requires confirmation before writing
    _, conv_rto, _ = _seed_conv(db_session, "DLVRTO1", "CUSTOMER_REFUSED", "en")
    rto_writes = []
    with respx.mock() as mock:
        mock.post("https://tms.test/v1/shipments/DLVRTO1/rto").mock(
            side_effect=lambda req: (rto_writes.append(1), httpx.Response(200, json={"awb": "DLVRTO1", "status": "RTO_CONFIRMED"}))[1]
        )
        client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))
        r_rto1 = await orch.process_customer_message(db_session, conversation_id=conv_rto.id, text="I never ordered this. Cancel it.", tms_client=client)
        assert "confirm" in r_rto1[0].text.lower()
        assert len(rto_writes) == 0
        await orch.process_customer_message(db_session, conversation_id=conv_rto.id, text="Yes, correct", tms_client=client)
        assert len(rto_writes) == 1

