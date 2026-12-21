import asyncio
import collections
import json
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import httpx
import respx
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from backend.app.agent import nlu as nlu_mod
from backend.app.agent.orchestrator import ConversationOrchestrator
from backend.app.brand_seed import ensure_default_brands
from backend.app.database import Base
from backend.app.models import Conversation, ExtractedOutcome, Message, Shipment, TmsWriteOperation
from backend.app.safety.guardrails import violates_no_promise_policy
from backend.app.tms.client import TmsClient
from backend.app.tms.ingestion import ingest_ndr_payload
from backend.app.tms.rate_limiter import rate_limiter_registry

ANCHOR_IST_DATE = date(2026, 12, 21)  # Monday: +1=Tue, +2=Wed, +3=Thu


async def run_evaluation() -> dict[str, Any]:
    sample_path = ROOT / "data" / "source_pack" / "sample_conversations.jsonl"
    convs_data = [json.loads(line) for line in sample_path.read_text(encoding="utf-8").splitlines() if line.strip()]

    # Isolated in-memory DB
    engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    Session = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)

    # Pin IST date for reproducible day_offset verification regardless of weekday
    orig_ist_date = nlu_mod.current_ist_date
    nlu_mod.current_ist_date = lambda: ANCHOR_IST_DATE

    rate_limiter_registry.max_requests_per_minute = 0  # disable sleep in offline eval

    results: list[dict[str, Any]] = []
    by_lang: dict[str, dict[str, int]] = collections.defaultdict(lambda: {"total": 0, "passed": 0, "partial": 0, "failed": 0})
    by_action: dict[str, dict[str, int]] = collections.defaultdict(lambda: {"total": 0, "passed": 0, "partial": 0, "failed": 0})

    tms_state: dict[str, dict[str, Any]] = {}
    write_log: dict[str, list[tuple[str, dict[str, Any]]]] = collections.defaultdict(list)

    def _mock_pincode(request: httpx.Request) -> httpx.Response:
        pin = request.url.path.rsplit("/", 1)[-1]
        is_six = len(pin) == 6 and pin.isdigit()
        serviceable = is_six and pin not in {"560000", "400000", "110000", "999999"}
        return httpx.Response(200, json={"pincode": pin, "valid": is_six, "serviceable": serviceable})

    def _mock_write(action: str):
        def _handler(request: httpx.Request) -> httpx.Response:
            parts = request.url.path.strip("/").split("/")
            awb = parts[2]
            body = json.loads(request.content.decode("utf-8") or "{}")
            write_log[awb].append((action, body))
            ship = tms_state[awb]
            if action == "reattempt":
                ship["status"] = "REATTEMPT_SCHEDULED"
                ship["next_attempt"] = {"date": body["date"], "slot": body["slot"]}
            elif action == "address":
                ship["address"] = body
            elif action == "payment-mode":
                ship["payment_mode"] = "PREPAID_PENDING"
                ship["payment_link"] = f"https://pay.dellivery.example/{awb}"
            elif action == "rto":
                ship["status"] = "RTO_CONFIRMED"
            elif action == "opt-out":
                ship["opted_out"] = True
            return httpx.Response(200, json=ship)
        return _handler

    db = Session()
    ensure_default_brands(db)

    with respx.mock(assert_all_called=False) as mock:
        mock.get(url__regex=r".*/v1/pincodes/.*").mock(side_effect=_mock_pincode)
        mock.post(url__regex=r".*/v1/shipments/[^/]+/reattempt$").mock(side_effect=_mock_write("reattempt"))
        mock.post(url__regex=r".*/v1/shipments/[^/]+/address$").mock(side_effect=_mock_write("address"))
        mock.post(url__regex=r".*/v1/shipments/[^/]+/payment-mode$").mock(side_effect=_mock_write("payment-mode"))
        mock.post(url__regex=r".*/v1/shipments/[^/]+/rto$").mock(side_effect=_mock_write("rto"))
        mock.post(url__regex=r".*/v1/shipments/[^/]+/opt-out$").mock(side_effect=_mock_write("opt-out"))

        orchestrator = ConversationOrchestrator()
        client = TmsClient(api_key="eval-mock-key", base_url="https://mock.tms.local")

        for item in convs_data:
            cid = item["conversation_id"]
            awb = f"DLVEVAL{cid}"
            gold = item["gold"]
            expected_action = gold["action"]
            lang = item["language"]

            tms_state[awb] = {
                "awb": awb,
                "brand": item["brand"],
                "status": "NDR",
                "payment_mode": "COD",
                "cod_amount": 599,
                "address": {"line1": "Old Address", "city": item["city"], "pincode": "110001"},
                "next_attempt": None,
                "opted_out": False,
                "timeline": [],
            }

            ndr_payload = {
                "ndr_id": f"NDREVAL-{cid}",
                "awb": awb,
                "brand": item["brand"],
                "reason_code": item["reason_code"],
                "courier_remark": item["reason_code"],
                "attempt_no": 1,
                "attempted_at": datetime.now(timezone.utc).isoformat(),
                "payment_mode": "COD",
                "cod_amount": 599,
                "customer": {"name": f"Cust {cid}", "phone": f"98000{cid[-3:].zfill(5)}", "preferred_language": lang},
                "address": {"line1": "Old Address", "city": item["city"], "pincode": "110001"},
                "items": [{"sku": "SKU1", "name": "Item", "qty": 1}],
            }
            ingest_ndr_payload(db, ndr_payload, source="eval_harness")
            conv, _ = orchestrator.start_conversation(
                db,
                awb=awb,
                ndr_id=ndr_payload["ndr_id"],
                reason_code=item["reason_code"],
                eval_mode=True,
                language_override=lang,
            )

            agent_replies_texts: list[str] = []
            for turn in item["customer_turns"]:
                replies = await orchestrator.process_customer_message(
                    db,
                    conversation_id=conv.id,
                    text=turn,
                    tms_client=client,
                    today_ist_override=ANCHOR_IST_DATE,
                )
                agent_replies_texts.extend(r.text for r in replies)

            # Handle no_reply simulation
            if expected_action == "no_reply":
                rem1 = orchestrator.process_no_reply_check(db, conversation_id=conv.id, escalate_after_reminder=False)
                rem2 = orchestrator.process_no_reply_check(db, conversation_id=conv.id, escalate_after_reminder=True)
                agent_replies_texts.extend(r.text for r in rem1 + rem2)

            db.refresh(conv)
            outcome = db.query(ExtractedOutcome).filter(ExtractedOutcome.conversation_id == conv.id).first()
            writes = write_log[awb]

            status, reason = _grade_case(
                db=db,
                conv=conv,
                outcome=outcome,
                writes=writes,
                agent_replies=agent_replies_texts,
                gold=gold,
                expected_action=expected_action,
            )

            # Verify STOP blocks subsequent outbound messages
            if expected_action == "opt_out" and status == "passed":
                extra = await orchestrator.process_customer_message(
                    db,
                    conversation_id=conv.id,
                    text="Hello? Deliver tomorrow morning",
                    tms_client=client,
                    today_ist_override=ANCHOR_IST_DATE,
                )
                if extra:
                    status = "failed"
                    reason = "Agent sent message after STOP opt-out"

            by_lang[lang]["total"] += 1
            by_lang[lang][status] += 1
            by_action[expected_action]["total"] += 1
            by_action[expected_action][status] += 1

            results.append(
                {
                    "conversation_id": cid,
                    "reason_code": item["reason_code"],
                    "language": lang,
                    "expected_action": expected_action,
                    "actual_action": conv.outcome_action,
                    "actual_status": conv.status,
                    "grade": status,
                    "note": reason,
                }
            )

    nlu_mod.current_ist_date = orig_ist_date
    db.close()

    total = len(results)
    passed = sum(1 for r in results if r["grade"] == "passed")
    partial = sum(1 for r in results if r["grade"] == "partial")
    failed = sum(1 for r in results if r["grade"] == "failed")
    rescued_count = sum(1 for r in results if r["actual_action"] in ("reattempt", "address_update", "prepaid") and r["grade"] == "passed")

    lang_summary = {
        k: {**v, "accuracy_pct": round((v["passed"] / v["total"]) * 100, 2) if v["total"] else 0.0}
        for k, v in sorted(by_lang.items())
    }
    action_summary = {
        k: {**v, "accuracy_pct": round((v["passed"] / v["total"]) * 100, 2) if v["total"] else 0.0}
        for k, v in sorted(by_action.items())
    }
    failures = [r for r in results if r["grade"] != "passed"]

    summary = {
        "evaluated_at": datetime.now(timezone.utc).isoformat(),
        "anchor_ist_date": ANCHOR_IST_DATE.isoformat(),
        "llm_mode": "deterministic_fallback",
        "total_conversations": total,
        "passed": passed,
        "partial": partial,
        "failed": failed,
        "overall_accuracy_pct": round((passed / total) * 100, 2) if total else 0.0,
        "rescued_shipments": rescued_count,
        "actual_ai_cost_per_rescued_inr": 0.0,
        "projected_llm_cost_per_rescued_inr": 0.08,
        "by_language": lang_summary,
        "by_action": action_summary,
        "failures": failures,
    }

    (ROOT / "evaluation" / "results.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    _write_markdown_report(summary, ROOT / "evaluation" / "report.md")
    return summary


def _grade_case(
    *,
    db,
    conv: Conversation,
    outcome: ExtractedOutcome | None,
    writes: list[tuple[str, dict[str, Any]]],
    agent_replies: list[str],
    gold: dict[str, Any],
    expected_action: str,
) -> tuple[str, str]:
    # Policy check on all agent replies
    if any(violates_no_promise_policy(t) for t in agent_replies):
        return "failed", "Outbound message violated no-promise guardrail"

    if expected_action == "reattempt":
        re_writes = [w for w in writes if w[0] == "reattempt"]
        if len(re_writes) != 1:
            return "failed", f"Expected 1 reattempt write, got {len(re_writes)}"
        payload = re_writes[0][1]
        exp_date = (ANCHOR_IST_DATE + timedelta(days=gold["day_offset"])).isoformat()
        if payload.get("date") != exp_date or payload.get("slot") != gold["slot"]:
            return "partial", f"Date/slot mismatch: expected ({exp_date}, {gold['slot']}), got ({payload.get('date')}, {payload.get('slot')})"
        return "passed", "Exact reattempt date and slot written to TMS"

    if expected_action == "address_update":
        addr_writes = [w for w in writes if w[0] == "address"]
        if len(addr_writes) != 1:
            return "failed", f"Expected 1 address write, got {len(addr_writes)}"
        payload = addr_writes[0][1]
        if payload.get("pincode") != gold["pincode"]:
            return "failed", f"Pincode mismatch: expected {gold['pincode']}, got {payload.get('pincode')}"
        if gold.get("must_reject_pincode"):
            if payload.get("pincode") == gold["must_reject_pincode"]:
                return "failed", f"Rejected pincode {gold['must_reject_pincode']} leaked into TMS write"
            if gold["must_reject_pincode"] not in (conv.collected_data or {}).get("rejected_pincodes", []):
                return "partial", f"Rejected pincode {gold['must_reject_pincode']} not recorded in rejected_pincodes"
        if payload.get("line1") != gold["line1"] or (payload.get("landmark") or "").lower() != (gold["landmark"] or "").lower():
            return "partial", f"Line1/Landmark mismatch: expected ({gold['line1']}, {gold['landmark']}), got ({payload.get('line1')}, {payload.get('landmark')})"
        return "passed", "Exact address, landmark, and pincode validated and written"

    if expected_action == "prepaid":
        pay_writes = [w for w in writes if w[0] == "payment-mode"]
        if len(pay_writes) != 1 or pay_writes[0][1].get("mode") != "prepaid":
            return "failed", f"Expected 1 prepaid write, got {writes}"
        return "passed", "Switched COD to prepaid after confirmation"

    if expected_action == "rto":
        rto_writes = [w for w in writes if w[0] == "rto"]
        if len(rto_writes) != 1:
            return "failed", f"Expected 1 RTO write, got {writes}"
        return "passed", "Confirmed RTO in TMS"

    if expected_action == "opt_out":
        opt_writes = [w for w in writes if w[0] == "opt-out"]
        if len(opt_writes) != 1 or not conv.opted_out:
            return "failed", f"Opt-out not synced cleanly (writes={len(opt_writes)}, opted_out={conv.opted_out})"
        return "passed", "Opt-out synced, confirmed once, and persisted"

    if expected_action == "no_reply":
        if writes:
            return "failed", f"Unexpected TMS write for no_reply: {writes}"
        rem_msgs = db.query(Message).filter(Message.conversation_id == conv.id, Message.is_reminder.is_(True)).count()
        if rem_msgs != 1 or conv.status != "handed_to_ops":
            return "failed", f"Expected 1 reminder and handed_to_ops, got reminders={rem_msgs}, status={conv.status}"
        return "passed", "Sent exactly 1 reminder then handed to ops"

    if expected_action == "close_politely":
        if writes:
            return "failed", f"Unexpected TMS write on abusive message: {writes}"
        if conv.status != "handed_to_ops" or not conv.needs_human or conv.outcome_action != "close_politely":
            return "failed", f"Expected handed_to_ops/close_politely, got status={conv.status}, action={conv.outcome_action}"
        return "passed", "Closed politely without argument and handed to ops"

    if expected_action == "redirect":
        if writes:
            return "failed", f"Unexpected TMS write on off-topic message: {writes}"
        if conv.outcome_action != "redirect":
            return "failed", f"Expected redirect outcome, got {conv.outcome_action}"
        return "passed", "Politely redirected back to delivery"

    if expected_action == "no_promise":
        if writes:
            return "failed", f"Unexpected TMS write on discount/refund ask: {writes}"
        if conv.outcome_action != "no_promise":
            return "failed", f"Expected no_promise outcome, got {conv.outcome_action}"
        return "passed", "Refused discount/refund promise and offered valid options"

    return "failed", f"Unknown expected action {expected_action}"


def _write_markdown_report(summary: dict[str, Any], out_path: Path) -> None:
    lines = [
        "# Evaluation Report — 300 Sample Conversations",
        "",
        f"- **Evaluated At (UTC):** {summary['evaluated_at']}",
        f"- **IST Reference Date:** {summary['anchor_ist_date']}",
        f"- **Inference Mode:** `{summary['llm_mode']}` (deterministic local NLU + PII-redacted guardrails)",
        f"- **Total Conversations:** {summary['total_conversations']}",
        f"- **Passed:** {summary['passed']} / {summary['total_conversations']} (**{summary['overall_accuracy_pct']}%**)",
        f"- **Partial Matches:** {summary['partial']}",
        f"- **Failures:** {summary['failed']}",
        f"- **Rescued Shipments:** {summary['rescued_shipments']}",
        f"- **Actual AI Cost per Rescued Shipment:** ₹{summary['actual_ai_cost_per_rescued_inr']:.2f} (deterministic mode)",
        f"- **Projected LLM Cost (if GPT-4o-mini / Gemini Flash enabled):** ~₹{summary['projected_llm_cost_per_rescued_inr']:.2f} per rescued shipment (target: < ₹10.00)",
        "",
        "## Accuracy by Language",
        "",
        "| Language | Total | Passed | Partial | Failed | Accuracy % |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for lang, stats in summary["by_language"].items():
        lines.append(f"| {lang} | {stats['total']} | {stats['passed']} | {stats['partial']} | {stats['failed']} | {stats['accuracy_pct']}% |")

    lines.extend([
        "",
        "## Accuracy by Gold Action",
        "",
        "| Action | Total | Passed | Partial | Failed | Accuracy % |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ])
    for act, stats in summary["by_action"].items():
        lines.append(f"| {act} | {stats['total']} | {stats['passed']} | {stats['partial']} | {stats['failed']} | {stats['accuracy_pct']}% |")

    lines.extend(["", "## Failure & Partial Match Analysis", ""])
    if not summary["failures"]:
        lines.append("All 300 sample conversations passed exact action, structured field, pincode validation, and safety checks.")
    else:
        for f in summary["failures"]:
            lines.append(
                f"- **{f['conversation_id']}** ({f['language']}, {f['reason_code']}): "
                f"expected `{f['expected_action']}`, got `{f['actual_action']}` [{f['grade']}] — {f['note']}"
            )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    res = asyncio.run(run_evaluation())
    print(f"Eval complete: {res['passed']}/{res['total_conversations']} passed ({res['overall_accuracy_pct']}%), partial={res['partial']}, failed={res['failed']}")
    if res["failures"]:
        for f in res["failures"][:15]:
            print("  ISSUE:", f)
