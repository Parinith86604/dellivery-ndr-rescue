import hashlib
import logging
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from ..brand_seed import get_or_create_brand_config
from ..models import Customer, NdrEvent, Shipment, ShipmentTimeline
from ..safety.pii import hash_phone, mask_phone

logger = logging.getLogger(__name__)


def _parse_iso(ts: str | None) -> datetime:
    if not ts:
        return datetime.now(timezone.utc)
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return datetime.now(timezone.utc)


def ingest_ndr_payload(
    db: Session,
    payload: dict[str, Any],
    *,
    source: str = "poll",
    shipment_detail: dict[str, Any] | None = None,
) -> tuple[NdrEvent, bool]:
    """Upsert Customer, BrandConfig, Shipment, Timeline and deduplicate NdrEvent by ndr_id.

    Returns (ndr_event, created_new).
    """
    ndr_id = payload.get("ndr_id") or f"NDR-{payload['awb']}-{payload.get('attempt_no', 1)}"
    awb = payload["awb"]
    brand = payload.get("brand") or "Unknown"
    get_or_create_brand_config(db, brand)

    cust_raw = payload.get("customer") or {}
    phone_raw = cust_raw.get("phone") or f"0000000000_{awb}"
    p_hash = hash_phone(phone_raw)
    p_masked = mask_phone(phone_raw)

    customer = db.query(Customer).filter(Customer.phone_hash == p_hash).first()
    if customer is None:
        customer = Customer(
            name=cust_raw.get("name") or "Customer",
            phone_hash=p_hash,
            phone_masked=p_masked,
            preferred_language=cust_raw.get("preferred_language"),
        )
        db.add(customer)
        db.flush()
    else:
        if cust_raw.get("name") and cust_raw["name"] != "Customer":
            customer.name = cust_raw["name"]
        if cust_raw.get("preferred_language"):
            customer.preferred_language = cust_raw["preferred_language"]

    addr = (shipment_detail or {}).get("address") or payload.get("address") or {}
    shipment = db.get(Shipment, awb)
    if shipment is None:
        shipment = Shipment(
            awb=awb,
            brand=brand,
            customer_id=customer.id,
            status=(shipment_detail or {}).get("status") or "NDR",
            payment_mode=(shipment_detail or {}).get("payment_mode") or payload.get("payment_mode") or "COD",
            cod_amount=int(payload.get("cod_amount") or (shipment_detail or {}).get("cod_amount") or 0),
            payment_link=(shipment_detail or {}).get("payment_link"),
            address_line1=addr.get("line1") or "",
            address_landmark=addr.get("landmark"),
            address_city=addr.get("city") or "",
            address_pincode=addr.get("pincode") or "",
            opted_out=bool(
                (shipment_detail or {}).get("opted_out")
                or (False if source in ("eval", "sandbox") else customer.opted_out)
            ),
            items_json=payload.get("items") or [],
        )
        if (shipment_detail or {}).get("next_attempt"):
            shipment.next_attempt_date = shipment_detail["next_attempt"].get("date")
            shipment.next_attempt_slot = shipment_detail["next_attempt"].get("slot")
        db.add(shipment)
        db.flush()
    else:
        if shipment_detail:
            shipment.status = shipment_detail.get("status") or shipment.status
            shipment.payment_mode = shipment_detail.get("payment_mode") or shipment.payment_mode
            shipment.payment_link = shipment_detail.get("payment_link") or shipment.payment_link
            shipment.opted_out = bool(shipment_detail.get("opted_out") or shipment.opted_out)
            if shipment_detail.get("next_attempt"):
                shipment.next_attempt_date = shipment_detail["next_attempt"].get("date")
                shipment.next_attempt_slot = shipment_detail["next_attempt"].get("slot")

    existing_ndr = db.query(NdrEvent).filter(NdrEvent.ndr_id == ndr_id).first()
    if existing_ndr is not None:
        db.commit()
        return existing_ndr, False

    ndr_event = NdrEvent(
        ndr_id=ndr_id,
        awb=awb,
        brand=brand,
        reason_code=payload.get("reason_code") or "CUSTOMER_NOT_REACHABLE",
        courier_remark=payload.get("courier_remark") or "",
        attempt_no=int(payload.get("attempt_no") or 1),
        attempted_at=_parse_iso(payload.get("attempted_at")),
        source=source,
        tms_status=payload.get("status") or "open",
        raw_payload={"ndr_id": ndr_id, "reason_code": payload.get("reason_code"), "attempt_no": payload.get("attempt_no")},
    )
    db.add(ndr_event)

    # Record initial timeline events (without storing PII!)
    if shipment_detail and shipment_detail.get("timeline"):
        for ev in shipment_detail["timeline"]:
            ext_key = hashlib.sha256(
                f"{awb}|{ev.get('at')}|{ev.get('event')}|{ev.get('detail', '')}".encode("utf-8")
            ).hexdigest()[:40]
            if not db.query(ShipmentTimeline).filter(ShipmentTimeline.external_key == ext_key).first():
                db.add(
                    ShipmentTimeline(
                        awb=awb,
                        source="tms",
                        event_type=ev.get("event", "TMS_EVENT"),
                        detail=ev.get("detail", ""),
                        event_at=_parse_iso(ev.get("at")),
                        external_key=ext_key,
                    )
                )
    else:
        ext_key = hashlib.sha256(f"{awb}|NDR_INGESTED|{ndr_id}".encode("utf-8")).hexdigest()[:40]
        if not db.query(ShipmentTimeline).filter(ShipmentTimeline.external_key == ext_key).first():
            db.add(
                ShipmentTimeline(
                    awb=awb,
                    source="agent",
                    event_type="NDR_INGESTED",
                    detail=f"{ndr_event.reason_code} (attempt {ndr_event.attempt_no}, source={source})",
                    event_at=ndr_event.attempted_at,
                    external_key=ext_key,
                )
            )

    db.commit()
    db.refresh(ndr_event)
    return ndr_event, True
