import asyncio
import json
import logging
import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..agent.orchestrator import ConversationOrchestrator
from ..config import get_settings
from ..database import get_db
from ..models import (
    BrandConfig,
    Conversation,
    Customer,
    ExtractedOutcome,
    HumanOperatorAction,
    Message,
    NdrEvent,
    OptOutRecord,
    Shipment,
    ShipmentTimeline,
    TmsWriteOperation,
)
from ..safety.auth import OperatorContext, require_operator, verify_webhook_secret
from ..safety.crypto import decrypt_eval_tms_api_key
from ..schemas import (
    BrandConfigUpdate,
    CreateSandboxNdrRequest,
    CustomerReplyRequest,
    DashboardMetrics,
    OperatorActionRequest,
    TmsSyncRequest,
)
from ..services.scheduler import SCHEDULER_METRICS, scheduler
from ..tms.client import TmsApiError, TmsClient
from ..tms.ingestion import batch_ingest_ndrs_and_start_conversations, ingest_ndr_payload

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api", tags=["ops"], dependencies=[Depends(require_operator)])
webhook_router = APIRouter(prefix="/api", tags=["webhooks"], dependencies=[Depends(verify_webhook_secret)])

# Runtime override for demo sandbox provisioning without restarting server
_RUNTIME_TMS_KEY: str | None = None


def _active_tms_key() -> str:
    return _RUNTIME_TMS_KEY or get_settings().tms_api_key


