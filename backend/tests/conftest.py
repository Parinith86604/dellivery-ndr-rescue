import sys
from pathlib import Path
import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.brand_seed import ensure_default_brands
from backend.app.database import Base
from backend.app.safety.auth import login_rate_limiter
from backend.app.tms.rate_limiter import rate_limiter_registry


@pytest.fixture()
def db_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )

    @event.listens_for(engine, "connect")
    def _enable_fk(dbapi_connection, _conn_record):
        cur = dbapi_connection.cursor()
        cur.execute("PRAGMA foreign_keys=ON")
        cur.close()

    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False)
    db = TestingSession()
    ensure_default_brands(db)
    yield db
    db.close()


@pytest.fixture(autouse=True)
def reset_rate_limiter():
    rate_limiter_registry.clear()
    rate_limiter_registry.max_requests_per_minute = 26
    login_rate_limiter.clear()
    yield
    rate_limiter_registry.clear()
    login_rate_limiter.clear()
