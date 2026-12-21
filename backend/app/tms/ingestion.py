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


def batch_ingest_ndrs_and_start_conversations(
    db: Session,
    items: list[dict[str, Any]],
    *,
    source: str = "poll",
    start_conversations: bool = True,
    batch_size: int = 100,
) -> tuple[int, int]:
    """High-throughput chunked ingestion of large NDR feeds (e.g. 2,000+ events) without per-row round-trips.

    Returns (ingested_new_count, conversations_started_count).
    """
    if not items:
        return 0, 0

    from ..agent.templates import greeting_message
    from ..config import get_settings
    from ..models import BrandConfig, Conversation, Message, OptOutRecord, new_uuid

    settings = get_settings()
    llm_mode = "llm" if settings.is_llm_active else "deterministic"

    existing_ndr_ids = {r[0] for r in db.query(NdrEvent.ndr_id).all()}
    existing_awbs = {r[0] for r in db.query(Shipment.awb).all()}
    existing_conv_awbs = {r[0] for r in db.query(Conversation.awb).all()}
    brands_by_name = {b.brand: b for b in db.query(BrandConfig).all()}
    customers_by_hash = {c.phone_hash: c for c in db.query(Customer).all()}
    opt_out_awbs = {r[0] for r in db.query(OptOutRecord.awb).all()}
    opt_out_hashes = {r[0] for r in db.query(OptOutRecord.phone_hash).all()}
    existing_ext_keys = {r[0] for r in db.query(ShipmentTimeline.external_key).filter(ShipmentTimeline.external_key.isnot(None)).all()}

    ingested_new = 0
    convs_started = 0

    # Process in chunked stages with explicit flushes so PostgreSQL foreign keys
    # (BrandConfig/Customer -> Shipment/Conversation -> NdrEvent/Message/Timeline)
    # are always inserted in strict topological order.
    for chunk_start in range(0, len(items), batch_size):
        chunk = items[chunk_start : chunk_start + batch_size]
        stage1_brands: list[BrandConfig] = []
        stage1_customers: list[Customer] = []
        stage2_shipments: list[Shipment] = []
        stage2_convs: list[Conversation] = []
        stage3_ndrs: list[NdrEvent] = []
        stage3_msgs: list[Message] = []
        stage3_timelines: list[ShipmentTimeline] = []

        for payload in chunk:
            awb = payload.get("awb")
            if not awb:
                continue
            ndr_id = payload.get("ndr_id") or f"NDR-{awb}-{payload.get('attempt_no', 1)}"
            brand = payload.get("brand") or "Unknown"

            need_ndr = ndr_id not in existing_ndr_ids
            need_conv = start_conversations and (awb not in existing_conv_awbs)
            if not need_ndr and not need_conv:
                continue

            brand_cfg = brands_by_name.get(brand)
            if brand_cfg is None:
                brand_cfg = BrandConfig(brand=brand)
                stage1_brands.append(brand_cfg)
                brands_by_name[brand] = brand_cfg

            cust_raw = payload.get("customer") or {}
            phone_raw = cust_raw.get("phone") or f"0000000000_{awb}"
            p_hash = hash_phone(phone_raw)
            customer = customers_by_hash.get(p_hash)
            if customer is None:
                customer = Customer(
                    id=new_uuid(),
                    name=cust_raw.get("name") or "Customer",
                    phone_hash=p_hash,
                    phone_masked=mask_phone(phone_raw),
                    preferred_language=cust_raw.get("preferred_language"),
                )
                stage1_customers.append(customer)
                customers_by_hash[p_hash] = customer

            addr = payload.get("address") or {}
            if awb not in existing_awbs:
                ship_opted_out = bool(False if source in ("eval", "sandbox") else customer.opted_out)
                stage2_shipments.append(
                    Shipment(
                        awb=awb,
                        brand=brand,
                        customer_id=customer.id,
                        status="NDR",
                        payment_mode=payload.get("payment_mode") or "COD",
                        cod_amount=int(payload.get("cod_amount") or 0),
                        address_line1=addr.get("line1") or "",
                        address_landmark=addr.get("landmark"),
                        address_city=addr.get("city") or "",
                        address_pincode=addr.get("pincode") or "",
                        opted_out=ship_opted_out,
                        items_json=payload.get("items") or [],
                    )
                )
                existing_awbs.add(awb)

            reason_code = payload.get("reason_code") or "CUSTOMER_NOT_REACHABLE"
            attempted_at = _parse_iso(payload.get("attempted_at"))

            if need_ndr:
                attempt_no = int(payload.get("attempt_no") or 1)
                stage3_ndrs.append(
                    NdrEvent(
                        id=new_uuid(),
                        ndr_id=ndr_id,
                        awb=awb,
                        brand=brand,
                        reason_code=reason_code,
                        courier_remark=payload.get("courier_remark") or "",
                        attempt_no=attempt_no,
                        attempted_at=attempted_at,
                        source=source,
                        tms_status=payload.get("status") or "open",
                        raw_payload={"ndr_id": ndr_id, "reason_code": reason_code, "attempt_no": attempt_no},
                    )
                )
                existing_ndr_ids.add(ndr_id)
                ingested_new += 1

                ext_key = hashlib.sha256(f"{awb}|NDR_INGESTED|{ndr_id}".encode("utf-8")).hexdigest()[:40]
                if ext_key not in existing_ext_keys:
                    stage3_timelines.append(
                        ShipmentTimeline(
                            id=new_uuid(),
                            awb=awb,
                            source="agent",
                            event_type="NDR_INGESTED",
                            detail=f"{reason_code} (attempt {attempt_no}, source={source})",
                            event_at=attempted_at,
                            external_key=ext_key,
                        )
                    )
                    existing_ext_keys.add(ext_key)

            if need_conv:
                lang = cust_raw.get("preferred_language") or customer.preferred_language or "en"
                supported = brand_cfg.supported_languages or ["en", "hi", "hinglish", "ta"]
                if lang not in supported:
                    lang = "en"
                opted_out = bool(customer.opted_out or (awb in opt_out_awbs) or (p_hash in opt_out_hashes))
                conv_id = new_uuid()
                stage2_convs.append(
                    Conversation(
                        id=conv_id,
                        awb=awb,
                        ndr_id=ndr_id,
                        customer_id=customer.id,
                        brand=brand,
                        reason_code=reason_code,
                        language=lang,
                        status="opted_out" if opted_out else "awaiting_customer",
                        state="opted_out" if opted_out else "greeting_sent",
                        collected_data={},
                        opted_out=opted_out,
                        eval_mode=False,
                        channel="web_simulator",
                        llm_mode=llm_mode,
                    )
                )
                existing_conv_awbs.add(awb)
                convs_started += 1

                if not opted_out:
                    greet = greeting_message(
                        reason_code=reason_code,
                        brand=brand,
                        customer_name=customer.name,
                        cod_amount=int(payload.get("cod_amount") or 0),
                        language=lang,
                        tone=brand_cfg.tone,
                        custom_greeting=brand_cfg.custom_greeting,
                    )
                    stage3_msgs.append(
                        Message(
                            id=new_uuid(),
                            conversation_id=conv_id,
                            sender="agent",
                            text=greet,
                            language=lang,
                            intent="greeting",
                            is_reminder=False,
                        )
                    )
                    stage3_timelines.append(
                        ShipmentTimeline(
                            id=new_uuid(),
                            awb=awb,
                            source="agent",
                            event_type="CONVERSATION_STARTED",
                            detail=f"Sent opening WhatsApp message ({lang}) for {reason_code}",
                            event_at=datetime.now(timezone.utc),
                        )
                    )

        if not (stage1_brands or stage1_customers or stage2_shipments or stage2_convs or stage3_ndrs or stage3_msgs or stage3_timelines):
            continue

        if stage1_brands or stage1_customers:
            db.add_all(stage1_brands + stage1_customers)
            db.flush()
        if stage2_shipments or stage2_convs:
            db.add_all(stage2_shipments + stage2_convs)
            db.flush()
        if stage3_ndrs or stage3_msgs or stage3_timelines:
            db.add_all(stage3_ndrs + stage3_msgs + stage3_timelines)
        db.commit()

    return ingested_new, convs_started