@router.get("/metrics", response_model=DashboardMetrics)
def get_dashboard_metrics(db: Session = Depends(get_db)):
    total_ndrs = db.query(func.count(NdrEvent.id)).scalar() or 0
    convs = db.query(Conversation).all()
    simulated_sessions = len(convs)

    # Distinguish actual external WhatsApp delivery from simulated web/eval chat activity
    external_whatsapp_delivered = sum(1 for c in convs if getattr(c, "channel", "web_simulator") == "whatsapp_external")
    customer_replied = sum(1 for c in convs if c.last_customer_reply_at is not None)

    # Only count rescues & resolutions when the matching TMS write operation is confirmed succeeded/reconciled
    confirmed_writes = (
        db.query(TmsWriteOperation)
        .filter(TmsWriteOperation.status.in_(["succeeded", "reconciled"]))
        .all()
    )
    confirmed_by_conv: dict[str, set[str]] = {}
    confirmed_by_awb: dict[str, set[str]] = {}
    for w in confirmed_writes:
        if w.conversation_id:
            confirmed_by_conv.setdefault(w.conversation_id, set()).add(w.action_type)
        confirmed_by_awb.setdefault(w.awb, set()).add(w.action_type)

    action_to_write = {
        "reattempt": "reattempt",
        "address_update": "address",
        "prepaid": "payment-mode",
        "rto": "rto",
        "opt_out": "opt-out",
    }

    def _is_tms_confirmed(conv: Conversation, outcome: str | None) -> bool:
        expected_write = action_to_write.get(outcome or "")
        if not expected_write:
            return False
        conv_writes = confirmed_by_conv.get(conv.id, set()) | confirmed_by_awb.get(conv.awb, set())
        return expected_write in conv_writes

    rescued = sum(
        1
        for c in convs
        if c.outcome_action in ("reattempt", "address_update", "prepaid") and _is_tms_confirmed(c, c.outcome_action)
    )
    rto_confirmed = sum(
        1 for c in convs if c.outcome_action == "rto" and _is_tms_confirmed(c, "rto")
    )
    resolved_convs = [
        c for c in convs if c.status == "resolved" and _is_tms_confirmed(c, c.outcome_action)
    ]
    resolved = len(resolved_convs)
    opted_out = sum(1 for c in convs if c.opted_out or c.status == "opted_out")
    pending_human = sum(1 for c in convs if c.needs_human or c.status == "handed_to_ops")

    # Rescue % computed over customer-engaged conversations (not unengaged seeded rows)
    rescue_pct = round((rescued / customer_replied) * 100.0, 2) if customer_replied else 0.0

    durations_min: list[float] = []
    for c in resolved_convs:
        if c.resolved_at and c.started_at:
            s = c.started_at if c.started_at.tzinfo else c.started_at.replace(tzinfo=timezone.utc)
            r = c.resolved_at if c.resolved_at.tzinfo else c.resolved_at.replace(tzinfo=timezone.utc)
            diff = max(0.0, (r - s).total_seconds() / 60.0)
            durations_min.append(diff)

    avg_min = round(sum(durations_min) / len(durations_min), 2) if durations_min else 0.0
    med_min = round(statistics.median(durations_min), 2) if durations_min else 0.0

    total_cost = sum(c.estimated_cost_inr or 0.0 for c in convs)
    cost_per_rescued = round(total_cost / rescued, 4) if rescued else 0.0

    by_reason: dict[str, int] = {}
    for row_rc, cnt in db.query(NdrEvent.reason_code, func.count(NdrEvent.id)).group_by(NdrEvent.reason_code).all():
        by_reason[row_rc] = cnt

    by_outcome: dict[str, int] = {}
    by_lang: dict[str, int] = {}
    brand_stats: dict[str, dict[str, int]] = {}
    for c in convs:
        act = c.outcome_action or c.status
        by_outcome[act] = by_outcome.get(act, 0) + 1
        by_lang[c.language] = by_lang.get(c.language, 0) + 1
        b = brand_stats.setdefault(c.brand, {"brand": c.brand, "total": 0, "rescued": 0, "rto": 0, "pending_human": 0})
        b["total"] += 1
        if c.outcome_action in ("reattempt", "address_update", "prepaid") and _is_tms_confirmed(c, c.outcome_action):
            b["rescued"] += 1
        if c.outcome_action == "rto" and _is_tms_confirmed(c, "rto"):
            b["rto"] += 1
        if c.needs_human:
            b["pending_human"] += 1

    settings = get_settings()
    return DashboardMetrics(
        sandbox_environment=True,
        total_ndrs=total_ndrs,
        simulated_outreach_sessions=simulated_sessions,
        external_whatsapp_delivered=external_whatsapp_delivered,
        customer_replied_conversations=customer_replied,
        contacted_customers=customer_replied,
        resolved_conversations=resolved,
        rescued_shipments=rescued,
        rto_confirmed=rto_confirmed,
        opted_out=opted_out,
        pending_human_intervention=pending_human,
        rescue_percentage=rescue_pct,
        avg_resolution_minutes=avg_min,
        median_resolution_minutes=med_min,
        estimated_cost_per_rescued_inr=cost_per_rescued,
        llm_mode="llm" if settings.is_llm_active else "deterministic_fallback",
        by_reason_code=by_reason,
        by_outcome=by_outcome,
        by_language=by_lang,
        by_brand=sorted(brand_stats.values(), key=lambda x: x["total"], reverse=True),
    )


