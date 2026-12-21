import logging
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..agent.orchestrator import ConversationOrchestrator
from ..config import get_settings
from ..database import get_db
from ..schemas import (
    EvalCreateConversationRequest,
    EvalCreateConversationResponse,
    EvalMessageOut,
    EvalSendMessageRequest,
    EvalSendMessageResponse,
)
from ..tms.client import TmsApiError, TmsClient
from ..tms.ingestion import ingest_ndr_payload

from ..safety.crypto import decrypt_eval_tms_api_key, encrypt_eval_tms_api_key

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/eval", tags=["evaluation"])


def _require_eval_enabled() -> None:
    if not get_settings().enable_eval_endpoints:
        raise HTTPException(status_code=404, detail="Evaluation endpoints are disabled")


@router.post("/conversations", response_model=EvalCreateConversationResponse)
async def create_eval_conversation(
    payload: EvalCreateConversationRequest,
    db: Session = Depends(get_db),
    _: None = Depends(_require_eval_enabled),
):
    client = TmsClient(api_key=payload.tms_api_key)
    try:
        ndr_data = await client.get_ndr_by_awb(payload.awb)
        shipment_data = await client.get_shipment(payload.awb)
    except TmsApiError as exc:
        raise HTTPException(status_code=502, detail=f"TMS lookup failed: {exc}") from exc

    if ndr_data is None:
        # Reconstruct from shipment timeline if NDR feed returned empty
        reason = "CUSTOMER_NOT_REACHABLE"
        for ev in shipment_data.get("timeline") or []:
            if ev.get("event") == "DELIVERY_FAILED" and ev.get("detail"):
                reason = ev["detail"]
                break
        ndr_data = {
            "ndr_id": f"NDR-EVAL-{payload.awb}",
            "awb": payload.awb,
            "brand": shipment_data.get("brand") or "Unknown",
            "reason_code": reason,
            "courier_remark": reason,
            "attempt_no": 1,
            "payment_mode": shipment_data.get("payment_mode") or "COD",
            "cod_amount": shipment_data.get("cod_amount") or 0,
            "customer": {"name": "Customer", "phone": "0000000000", "preferred_language": "en"},
            "address": shipment_data.get("address") or {},
            "items": [],
        }

    ndr_event, _ = ingest_ndr_payload(db, ndr_data, source="eval", shipment_detail=shipment_data)
    orchestrator = ConversationOrchestrator()
    conv, msgs = orchestrator.start_conversation(
        db,
        awb=payload.awb,
        ndr_id=ndr_event.ndr_id,
        reason_code=ndr_event.reason_code,
        eval_mode=True,
        channel="eval_api",
        eval_tms_api_key=encrypt_eval_tms_api_key(payload.tms_api_key),
    )
    return EvalCreateConversationResponse(
        conversation_id=conv.id,
        messages=[EvalMessageOut(text=m.text) for m in msgs],
    )


@router.post("/conversations/{conversation_id}/messages", response_model=EvalSendMessageResponse)
async def send_eval_message(
    conversation_id: str,
    payload: EvalSendMessageRequest,
    db: Session = Depends(get_db),
    _: None = Depends(_require_eval_enabled),
):
    from ..models import Conversation

    conv = db.get(Conversation, conversation_id)
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    decrypted_key = decrypt_eval_tms_api_key(conv.eval_tms_api_key) if conv.eval_tms_api_key else None
    client = TmsClient(api_key=decrypted_key or get_settings().tms_api_key)
    orchestrator = ConversationOrchestrator()
    replies = await orchestrator.process_customer_message(
        db,
        conversation_id=conversation_id,
        text=payload.text,
        tms_client=client,
    )
    return EvalSendMessageResponse(messages=[EvalMessageOut(text=r.text) for r in replies])
