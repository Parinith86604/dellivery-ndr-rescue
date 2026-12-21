from fastapi import APIRouter, HTTPException
from ..config import get_settings
from ..schemas import LoginRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.post("/login")
def login(payload: LoginRequest):
    settings = get_settings()
    if payload.email.strip().lower() == settings.demo_ops_email.lower() and payload.password == settings.demo_ops_password:
        return {
            "authenticated": True,
            "operator_name": "Ritu Malhotra (Ops Lead)",
            "role": "ops_lead",
            "email": settings.demo_ops_email,
        }
    raise HTTPException(status_code=401, detail="Invalid credentials")