@router.get("/ndrs")
def list_ndrs(
    awb: Optional[str] = Query(default=None),
    brand: Optional[str] = Query(default=None),
    reason_code: Optional[str] = Query(default=None),
    status: Optional[str] = Query(default=None),
    outcome: Optional[str] = Query(default=None),
    limit: int = Query(default=100, ge=1, le=2500),
    offset: int = Query(default=0, ge=0),
    db: Session = Depends(get_db),
):
    q = (
        db.query(NdrEvent, Shipment, Customer)
        .join(Shipment, NdrEvent.awb == Shipment.awb)
        .join(Customer, Shipment.customer_id == Customer.id)
    )
    if awb:
        q = q.filter(NdrEvent.awb.ilike(f"%{awb.strip()}%"))
    if brand:
        q = q.filter(NdrEvent.brand == brand)
    if reason_code:
        q = q.filter(NdrEvent.reason_code == reason_code)

    if not status and not outcome:
        total = q.count()
        rows = q.order_by(NdrEvent.attempted_at.desc(), NdrEvent.ndr_id.asc()).offset(offset).limit(limit).all()
    else:
        rows = q.order_by(NdrEvent.attempted_at.desc(), NdrEvent.ndr_id.asc()).all()

    # Map latest conversation per AWB cleanly without duplicating AWB rows
    awbs = [ship.awb for _, ship, _ in rows]
    conv_by_awb: dict[str, Conversation] = {}
    if awbs:
        convs = (
            db.query(Conversation)
            .filter(Conversation.awb.in_(awbs))
            .order_by(Conversation.started_at.asc())
            .all()
        )
        for c in convs:
            conv_by_awb[c.awb] = c

    items = []
    for ndr, ship, cust in rows:
        conv = conv_by_awb.get(ship.awb)
        if status and (not conv or conv.status != status):
            continue
        if outcome and (not conv or conv.outcome_action != outcome):
            continue
        items.append(
            {
                "ndr_id": ndr.ndr_id,
                "awb": ship.awb,
                "brand": ship.brand,
                "reason_code": ndr.reason_code,
                "courier_remark": ndr.courier_remark,
                "attempt_no": ndr.attempt_no,
                "attempted_at": ndr.attempted_at.isoformat() if ndr.attempted_at else None,
                "shipment_status": ship.status,
                "payment_mode": ship.payment_mode,
                "cod_amount": ship.cod_amount,
                "customer_name": cust.name,
                "phone_masked": cust.phone_masked,
                "city": ship.address_city,
                "pincode": ship.address_pincode,
                "conversation_id": conv.id if conv else None,
                "conversation_status": conv.status if conv else "pending_outreach",
                "language": conv.language if conv else (cust.preferred_language or "en"),
                "outcome_action": conv.outcome_action if conv else None,
                "needs_human": conv.needs_human if conv else False,
                "human_takeover": conv.human_takeover if conv else False,
                "opted_out": ship.opted_out or cust.opted_out,
                "next_attempt": {"date": ship.next_attempt_date, "slot": ship.next_attempt_slot}
                if ship.next_attempt_date
                else None,
            }
        )
    if not status and not outcome:
        return {"total": total, "items": items}
    return {"total": len(items), "items": items[offset : offset + limit]}


