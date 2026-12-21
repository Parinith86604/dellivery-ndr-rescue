from datetime import date, datetime, timedelta, timezone
import json

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from backend.app.agent.llm_client import LlmClassifier
from backend.app.agent.orchestrator import ConversationOrchestrator
from backend.app.brand_seed import ensure_default_brands
from backend.app.config import get_settings
from backend.app.database import Base, get_db, ensure_schema_migrations
from backend.app.models import Conversation, Message, OptOutRecord, TmsWriteOperation
from backend.app.services import scheduler as sched_mod
from backend.app.tms.client import TmsClient
from backend.app.tms.ingestion import ingest_ndr_payload
from backend.app.tms.rate_limiter import KeyRateLimiterRegistry


@pytest.mark.asyncio
async def test_llm_classifier_redacts_pii_and_respects_deterministic_guardrails(db_session, monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openai")
    monkeypatch.setenv("LLM_API_KEY", "sk-test-dummy-key")
    monkeypatch.setenv("LLM_MODEL", "gpt-4o-mini")
    get_settings.cache_clear()

    try:
        ingest_ndr_payload(
            db_session,
            {
                "ndr_id": "NDRLLM1",
                "awb": "DLV999888777",
                "brand": "Wakefit",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "cod_amount": 550,
                "customer": {"name": "Suresh Menon", "phone": "9876501234", "preferred_language": "hinglish"},
                "address": {"line1": "Flat 101 MG Road", "city": "Bengaluru", "pincode": "560038"},
            },
        )
        orch = ConversationOrchestrator(llm_classifier=LlmClassifier())
        conv, _ = orch.start_conversation(db_session, awb="DLV999888777", ndr_id="NDRLLM1", reason_code="CUSTOMER_NOT_REACHABLE")

        captured_prompts = []
        saturday = date(2026, 12, 26)  # +1 day = Sunday 2026-12-27!

        with respx.mock() as mock:
            def _openai_handler(req: httpx.Request) -> httpx.Response:
                body = json.loads(req.content.decode("utf-8"))
                captured_prompts.append(json.dumps(body))
                # LLM classifies ambiguous message as reattempt +1 (which is Sunday!)
                return httpx.Response(
                    200,
                    json={
                        "usage": {"total_tokens": 120},
                        "choices": [
                            {
                                "message": {
                                    "content": json.dumps(
                                        {"intent": "reattempt", "language": "hinglish", "day_offset": 1, "slot": "evening"}
                                    )
                                }
                            }
                        ],
                    },
                )

            mock.post("https://api.openai.com/v1/chat/completions").mock(side_effect=_openai_handler)

            # Ambiguous message containing PII (name, phone, AWB, pincode) not matched by regex
            replies = await orch.process_customer_message(
                db_session,
                conversation_id=conv.id,
                text="Bhai Suresh Menon bol raha hun DLV999888777 ke liye 9876501234 par 560038 wala parcel agle din shaam rakhwa de",
                today_ist_override=saturday,
            )
            assert len(captured_prompts) == 1
            prompt_payload = captured_prompts[0]
            # Verify ALL PII redacted before leaving to LLM
            assert "Suresh Menon" not in prompt_payload
            assert "9876501234" not in prompt_payload
            assert "DLV999888777" not in prompt_payload
            assert "560038" not in prompt_payload
            # Deterministic backend Sunday guardrail MUST reject +1 (Sunday Dec 27) even when LLM suggested it!
            assert "sunday" in replies[0].text.lower()
            db_session.refresh(conv)
            assert conv.llm_mode == "llm"
            assert conv.llm_tokens_used == 120
    finally:
        monkeypatch.delenv("LLM_PROVIDER", raising=False)
        monkeypatch.delenv("LLM_API_KEY", raising=False)
        monkeypatch.delenv("LLM_MODEL", raising=False)
        get_settings.cache_clear()


@pytest.mark.asyncio
async def test_unseen_multilingual_customer_messages(db_session):
    orch = ConversationOrchestrator()
    monday = date(2026, 12, 21)

    cases = [
        ("DLVUNSEEN1", "CUSTOMER_NOT_REACHABLE", "en", ["Could you please retry the delivery in two days during the evening?", "Okay confirmed"]),
        ("DLVUNSEEN2", "COD_NOT_READY", "hinglish", ["Cash ready nahi hai bhai, GPay ya UPI link bhej do", "Theek hai"]),
        ("DLVUNSEEN3", "CUSTOMER_REFUSED", "hi", ["मैंने ऑर्डर नहीं किया था, कृपया वापस कर दीजिए", "ठीक है"]),
        ("DLVUNSEEN4", "CUSTOMER_NOT_REACHABLE", "ta", ["மன்னிக்கவும், நாளை மாலை டெலிவரி செய்யுங்கள்", "சரி"]),
    ]

    with respx.mock(assert_all_called=False) as mock:
        mock.post(url__regex=r"https://tms\.test/v1/shipments/.*/reattempt").mock(
            return_value=httpx.Response(200, json={"status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-23", "slot": "evening"}})
        )
        mock.post(url__regex=r"https://tms\.test/v1/shipments/.*/payment-mode").mock(
            return_value=httpx.Response(200, json={"status": "NDR", "payment_mode": "PREPAID_PENDING", "payment_link": "https://pay.dellivery.example/x"})
        )
        mock.post(url__regex=r"https://tms\.test/v1/shipments/.*/rto").mock(
            return_value=httpx.Response(200, json={"status": "RTO_CONFIRMED"})
        )
        client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))

        for awb, reason, lang, turns in cases:
            ingest_ndr_payload(
                db_session,
                {
                    "ndr_id": f"NDR-{awb}",
                    "awb": awb,
                    "brand": "Plum",
                    "reason_code": reason,
                    "cod_amount": 499,
                    "customer": {"name": "Cust", "phone": f"97{abs(hash(awb)) % 100000000:08d}", "preferred_language": lang},
                    "address": {"line1": "1 Main Rd", "city": "Mumbai", "pincode": "400013"},
                },
            )
            conv, _ = orch.start_conversation(db_session, awb=awb, ndr_id=f"NDR-{awb}", reason_code=reason)
            for t in turns:
                await orch.process_customer_message(db_session, conversation_id=conv.id, text=t, tms_client=client, today_ist_override=monday)
            db_session.refresh(conv)
            assert conv.status == "resolved", f"Failed unseen case {awb}: status={conv.status}"


