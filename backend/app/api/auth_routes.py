import hmac
from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy.orm import Session

from ..config import get_settings
from ..database import get_db
from ..safety.auth import (
    OperatorContext,
    SESSION_COOKIE_NAME,
    create_operator_session,
    is_secure_cookie_request,
    login_rate_limiter,
    require_operator,
    revoke_operator_session,
)
from ..schemas import LoginRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response, db: Session = Depends(get_db)):
    settings = get_settings()
    client_key = login_rate_limiter.client_key(request)
    login_rate_limiter.check_allowed(client_key)

    email_match = hmac.compare_digest(payload.email.strip().lower(), settings.demo_ops_email.lower())
    pass_match = hmac.compare_digest(payload.password, settings.demo_ops_password)
    if not (email_match and pass_match):
        login_rate_limiter.record_failure(client_key)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")

    login_rate_limiter.record_success(client_key)
    raw_token, sess = create_operator_session(
        db,
        email=settings.demo_ops_email,
        operator_name="Demo Ops Reviewer (Shared Account)",
        role="ops_demo",
    )
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=raw_token,
        httponly=True,
        secure=is_secure_cookie_request(request),
        samesite="lax",
        max_age=settings.session_ttl_hours * 3600,
        path="/",
    )
    return {
        "authenticated": True,
        "operator_name": sess.operator_name,
        "role": sess.role,
        "email": sess.email,
    }


@router.post("/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)):
    raw_token = request.cookies.get(SESSION_COOKIE_NAME)
    revoke_operator_session(db, raw_token)
    response.delete_cookie(
        key=SESSION_COOKIE_NAME,
        path="/",
        httponly=True,
        secure=is_secure_cookie_request(request),
        samesite="lax",
    )
    return {"authenticated": False}


@router.get("/me")
def me(current_op: OperatorContext = Depends(require_operator)):
    return {
        "authenticated": True,
        "operator_name": current_op.operator_name,
        "role": current_op.role,
        "email": current_op.email,
    }