@router.get("/conversations/{conversation_id}")
def get_conversation_detail(conversation_id: str, db: Session = Depends(get_db)):
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    shipment = db.get(Shipment, conv.awb)
    customer = db.get(Customer, conv.customer_id)
    messages = (
        db.query(Message)
        .filter(Message.conversation_id == conv.id)
        .order_by(Message.created_at.asc())
        .all()
    )
    outcome = db.query(ExtractedOutcome).filter(ExtractedOutcome.conversation_id == conv.id).first()
    writes = (
        db.query(TmsWriteOperation)
        .filter(TmsWriteOperation.awb == conv.awb)
        .order_by(TmsWriteOperation.created_at.desc())
        .all()
    )
    timeline = (
        db.query(ShipmentTimeline)
        .filter(ShipmentTimeline.awb == conv.awb)
        .order_by(ShipmentTimeline.event_at.asc(), ShipmentTimeline.created_at.asc())
        .all()
    )
    ops_actions = (
        db.query(HumanOperatorAction)
        .filter(HumanOperatorAction.conversation_id == conv.id)
        .order_by(HumanOperatorAction.created_at.asc())
        .all()
    )

    return {
        "conversation": {
            "id": conv.id,
            "awb": conv.awb,
            "ndr_id": conv.ndr_id,
            "brand": conv.brand,
            "reason_code": conv.reason_code,
            "language": conv.language,
            "status": conv.status,
            "state": conv.state,
            "collected_data": conv.collected_data,
            "outcome_action": conv.outcome_action,
            "human_takeover": conv.human_takeover,
            "taken_over_by": conv.taken_over_by,
            "needs_human": conv.needs_human,
            "escalation_reason": conv.escalation_reason,
            "reminder_sent": conv.reminder_sent,
            "opted_out": conv.opted_out,
            "llm_mode": conv.llm_mode,
            "estimated_cost_inr": conv.estimated_cost_inr,
            "voice_call_triggered": conv.voice_call_triggered,
            "started_at": conv.started_at.isoformat(),
            "resolved_at": conv.resolved_at.isoformat() if conv.resolved_at else None,
        },
        "shipment": {
            "awb": shipment.awb,
            "brand": shipment.brand,
            "status": shipment.status,
            "payment_mode": shipment.payment_mode,
            "cod_amount": shipment.cod_amount,
            "payment_link": shipment.payment_link,
            "address": {
                "line1": shipment.address_line1,
                "landmark": shipment.address_landmark,
                "city": shipment.address_city,
                "pincode": shipment.address_pincode,
            },
            "next_attempt": {"date": shipment.next_attempt_date, "slot": shipment.next_attempt_slot}
            if shipment.next_attempt_date
            else None,
            "opted_out": shipment.opted_out,
            "items": shipment.items_json,
        }
        if shipment
        else None,
        "customer": {
            "name": customer.name,
            "phone_masked": customer.phone_masked,
            "preferred_language": customer.preferred_language,
            "opted_out": customer.opted_out,
        }
        if customer
        else None,
        "messages": [
            {
                "id": m.id,
                "sender": m.sender,
                "text": m.text,
                "language": m.language,
                "intent": m.intent,
                "is_reminder": m.is_reminder,
                "created_at": m.created_at.isoformat(),
            }
            for m in messages
        ],
        "extracted_outcome": {
            "action": outcome.action,
            "payload": outcome.payload,
            "confirmed_by_customer": outcome.confirmed_by_customer,
        }
        if outcome
        else None,
        "tms_writes": [
            {
                "id": w.id,
                "action_type": w.action_type,
                "idempotency_key": w.idempotency_key,
                "status": w.status,
                "attempts": w.attempts,
                "http_status": w.http_status,
                "reconciled_from_timeline": w.reconciled_from_timeline,
                "last_error": w.last_error,
                "request_payload": w.request_payload,
                "response_payload": w.response_payload,
                "updated_at": w.updated_at.isoformat(),
            }
            for w in writes
        ],
        "timeline": [
            {
                "id": t.id,
                "source": t.source,
                "event_type": t.event_type,
                "detail": t.detail,
                "event_at": t.event_at.isoformat(),
            }
            for t in timeline
        ],
        "operator_actions": [
            {
                "id": a.id,
                "operator_name": a.operator_name,
                "action_type": a.action_type,
                "detail": a.detail,
                "created_at": a.created_at.isoformat(),
            }
            for a in ops_actions
        ],
    }


@router.post("/conversations/start/{awb}")
def start_conversation_for_awb(awb: str, db: Session = Depends(get_db)):
    existing = db.query(Conversation).filter(Conversation.awb == awb).first()
    if existing is not None:
        return {"conversation_id": existing.id, "already_exists": True}
    ndr = db.query(NdrEvent).filter(NdrEvent.awb == awb).order_by(NdrEvent.created_at.desc()).first()
    if ndr is None:
        raise HTTPException(status_code=404, detail="NDR for AWB not found")
    orchestrator = ConversationOrchestrator()
    conv, _ = orchestrator.start_conversation(db, awb=awb, ndr_id=ndr.ndr_id, reason_code=ndr.reason_code)
    return {"conversation_id": conv.id, "already_exists": False}


@router.post("/conversations/{conversation_id}/customer-reply")
async def simulate_customer_reply(
    conversation_id: str,
    payload: CustomerReplyRequest,
    db: Session = Depends(get_db),
):
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    decrypted_key = decrypt_eval_tms_api_key(conv.eval_tms_api_key) if conv.eval_tms_api_key else None
    key = decrypted_key or _active_tms_key()
    client = TmsClient(api_key=key) if key else None
    orchestrator = ConversationOrchestrator()
    replies = await orchestrator.process_customer_message(
        db,
        conversation_id=conversation_id,
        text=payload.text,
        tms_client=client,
    )
    return {"messages": [{"id": r.id, "text": r.text, "sender": r.sender} for r in replies]}


