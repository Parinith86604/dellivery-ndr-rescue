import asyncio
from contextlib import asynccontextmanager
import json
import logging
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from .agent.orchestrator import ConversationOrchestrator
from .api.auth_routes import router as auth_router
from .api.eval_routes import router as eval_router
from .api.ops_routes import router as ops_router, webhook_router
from .brand_seed import ensure_default_brands
from .config import get_settings
from .database import Base, SessionLocal, engine, ensure_schema_migrations
from .models import Conversation, NdrEvent
from .safety.logging_filter import configure_safe_logging
from .services.scheduler import poll_tms_and_initiate_job, start_scheduler, stop_scheduler
from .tms.client import TmsClient
from .tms.ingestion import ingest_ndr_payload

logger = logging.getLogger(__name__)
_BACKGROUND_TASKS: set[asyncio.Task] = set()


async def _bootstrap_initial_data() -> None:
    settings = get_settings()
    db = SessionLocal()
    try:
        ensure_default_brands(db)
        existing_count = db.query(NdrEvent).count()

        orchestrator = ConversationOrchestrator()
        if settings.tms_api_key:
            # Ensure full TMS pagination runs in the background without blocking startup /health,
            # while guaranteeing page 1 is ready immediately if DB is empty.
            if existing_count == 0:
                try:
                    client = TmsClient(api_key=settings.tms_api_key)
                    first_page = await client.list_ndrs(status="open", page=1, per_page=50)
                    for item in first_page.get("data") or []:
                        ndr, _ = ingest_ndr_payload(db, item, source="poll")
                        if not db.query(Conversation).filter(Conversation.awb == ndr.awb).first():
                            orchestrator.start_conversation(db, awb=ndr.awb, ndr_id=ndr.ndr_id, reason_code=ndr.reason_code)
                except Exception as exc:
                    logger.warning("Initial TMS page 1 bootstrap skipped (%s)", type(exc).__name__)
            if settings.app_env != "test":
                task = asyncio.create_task(poll_tms_and_initiate_job(max_pages=None))
                _BACKGROUND_TASKS.add(task)
                task.add_done_callback(_BACKGROUND_TASKS.discard)
            return

        if existing_count > 0:
            return

        # Fallback: ingest the full pilot pack (2,000 events) when running without TMS_API_KEY
        pack_path = Path("data/source_pack/ndr_events.jsonl")
        if pack_path.exists() and settings.app_env != "test":
            lines = [json.loads(line) for line in pack_path.read_text(encoding="utf-8").splitlines() if line.strip()]
            for item in lines:
                ndr, _ = ingest_ndr_payload(db, item, source="pilot_pack")
                if not db.query(Conversation).filter(Conversation.awb == ndr.awb).first():
                    orchestrator.start_conversation(db, awb=ndr.awb, ndr_id=ndr.ndr_id, reason_code=ndr.reason_code)
            logger.info("Bootstrapped all %d pilot pack NDR events into database", len(lines))
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    configure_safe_logging(settings.log_level)
    Base.metadata.create_all(bind=engine)
    ensure_schema_migrations(engine)
    await _bootstrap_initial_data()
    start_scheduler()
    yield
    stop_scheduler()


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title=settings.app_name, version="1.0.0", lifespan=lifespan)

    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
    if settings.public_base_url:
        origins.append(settings.public_base_url.rstrip("/"))
    if not origins:
        origins = ["http://localhost:5173", "http://127.0.0.1:8000"]

    app.add_middleware(
        CORSMiddleware,
        allow_origins=origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth_router)
    app.include_router(eval_router)
    app.include_router(ops_router)
    app.include_router(webhook_router)

    @app.get("/health")
    def health():
        return {
            "status": "ok",
            "app": settings.app_name,
            "eval_endpoints_enabled": settings.enable_eval_endpoints,
            "llm_mode": "llm" if settings.is_llm_active else "deterministic_fallback",
            "tms_configured": bool(settings.tms_api_key),
        }

    dist_dir = Path("frontend/dist")
    if dist_dir.exists() and (dist_dir / "index.html").exists():
        assets_dir = dist_dir / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}")
        def serve_spa(full_path: str):
            if full_path.startswith("api/") or full_path == "api" or full_path == "health":
                from fastapi import HTTPException
                raise HTTPException(status_code=404, detail="Not found")
            candidate = dist_dir / full_path
            if full_path and candidate.exists() and candidate.is_file():
                return FileResponse(str(candidate))
            return FileResponse(str(dist_dir / "index.html"))

    return app


app = create_app()