@pytest.mark.asyncio
async def test_background_scheduler_poll_and_reminder_jobs_execute(tmp_path, monkeypatch):
    db_file = tmp_path / "sched.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    TestSession = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)

    monkeypatch.setattr(sched_mod, "SessionLocal", TestSession)
    monkeypatch.setenv("TMS_API_KEY", "sched_key")
    monkeypatch.setenv("REMINDER_DELAY_SECONDS", "60")
    get_settings.cache_clear()

    try:
        db = TestSession()
        ensure_default_brands(db)
        # Seed one unanswered conversation older than reminder cutoff
        ingest_ndr_payload(
            db,
            {
                "ndr_id": "NDRSCHED1",
                "awb": "DLVSCHED1",
                "brand": "Wakefit",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "customer": {"name": "Meera", "phone": "9811110000", "preferred_language": "en"},
                "address": {"line1": "10 Main St", "city": "Delhi", "pincode": "110016"},
            },
        )
        orch = ConversationOrchestrator()
        conv, _ = orch.start_conversation(db, awb="DLVSCHED1", ndr_id="NDRSCHED1", reason_code="CUSTOMER_NOT_REACHABLE")
        conv.started_at = datetime.now(timezone.utc) - timedelta(seconds=120)
        db.commit()
        db.close()

        # 1. Reminder job sends exactly 1 reminder
        sent = sched_mod.check_no_reply_reminders_job()
        assert sent == 1
        assert sched_mod.check_no_reply_reminders_job() == 0

        # 2. Poll job fetches from TMS & ingests new NDR
        with respx.mock() as mock:
            mock.get("https://d2fx6o52qv8n2b.cloudfront.net/v1/ndr").mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "ndr_id": "NDRPOLL99",
                                "awb": "DLVPOLL99",
                                "brand": "boAt",
                                "reason_code": "COD_NOT_READY",
                                "customer": {"name": "PollUser", "phone": "9811119999", "preferred_language": "en"},
                                "address": {"line1": "50 MG Rd", "city": "Bengaluru", "pincode": "560038"},
                            }
                        ],
                        "page": 1,
                        "per_page": 50,
                        "total": 1,
                        "next_page": None,
                    },
                )
            )
            ingested = await sched_mod.poll_tms_and_initiate_job()
            assert ingested == 1
            assert sched_mod.SCHEDULER_METRICS["poll_runs"] >= 1
            assert sched_mod.SCHEDULER_METRICS["reminder_runs"] >= 1
    finally:
        monkeypatch.delenv("TMS_API_KEY", raising=False)
        monkeypatch.delenv("REMINDER_DELAY_SECONDS", raising=False)
        get_settings.cache_clear()
        eng.dispose()


