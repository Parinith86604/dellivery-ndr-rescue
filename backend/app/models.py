from datetime import datetime, timezone
from typing import Optional
import uuid

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    JSON,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> str:
    return str(uuid.uuid4())


class Customer(Base):
    __tablename__ = "customers"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    phone_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    phone_masked: Mapped[str] = mapped_column(String(32), nullable=False)
    preferred_language: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    opted_out_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class BrandConfig(Base):
    __tablename__ = "brand_configs"

    brand: Mapped[str] = mapped_column(String(120), primary_key=True)
    tone: Mapped[str] = mapped_column(String(32), default="warm", nullable=False)
    supported_languages: Mapped[list] = mapped_column(JSON, default=lambda: ["en", "hi", "hinglish", "ta"], nullable=False)
    allowed_actions: Mapped[list] = mapped_column(
        JSON,
        default=lambda: ["reattempt", "address_update", "prepaid", "rto"],
        nullable=False,
    )
    custom_greeting: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    escalation_contact: Mapped[str] = mapped_column(String(120), default="support@dellivery.in", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class Shipment(Base):
    __tablename__ = "shipments"

    awb: Mapped[str] = mapped_column(String(64), primary_key=True)
    brand: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(48), default="NDR", index=True, nullable=False)
    payment_mode: Mapped[str] = mapped_column(String(32), default="COD", nullable=False)
    cod_amount: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    payment_link: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    address_line1: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    address_landmark: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    address_city: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    address_pincode: Mapped[str] = mapped_column(String(16), default="", nullable=False)
    next_attempt_date: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    next_attempt_slot: Mapped[Optional[str]] = mapped_column(String(24), nullable=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    items_json: Mapped[list] = mapped_column(JSON, default=list, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    customer: Mapped["Customer"] = relationship()


class NdrEvent(Base):
    __tablename__ = "ndr_events"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    ndr_id: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), index=True, nullable=False)
    brand: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    courier_remark: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    attempt_no: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    source: Mapped[str] = mapped_column(String(24), default="poll", nullable=False)
    tms_status: Mapped[str] = mapped_column(String(24), default="open", nullable=False)
    raw_payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), index=True, nullable=False)
    ndr_id: Mapped[Optional[str]] = mapped_column(String(64), index=True, nullable=True)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True, nullable=False)
    brand: Mapped[str] = mapped_column(String(120), index=True, nullable=False)
    reason_code: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="open", index=True, nullable=False)
    state: Mapped[str] = mapped_column(String(48), default="greeting_sent", nullable=False)
    collected_data: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    outcome_action: Mapped[Optional[str]] = mapped_column(String(32), index=True, nullable=True)
    human_takeover: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    taken_over_by: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    needs_human: Mapped[bool] = mapped_column(Boolean, default=False, index=True, nullable=False)
    escalation_reason: Mapped[Optional[str]] = mapped_column(String(120), nullable=True)
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reminder_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    eval_mode: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    channel: Mapped[str] = mapped_column(String(32), default="web_simulator", nullable=False)
    eval_tms_api_key: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    llm_mode: Mapped[str] = mapped_column(String(24), default="deterministic", nullable=False)
    llm_tokens_used: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    estimated_cost_inr: Mapped[float] = mapped_column(Float, default=0.0, nullable=False)
    voice_call_triggered: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    last_customer_reply_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)

    shipment: Mapped["Shipment"] = relationship()
    customer: Mapped["Customer"] = relationship()


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True, nullable=False)
    sender: Mapped[str] = mapped_column(String(24), nullable=False)  # agent | customer | operator | system
    text: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String(16), default="en", nullable=False)
    intent: Mapped[Optional[str]] = mapped_column(String(48), nullable=True)
    is_reminder: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ExtractedOutcome(Base):
    __tablename__ = "extracted_outcomes"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), unique=True, nullable=False)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), index=True, nullable=False)
    action: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    confirmed_by_customer: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class IdempotencyRecord(Base):
    __tablename__ = "idempotency_records"

    idempotency_key: Mapped[str] = mapped_column(String(64), primary_key=True)
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", nullable=False)
    response_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    response_body: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class TmsWriteOperation(Base):
    __tablename__ = "tms_write_operations"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[Optional[str]] = mapped_column(ForeignKey("conversations.id"), index=True, nullable=True)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), index=True, nullable=False)
    action_type: Mapped[str] = mapped_column(String(32), index=True, nullable=False)
    action_dedup_key: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    idempotency_key: Mapped[str] = mapped_column(ForeignKey("idempotency_records.idempotency_key"), unique=True, nullable=False)
    request_payload: Mapped[dict] = mapped_column(JSON, default=dict, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="pending", index=True, nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    http_status: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    response_payload: Mapped[Optional[dict]] = mapped_column(JSON, nullable=True)
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    reconciled_from_timeline: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow, nullable=False)


class ShipmentTimeline(Base):
    __tablename__ = "shipment_timelines"
    __table_args__ = (UniqueConstraint("external_key", name="uq_timeline_external_key"),)

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), index=True, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False)  # tms | agent | ops
    event_type: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    event_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    external_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class ReminderJob(Base):
    __tablename__ = "reminder_jobs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), unique=True, nullable=False)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), index=True, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="sent", nullable=False)
    scheduled_for: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
    sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class OptOutRecord(Base):
    __tablename__ = "opt_out_records"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), unique=True, nullable=False)
    customer_id: Mapped[str] = mapped_column(ForeignKey("customers.id"), index=True, nullable=False)
    phone_hash: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    conversation_id: Mapped[Optional[str]] = mapped_column(ForeignKey("conversations.id"), nullable=True)
    reason: Mapped[str] = mapped_column(String(120), default="CUSTOMER_STOP", nullable=False)
    tms_synced: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class HumanOperatorAction(Base):
    __tablename__ = "human_operator_actions"

    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=new_uuid)
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id"), index=True, nullable=False)
    awb: Mapped[str] = mapped_column(ForeignKey("shipments.awb"), index=True, nullable=False)
    operator_name: Mapped[str] = mapped_column(String(120), nullable=False)
    action_type: Mapped[str] = mapped_column(String(32), nullable=False)
    detail: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)


class OperatorSession(Base):
    __tablename__ = "operator_sessions"

    session_token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    operator_name: Mapped[str] = mapped_column(String(120), nullable=False)
    email: Mapped[str] = mapped_column(String(160), nullable=False)
    role: Mapped[str] = mapped_column(String(32), default="ops_lead", nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, nullable=False)