@router.post("/conversations/{conversation_id}/takeover")
def operator_takeover(
    conversation_id: str,
    payload: OperatorActionRequest,
    db: Session = Depends(get_db),
    current_op: OperatorContext = Depends(require_operator),
):
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    actor = current_op.operator_name
    conv.human_takeover = True
    conv.taken_over_by = actor
    conv.needs_human = False
    db.add(
        HumanOperatorAction(
            conversation_id=conv.id,
            awb=conv.awb,
            operator_name=actor,
            action_type="takeover",
            detail="Human operator took over conversation; automated AI paused",
        )
    )
    db.add(
        ShipmentTimeline(
            awb=conv.awb,
            source="ops",
            event_type="HUMAN_TAKEOVER",
            detail=f"Taken over by {actor}",
        )
    )
    db.commit()
    return {"status": "taken_over", "taken_over_by": conv.taken_over_by}


@router.post("/conversations/{conversation_id}/operator-message")
def operator_send_message(
    conversation_id: str,
    payload: OperatorActionRequest,
    db: Session = Depends(get_db),
    current_op: OperatorContext = Depends(require_operator),
):
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.opted_out:
        raise HTTPException(status_code=409, detail="Customer has opted out (STOP); cannot message")
    if not payload.text or not payload.text.strip():
        raise HTTPException(status_code=400, detail="Message text is required")

    actor = current_op.operator_name
    conv.human_takeover = True
    conv.taken_over_by = actor
    msg = Message(
        conversation_id=conv.id,
        sender="operator",
        text=payload.text.strip(),
        language=conv.language,
        intent="operator_reply",
    )
    db.add(msg)
    db.add(
        HumanOperatorAction(
            conversation_id=conv.id,
            awb=conv.awb,
            operator_name=actor,
            action_type="operator_message",
            detail=payload.text.strip()[:200],
        )
    )
    db.add(
        ShipmentTimeline(
            awb=conv.awb,
            source="ops",
            event_type="OPERATOR_MESSAGE_SENT",
            detail=f"Operator {actor} sent message",
        )
    )
    db.commit()
    db.refresh(msg)
    return {"id": msg.id, "text": msg.text, "sender": msg.sender}


@router.post("/conversations/{conversation_id}/resume")
def operator_resume_agent(
    conversation_id: str,
    payload: OperatorActionRequest,
    db: Session = Depends(get_db),
    current_op: OperatorContext = Depends(require_operator),
):
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    actor = current_op.operator_name
    conv.human_takeover = False
    db.add(
        HumanOperatorAction(
            conversation_id=conv.id,
            awb=conv.awb,
            operator_name=actor,
            action_type="resume_agent",
            detail="Resumed automated AI agent",
        )
    )
    db.add(
        ShipmentTimeline(
            awb=conv.awb,
            source="ops",
            event_type="AGENT_RESUMED",
            detail=f"Automation resumed by {actor}",
        )
    )
    db.commit()
    return {"status": "resumed"}


@router.post("/conversations/{conversation_id}/reminder")
def trigger_manual_reminder(conversation_id: str, escalate: bool = False, db: Session = Depends(get_db)):
    orchestrator = ConversationOrchestrator()
    msgs = orchestrator.process_no_reply_check(db, conversation_id=conversation_id, escalate_after_reminder=escalate)
    return {"sent_count": len(msgs), "messages": [{"text": m.text} for m in msgs]}


