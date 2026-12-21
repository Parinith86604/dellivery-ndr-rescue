import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from ..agent.orchestrator import ConversationOrchestrator
from ..config import get_settings
from ..database import SessionLocal
from ..models import Conversation
from ..tms.client import TmsClient
from ..tms.ingestion import ingest_ndr_payload

logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler()


async def poll_tms_and_initiate_job() -> None:
    settings = get_settings()
    if not settings.tms_api_key:
        return
    client = TmsClient(api_key=settings.tms_api_key)
    orchestrator = ConversationOrchestrator()
    try:
        ndrs = await client.fetch_all_ndrs(status="open", per_page=50, max_pages=10)
    except Exception as exc:
        logger.warning("Scheduled TMS poll failed: %s", type(exc).__name__)
        return

    db = SessionLocal()
    try:
        created_count = 0
        for item in ndrs:
            ndr, is_new = ingest_ndr_payload(db, item, source="poll")
            if is_new:
                created_count += 1
                existing_conv = db.query(Conversation).filter(Conversation.awb == ndr.awb).first()
                if existing_conv is None:
                    orchestrator.start_conversation(
                        db,
                        awb=ndr.awb,
                        ndr_id=ndr.ndr_id,
                        reason_code=ndr.reason_code,
                    )
        if created_count:
            logger.info("Scheduled TMS poll ingested %d new NDR events", created_count)
    finally:
        db.close()


def check_no_reply_reminders_job() -> int:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    rem_cutoff = now - timedelta(seconds=settings.reminder_delay_seconds)
    esc_cutoff = now - timedelta(seconds=settings.no_reply_escalation_seconds)
    orchestrator = ConversationOrchestrator()
    processed = 0

    db = SessionLocal()
    try:
        candidates = (
            db.query(Conversation)
            .filter(
                Conversation.status.in_(["open", "awaiting_customer"]),
                Conversation.opted_out.is_(False),
                Conversation.human_takeover.is_(False),
                Conversation.last_customer_reply_at.is_(None),
            )
            .all()
        )
        for conv in candidates:
            started = conv.started_at
            if started.tzinfo is None:
                started = started.replace(tzinfo=timezone.utc)
            if not conv.reminder_sent and started <= rem_cutoff:
                orchestrator.process_no_reply_check(db, conversation_id=conv.id, escalate_after_reminder=False)
                processed += 1
            elif conv.reminder_sent and conv.reminder_sent_at is not None:
                rem_at = conv.reminder_sent_at
                if rem_at.tzinfo is None:
                    rem_at = rem_at.replace(tzinfo=timezone.utc)
                if rem_at <= esc_cutoff:
                    orchestrator.process_no_reply_check(db, conversation_id=conv.id, escalate_after_reminder=True)
                    processed += 1
    finally:
        db.close()
    return processed


def start_scheduler() -> None:
    settings = get_settings()
    if not settings.enable_background_scheduler or scheduler.running:
        return
    scheduler.add_job(
        poll_tms_and_initiate_job,
        "interval",
        seconds=max(30, settings.tms_poll_interval_seconds),
        id="tms_poll_job",
        replace_existing=True,
    )
    scheduler.add_job(
        check_no_reply_reminders_job,
        "interval",
        seconds=30,
        id="no_reply_reminder_job",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("Background scheduler started")


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