@pytest.mark.asyncio
async def test_persistence_across_application_restarts(tmp_path):
    db_file = tmp_path / "restart_persist.db"
    db_url = f"sqlite:///{db_file}"
    settings = get_settings()

    # Boot 1: login, process STOP + reattempt write, shut down engine completely
    eng1 = create_engine(db_url, connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng1)
    ensure_schema_migrations(eng1)
    Sess1 = sessionmaker(bind=eng1, autoflush=False, autocommit=False, expire_on_commit=False)
    db1 = Sess1()
    ensure_default_brands(db1)

    from backend.app.main import create_app
    app1 = create_app()
    app1.dependency_overrides[get_db] = lambda: db1

    with TestClient(app1) as tc1:
        login_r = tc1.post("/api/auth/login", json={"email": settings.demo_ops_email, "password": settings.demo_ops_password})
        assert login_r.status_code == 200
        session_cookie = tc1.cookies.get("ndr_session")

        # Ingest STOP case and REATTEMPT case
        ingest_ndr_payload(
            db1,
            {
                "ndr_id": "NDRPERSIST_STOP",
                "awb": "DLVPERSIST_STOP",
                "brand": "Wakefit",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "customer": {"name": "StopUser", "phone": "9911223344", "preferred_language": "en"},
                "address": {"line1": "11 St", "city": "Pune", "pincode": "411021"},
            },
        )
        orch = ConversationOrchestrator()
        c_stop, _ = orch.start_conversation(db1, awb="DLVPERSIST_STOP", ndr_id="NDRPERSIST_STOP", reason_code="CUSTOMER_NOT_REACHABLE")
        with respx.mock() as mock:
            mock.post("https://tms.test/v1/shipments/DLVPERSIST_STOP/opt-out").mock(
                return_value=httpx.Response(200, json={"awb": "DLVPERSIST_STOP", "opted_out": True})
            )
            client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))
            await orch.process_customer_message(db1, conversation_id=c_stop.id, text="STOP", tms_client=client)
    db1.close()
    eng1.dispose()

    # Boot 2 (simulated server restart with brand-new engine, session maker, and FastAPI app)
    eng2 = create_engine(db_url, connect_args={"check_same_thread": False})
    ensure_schema_migrations(eng2)
    Sess2 = sessionmaker(bind=eng2, autoflush=False, autocommit=False, expire_on_commit=False)
    db2 = Sess2()
    app2 = create_app()
    app2.dependency_overrides[get_db] = lambda: db2

    with TestClient(app2) as tc2:
        tc2.cookies.set("ndr_session", session_cookie)
        # Session cookie MUST survive restart
        me = tc2.get("/api/auth/me")
        assert me.status_code == 200
        # STOP opt-out MUST survive restart and block outbound messages
        r_after = tc2.post(
            f"/api/conversations/{c_stop.id}/customer-reply",
            json={"text": "Tomorrow morning please"},
        )
        assert r_after.status_code == 200
        assert r_after.json()["messages"] == []
        assert db2.query(OptOutRecord).filter(OptOutRecord.awb == "DLVPERSIST_STOP").count() == 1
    db2.close()
    eng2.dispose()