@router.post("/conversations/{conversation_id}/voice-fallback")
def trigger_voice_fallback(conversation_id: str, db: Session = Depends(get_db)):
    """Bonus: generate outbound voice call script for non-responsive customers (respects STOP)."""
    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    if conv.opted_out:
        raise HTTPException(status_code=409, detail="Customer opted out (STOP); voice outreach blocked")
    shipment = db.get(Shipment, conv.awb)
    customer = db.get(Customer, conv.customer_id)
    name = customer.name if customer else "Customer"
    scripts = {
        "en": f"Hello {name}, calling from Dellivery on behalf of {conv.brand}. Your shipment had a failed delivery attempt. Press 1 to reschedule tomorrow, or reply on WhatsApp.",
        "hinglish": f"Namaste {name}, Dellivery se {conv.brand} order ke liye call kar rahe hain. Delivery reschedule karne ke liye 1 dabayein ya WhatsApp par reply karein.",
        "hi": f"नमस्ते {name}, हम Dellivery से आपके {conv.brand} ऑर्डर के संबंध में कॉल कर रहे हैं। पुनः डिलीवरी के लिए 1 दबाएं या व्हाट्सएप पर उत्तर दें।",
        "ta": f"வணக்கம் {name}, Dellivery-இல் இருந்து உங்கள் {conv.brand} ஆர்டருக்காக அழைக்கிறோம். மறு-விநியோகம் அமைக்க 1 ஐ அழுத்தவும்.",
    }
    script = scripts.get(conv.language, scripts["en"])
    conv.voice_call_triggered = True
    db.add(
        ShipmentTimeline(
            awb=conv.awb,
            source="agent",
            event_type="OUTBOUND_VOICE_FALLBACK",
            detail=f"Triggered multilingual automated IVR voice call ({conv.language})",
        )
    )
    db.commit()
    return {"status": "queued", "language": conv.language, "script": script}


@router.get("/brands")
def list_brand_configs(db: Session = Depends(get_db)):
    rows = db.query(BrandConfig).order_by(BrandConfig.brand.asc()).all()
    return [
        {
            "brand": r.brand,
            "tone": r.tone,
            "supported_languages": r.supported_languages,
            "allowed_actions": r.allowed_actions,
            "custom_greeting": r.custom_greeting,
            "escalation_contact": r.escalation_contact,
            "updated_at": r.updated_at.isoformat(),
        }
        for r in rows
    ]


@router.put("/brands/{brand}")
def update_brand_config(brand: str, payload: BrandConfigUpdate, db: Session = Depends(get_db)):
    cfg = db.get(BrandConfig, brand)
    if cfg is None:
        cfg = BrandConfig(brand=brand)
        db.add(cfg)
    cfg.tone = payload.tone
    cfg.supported_languages = payload.supported_languages
    cfg.allowed_actions = payload.allowed_actions
    cfg.custom_greeting = payload.custom_greeting
    cfg.escalation_contact = payload.escalation_contact
    db.commit()
    db.refresh(cfg)
    return {"brand": cfg.brand, "tone": cfg.tone, "supported_languages": cfg.supported_languages, "allowed_actions": cfg.allowed_actions}


@router.get("/pincodes/{pincode}")
async def check_pincode_serviceability(pincode: str):
    if len(pincode) != 6 or not pincode.isdigit():
        return {"pincode": pincode, "valid": False, "serviceable": False}
    key = _active_tms_key()
    if not key:
        raise HTTPException(status_code=400, detail="No active TMS API key configured; provision sandbox first")
    client = TmsClient(api_key=key)
    try:
        return await client.check_pincode(pincode)
    except TmsApiError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc


@router.post("/tms/provision-sandbox")
async def provision_sandbox_tenant(db: Session = Depends(get_db)):
    global _RUNTIME_TMS_KEY
    client = TmsClient(api_key="")
    res = await client.create_sandbox_tenant("Dellivery NDR Rescue Live")
    key = res.get("api_key")
    if not key:
        raise HTTPException(status_code=502, detail="TMS did not return api_key")
    _RUNTIME_TMS_KEY = key
    auth_client = TmsClient(api_key=key)
    ndrs, pages_fetched, reached_end = await auth_client.fetch_all_ndrs_paginated(
        status="open",
        per_page=50,
        max_pages=None,
    )
    ingested, _ = await asyncio.to_thread(
        batch_ingest_ndrs_and_start_conversations,
        db,
        ndrs,
        source="poll",
        start_conversations=True,
    )
    return {
        "tenant_id": res.get("tenant_id"),
        "tms_connected": True,
        "ingested": ingested,
        "pages_fetched": pages_fetched,
        "reached_end": reached_end,
    }


