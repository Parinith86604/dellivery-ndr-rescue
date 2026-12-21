from collections import deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import math
import secrets
import threading
import time

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..models import OperatorSession

SESSION_COOKIE_NAME = "ndr_session"


class LoginRateLimiter:
    """Thread-safe sliding-window login brute-force protection per client IP."""

    def __init__(self, max_failures: int = 5, window_seconds: float = 60.0):
        self.max_failures = max_failures
        self.window_seconds = window_seconds
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def client_key(request: Request) -> str:
        fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
        if fwd:
            return fwd
        if request.client and request.client.host:
            return request.client.host
        return "unknown"

    def check_allowed(self, client_key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._failures.get(client_key)
            if not q:
                return
            cutoff = now - self.window_seconds
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= self.max_failures:
                retry_after = max(1, math.ceil((q[0] + self.window_seconds) - now))
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many failed login attempts; please try again shortly",
                    headers={"Retry-After": str(retry_after)},
                )

    def record_failure(self, client_key: str) -> None:
        now = time.monotonic()
        with self._lock:
            q = self._failures.setdefault(client_key, deque())
            cutoff = now - self.window_seconds
            while q and q[0] <= cutoff:
                q.popleft()
            q.append(now)

    def record_success(self, client_key: str) -> None:
        with self._lock:
            self._failures.pop(client_key, None)

    def clear(self) -> None:
        with self._lock:
            self._failures.clear()


login_rate_limiter = LoginRateLimiter()


@dataclass
class OperatorContext:
    operator_name: str
    email: str
    role: str


def hash_session_token(raw_token: str) -> str:
    settings = get_settings()
    return hmac.new(
        settings.secret_key.encode("utf-8"),
        raw_token.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def create_operator_session(db: Session, *, email: str, operator_name: str, role: str = "ops_lead") -> tuple[str, OperatorSession]:
    settings = get_settings()
    raw_token = secrets.token_urlsafe(32)
    token_hash = hash_session_token(raw_token)
    expires_at = datetime.now(timezone.utc) + timedelta(hours=settings.session_ttl_hours)

    db.query(OperatorSession).filter(OperatorSession.expires_at < datetime.now(timezone.utc)).delete()

    session_row = OperatorSession(
        session_token_hash=token_hash,
        operator_name=operator_name,
        email=email,
        role=role,
        expires_at=expires_at,
    )
    db.add(session_row)
    db.commit()
    db.refresh(session_row)
    return raw_token, session_row


def revoke_operator_session(db: Session, raw_token: str | None) -> None:
    if not raw_token:
        return
    token_hash = hash_session_token(raw_token)
    db.query(OperatorSession).filter(OperatorSession.session_token_hash == token_hash).delete()
    db.commit()


def is_secure_cookie_request(request: Request) -> bool:
    settings = get_settings()
    proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    return request.url.scheme == "https" or proto == "https" or settings.app_env == "production"


def require_operator(request: Request, db: Session = Depends(get_db)) -> OperatorContext:
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
        )
    token_hash = hash_session_token(raw_token)
    sess = db.get(OperatorSession, token_hash)
    if sess is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired session",
        )
    exp = sess.expires_at if sess.expires_at.tzinfo else sess.expires_at.replace(tzinfo=timezone.utc)
    if exp <= datetime.now(timezone.utc):
        db.delete(sess)
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired",
        )
    return OperatorContext(operator_name=sess.operator_name, email=sess.email, role=sess.role)


def verify_webhook_secret(request: Request) -> None:
    """Verify TMS webhook shared secret using header authentication only (never query-string secrets)."""
    settings = get_settings()
    expected = settings.effective_webhook_secret

    candidate = request.headers.get("X-Webhook-Secret", "").strip()
    if not candidate:
        auth_hdr = request.headers.get("Authorization", "")
        if auth_hdr.lower().startswith("bearer "):
            candidate = auth_hdr[7:].strip()

    if not candidate or not hmac.compare_digest(candidate, expected):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid webhook secret header",
        )
