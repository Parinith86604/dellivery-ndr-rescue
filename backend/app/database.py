from pathlib import Path
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import DeclarativeBase, sessionmaker, Session

from .config import get_settings


class Base(DeclarativeBase):
    pass


def _normalize_database_url(url: str) -> str:
    # Support standard Render/Neon/Heroku postgres:// or postgresql:// URLs with psycopg v3
    if url.startswith("postgres://"):
        return url.replace("postgres://", "postgresql+psycopg://", 1)
    if url.startswith("postgresql://") and "+psycopg" not in url and "+psycopg2" not in url:
        return url.replace("postgresql://", "postgresql+psycopg://", 1)
    return url


def build_engine(database_url: str | None = None):
    settings = get_settings()
    raw_url = database_url or settings.database_url
    url = _normalize_database_url(raw_url)

    connect_args = {}
    if url.startswith("sqlite"):
        if ":memory:" not in url:
            db_path = url.replace("sqlite:///", "", 1)
            Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        connect_args = {"check_same_thread": False}
        engine = create_engine(url, connect_args=connect_args, future=True)

        @event.listens_for(engine, "connect")
        def _set_sqlite_pragma(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        return engine

    return create_engine(
        url,
        pool_pre_ping=True,
        pool_size=5,
        max_overflow=10,
        future=True,
    )


engine = build_engine()
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)


def ensure_schema_migrations(target_engine) -> None:
    """Idempotently add new columns and apply safe security migrations on SQLite/PostgreSQL."""
    from .safety.crypto import migrate_plaintext_eval_tms_keys

    insp = inspect(target_engine)
    if "conversations" in insp.get_table_names():
        cols = {c["name"] for c in insp.get_columns("conversations")}
        if "channel" not in cols:
            with target_engine.begin() as conn:
                conn.execute(text("ALTER TABLE conversations ADD COLUMN channel VARCHAR(32) NOT NULL DEFAULT 'web_simulator'"))
    migrate_plaintext_eval_tms_keys(target_engine)


def get_db():
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()