@router.post("/tms/sync")
async def sync_tms_ndrs(payload: TmsSyncRequest, db: Session = Depends(get_db)):
    key = _active_tms_key()
    if not key:
        raise HTTPException(status_code=400, detail="TMS_API_KEY not configured")
    client = TmsClient(api_key=key)
    ndrs, pages_fetched, reached_end = await client.fetch_all_ndrs_paginated(
        status="open",
        per_page=50,
        max_pages=payload.max_pages,
    )
    ingested, started = await asyncio.to_thread(
        batch_ingest_ndrs_and_start_conversations,
        db,
        ndrs,
        source="poll",
        start_conversations=payload.start_conversations,
    )
    return {
        "fetched": len(ndrs),
        "ingested_new": ingested,
        "conversations_started": started,
        "pages_fetched": pages_fetched,
        "reached_end": reached_end,
    }


@router.post("/tms/sandbox-ndr")
async def create_and_ingest_sandbox_ndr(payload: CreateSandboxNdrRequest, db: Session = Depends(get_db)):
    key = _active_tms_key()
    if not key:
        raise HTTPException(status_code=400, detail="TMS_API_KEY not configured; click Provision Sandbox first")
    client = TmsClient(api_key=key)
    ndr_item = await client.create_sandbox_ndr(
        reason_code=payload.reason_code,
        language=payload.language,
        customer_name=payload.customer_name,
    )
    ndr, _ = ingest_ndr_payload(db, ndr_item, source="sandbox")
    orchestrator = ConversationOrchestrator()
    conv, _ = orchestrator.start_conversation(
        db,
        awb=ndr.awb,
        ndr_id=ndr.ndr_id,
        reason_code=ndr.reason_code,
        language_override=payload.language,
    )
    return {"awb": ndr.awb, "ndr_id": ndr.ndr_id, "conversation_id": conv.id}


@webhook_router.post("/webhooks/tms")
def receive_tms_webhook(payload: dict[str, Any], db: Session = Depends(get_db)):
    event_data = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    if not event_data.get("awb"):
        raise HTTPException(status_code=400, detail="Webhook payload missing awb")
    ndr, is_new = ingest_ndr_payload(db, event_data, source="webhook")
    conv = db.query(Conversation).filter(Conversation.awb == ndr.awb).first()
    if conv is None:
        orchestrator = ConversationOrchestrator()
        conv, _ = orchestrator.start_conversation(db, awb=ndr.awb, ndr_id=ndr.ndr_id, reason_code=ndr.reason_code)
    return {"received": True, "ndr_id": ndr.ndr_id, "deduplicated": not is_new, "conversation_id": conv.id}


@router.get("/scheduler/status")
def get_scheduler_status():
    return {
        "running": bool(scheduler.running),
        **SCHEDULER_METRICS,
    }


@router.get("/evaluation/summary")
def get_evaluation_summary():
    path = Path("evaluation/results.json")
    if not path.exists():
        return {"available": False}
    return {"available": True, **json.loads(path.read_text(encoding="utf-8"))}


@router.get("/audit/writes")
def list_recent_writes(limit: int = 50, db: Session = Depends(get_db)):
    rows = db.query(TmsWriteOperation).order_by(TmsWriteOperation.updated_at.desc()).limit(limit).all()
    return [
        {
            "id": w.id,
            "awb": w.awb,
            "action_type": w.action_type,
            "idempotency_key": w.idempotency_key,
            "status": w.status,
            "attempts": w.attempts,
            "http_status": w.http_status,
            "reconciled_from_timeline": w.reconciled_from_timeline,
            "last_error": w.last_error,
            "updated_at": w.updated_at.isoformat(),
        }
        for w in rows
    ]
