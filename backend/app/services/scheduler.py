import asyncio
from datetime import datetime, timedelta, timezone
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from ..agent.orchestrator import ConversationOrchestrator
from ..config import get_settings
from ..database import SessionLocal
from ..models import Conversation
from ..tms.client import TmsClient
from ..tms.ingestion import ingest_ndr_payload

logger = logging.getLogger(__name__)
scheduler = AsyncIOScheduler()
_POLL_LOCK = asyncio.Lock()

SCHEDULER_METRICS: dict[str, object] = {
    "poll_runs": 0,
    "last_poll_at": None,
    "last_poll_ingested": 0,
    "last_poll_error": None,
    "reminder_runs": 0,
    "last_reminder_at": None,
    "last_reminders_sent": 0,
}


async def poll_tms_and_initiate_job(max_pages: int | None = None) -> int:
    if _POLL_LOCK.locked():
        logger.info("Scheduled TMS poll skipped because previous poll is still running")
        return 0
    async with _POLL_LOCK:
        settings = get_settings()
        SCHEDULER_METRICS["poll_runs"] = int(SCHEDULER_METRICS["poll_runs"]) + 1
        SCHEDULER_METRICS["last_poll_at"] = datetime.now(timezone.utc).isoformat()
        if not settings.tms_api_key:
            return 0
        client = TmsClient(api_key=settings.tms_api_key)
        orchestrator = ConversationOrchestrator()
        try:
            ndrs, pages_fetched, reached_end = await client.fetch_all_ndrs_paginated(
                status="open",
                per_page=50,
                max_pages=max_pages,
            )
        except Exception as exc:
            SCHEDULER_METRICS["last_poll_error"] = type(exc).__name__
            logger.warning("Scheduled TMS poll failed: %s", type(exc).__name__)
            return 0

        SCHEDULER_METRICS["last_poll_error"] = None
        SCHEDULER_METRICS["last_poll_pages"] = pages_fetched
        SCHEDULER_METRICS["last_poll_reached_end"] = reached_end
        db = SessionLocal()
        created_count = 0
        try:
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
            SCHEDULER_METRICS["last_poll_ingested"] = created_count
            if created_count:
                logger.info("Scheduled TMS poll ingested %d new NDR events across %d pages (reached_end=%s)", created_count, pages_fetched, reached_end)
        finally:
            db.close()
        return created_count


def check_no_reply_reminders_job() -> int:
    settings = get_settings()
    now = datetime.now(timezone.utc)
    rem_cutoff = now - timedelta(seconds=settings.reminder_delay_seconds)
    esc_cutoff = now - timedelta(seconds=settings.no_reply_escalation_seconds)
    orchestrator = ConversationOrchestrator()
    processed = 0

    SCHEDULER_METRICS["reminder_runs"] = int(SCHEDULER_METRICS["reminder_runs"]) + 1
    SCHEDULER_METRICS["last_reminder_at"] = now.isoformat()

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
    SCHEDULER_METRICS["last_reminders_sent"] = processed
    return processed


def start_scheduler() -> None:
    settings = get_settings()
    if not settings.enable_background_scheduler or scheduler.running:
        return
    scheduler.add_job(
        poll_tms_and_initiate_job,
        "interval",
        seconds=max(10, settings.tms_poll_interval_seconds),
        id="tms_poll_job",
        replace_existing=True,
    )
    scheduler.add_job(
        check_no_reply_reminders_job,
        "interval",
        seconds=15,
        id="no_reply_reminder_job",
        replace_existing=True,
    )
    scheduler.start()
    logger.info("Background scheduler started")


def stop_scheduler() -> None:
    if scheduler.running:
        scheduler.shutdown(wait=False)
