from datetime import datetime
from typing import Any, Optional
from pydantic import BaseModel, Field


class EvalCreateConversationRequest(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessageOut(BaseModel):
    text: str


class EvalCreateConversationResponse(BaseModel):
    conversation_id: str
    messages: list[EvalMessageOut]


class EvalSendMessageRequest(BaseModel):
    text: str


class EvalSendMessageResponse(BaseModel):
    messages: list[EvalMessageOut]


class CustomerReplyRequest(BaseModel):
    text: str


class OperatorActionRequest(BaseModel):
    operator_name: str = "Ritu Malhotra (Ops Lead)"
    text: Optional[str] = None


class BrandConfigUpdate(BaseModel):
    tone: str = Field(default="warm", pattern="^(warm|concise|professional)$")
    supported_languages: list[str]
    allowed_actions: list[str]
    custom_greeting: Optional[str] = None
    escalation_contact: str = "support@dellivery.in"


class CreateSandboxNdrRequest(BaseModel):
    reason_code: str = "CUSTOMER_NOT_REACHABLE"
    language: str = "en"
    customer_name: str = "Test Customer"


class TmsSyncRequest(BaseModel):
    max_pages: Optional[int] = None
    start_conversations: bool = True


class LoginRequest(BaseModel):
    email: str
    password: str


class DashboardMetrics(BaseModel):
    sandbox_environment: bool
    total_ndrs: int
    simulated_outreach_sessions: int
    external_whatsapp_delivered: int
    customer_replied_conversations: int
    contacted_customers: int
    resolved_conversations: int
    rescued_shipments: int
    rto_confirmed: int
    opted_out: int
    pending_human_intervention: int
    rescue_percentage: float
    avg_resolution_minutes: float
    median_resolution_minutes: float
    estimated_cost_per_rescued_inr: float
    llm_mode: str
    by_reason_code: dict[str, int]
    by_outcome: dict[str, int]
    by_language: dict[str, int]
    by_brand: list[dict[str, Any]]
