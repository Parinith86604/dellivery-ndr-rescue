import asyncio
import hashlib
import json
import logging
import random
import re
import ssl
import uuid
from datetime import datetime, timezone
from typing import Any

import certifi
import httpx
from sqlalchemy.orm import Session

_SHARED_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())

from ..config import get_settings
from ..models import IdempotencyRecord, Shipment, ShipmentTimeline, TmsWriteOperation
from ..safety.pii import redact_pii
from .rate_limiter import KeyRateLimiterRegistry, rate_limiter_registry

logger = logging.getLogger(__name__)


def _safe_log_path(path: str) -> str:
    safe = re.sub(r"(/v1/shipments/)[^/?]+", r"\1[AWB_REDACTED]", path)
    safe = re.sub(r"(/v1/pincodes/)[^/?]+", r"\1[PINCODE_REDACTED]", safe)
    return redact_pii(safe, redact_addresses=True, redact_pincodes=True)


class TmsApiError(Exception):
    def __init__(self, message: str, status_code: int | None = None, body: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.body = body


class TmsValidationError(TmsApiError):
    """Non-retryable 4xx error from TMS."""


class TmsWriteError(TmsApiError):
    """Write failed or remained unconfirmed after retries and timeline reconciliation."""


def _canonical_hash(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _parse_retry_after(header_value: str | None, default: float = 2.0) -> float:
    if not header_value:
        return default
    try:
        return max(0.1, float(header_value.strip()))
    except ValueError:
        return default


def _is_write_reflected_in_shipment(action_type: str, payload: dict[str, Any], shipment_data: dict[str, Any]) -> bool:
    if not shipment_data:
        return False
    timeline = shipment_data.get("timeline") or []
    timeline_events = [(ev.get("event", ""), ev.get("detail", "")) for ev in timeline if isinstance(ev, dict)]

    if action_type == "reattempt":
        target_date = payload.get("date")
        target_slot = payload.get("slot")
        next_att = shipment_data.get("next_attempt") or {}
        if (
            shipment_data.get("status") == "REATTEMPT_SCHEDULED"
            and next_att.get("date") == target_date
            and next_att.get("slot") == target_slot
        ):
            return True
        for ev_name, detail in timeline_events:
            if ev_name == "REATTEMPT_SCHEDULED" and target_date and target_date in detail and (not target_slot or target_slot in detail):
                return True
        return False

    if action_type == "address":
        addr = shipment_data.get("address") or {}
        if (
            addr.get("pincode") == payload.get("pincode")
            and addr.get("line1") == payload.get("line1")
            and (not payload.get("landmark") or addr.get("landmark") == payload.get("landmark"))
        ):
            return True
        for ev_name, detail in timeline_events:
            if ev_name == "ADDRESS_UPDATED" and payload.get("pincode", "") in detail and payload.get("line1", "") in detail:
                return True
        return False

    if action_type == "payment-mode":
        if shipment_data.get("payment_mode") in ("PREPAID_PENDING", "PREPAID") or shipment_data.get("payment_link"):
            return True
        return any(ev_name == "PAYMENT_LINK_SENT" for ev_name, _ in timeline_events)

    if action_type == "rto":
        if shipment_data.get("status") == "RTO_CONFIRMED":
            return True
        return any(ev_name == "RTO_CONFIRMED" for ev_name, _ in timeline_events)

    if action_type == "opt-out":
        if shipment_data.get("opted_out") is True:
            return True
        return any(ev_name == "CUSTOMER_OPTED_OUT" for ev_name, _ in timeline_events)

    return False


class TmsClient:
    def __init__(
        self,
        api_key: str | None = None,
        base_url: str | None = None,
        rate_limiter: KeyRateLimiterRegistry | None = None,
        timeout_seconds: float | None = None,
        max_retries: int | None = None,
        backoff_base_seconds: float = 0.4,
    ):
        settings = get_settings()
        self.base_url = (base_url or settings.tms_base_url).rstrip("/")
        self.api_key = api_key if api_key is not None else settings.tms_api_key
        self.rate_limiter = rate_limiter or rate_limiter_registry
        self.timeout_seconds = timeout_seconds if timeout_seconds is not None else settings.tms_request_timeout_seconds
        self.max_retries = max_retries if max_retries is not None else settings.tms_max_retries
        self.backoff_base_seconds = backoff_base_seconds

    def _headers(self, extra: dict[str, str] | None = None, authenticated: bool = True) -> dict[str, str]:
        headers = {"User-Agent": "DelliveryNDRRescue/1.0"}
        if authenticated and self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if extra:
            headers.update(extra)
        return headers

    async def _request(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
        extra_headers: dict[str, str] | None = None,
        authenticated: bool = True,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        last_exc: Exception | None = None
        url = f"{self.base_url}{path}"
        limiter_key = self.api_key if authenticated and self.api_key else "__public__"

        async def _execute_with_client(client: httpx.AsyncClient) -> dict[str, Any]:
            nonlocal last_exc
            for attempt in range(self.max_retries + 1):
                await self.rate_limiter.acquire(limiter_key)
                try:
                    resp = await client.request(
                        method,
                        url,
                        params=params,
                        json=json_body,
                        headers=self._headers(extra=extra_headers, authenticated=authenticated),
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    logger.warning("TMS %s %s transport error on attempt %d: %s", method, _safe_log_path(path), attempt + 1, type(exc).__name__)
                    if attempt >= self.max_retries:
                        raise TmsApiError(f"TMS request failed after retries: {type(exc).__name__}") from exc
                    await asyncio.sleep(self._backoff_delay(attempt))
                    continue

                if resp.status_code == 429:
                    retry_after = _parse_retry_after(resp.headers.get("Retry-After"), default=2.0)
                    self.rate_limiter.notify_rate_limited(limiter_key, retry_after)
                    logger.warning("TMS 429 rate limited on %s %s; waiting %.2fs", method, _safe_log_path(path), retry_after)
                    if attempt >= self.max_retries:
                        raise TmsApiError("TMS rate limit exceeded after retries", status_code=429)
                    await asyncio.sleep(retry_after)
                    continue

                if resp.status_code >= 500:
                    logger.warning("TMS %d on %s %s (attempt %d)", resp.status_code, method, _safe_log_path(path), attempt + 1)
                    if attempt >= self.max_retries:
                        raise TmsApiError(f"TMS server error {resp.status_code}", status_code=resp.status_code, body=resp.text)
                    await asyncio.sleep(self._backoff_delay(attempt))
                    continue

                if 400 <= resp.status_code < 500:
                    try:
                        err_body = resp.json()
                    except Exception:
                        err_body = resp.text
                    raise TmsValidationError(f"TMS validation error {resp.status_code}", status_code=resp.status_code, body=err_body)

                return resp.json()

            raise TmsApiError(f"TMS request exhausted retries: {last_exc}")

        if http_client is not None:
            return await _execute_with_client(http_client)
        async with httpx.AsyncClient(timeout=self.timeout_seconds, verify=_SHARED_SSL_CONTEXT) as client:
            return await _execute_with_client(client)

    def _backoff_delay(self, attempt: int) -> float:
        base = self.backoff_base_seconds * (2 ** attempt)
        jitter = random.uniform(0.0, self.backoff_base_seconds * 0.5)
        return min(15.0, base + jitter)

    async def create_sandbox_tenant(self, name: str = "Dellivery NDR Rescue") -> dict[str, Any]:
        return await self._request("POST", "/v1/sandbox/tenants", json_body={"name": name}, authenticated=False)

    async def create_sandbox_ndr(
        self,
        reason_code: str = "CUSTOMER_NOT_REACHABLE",
        language: str = "en",
        customer_name: str = "Test Customer",
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/v1/sandbox/ndr",
            json_body={"reason_code": reason_code, "language": language, "customer_name": customer_name},
        )

    async def list_ndrs(
        self,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
        awb: str | None = None,
        http_client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        params: dict[str, Any] = {"status": status, "page": page, "per_page": per_page}
        if awb:
            params["awb"] = awb
        return await self._request("GET", "/v1/ndr", params=params, http_client=http_client)

    async def fetch_all_ndrs_paginated(
        self,
        status: str = "open",
        per_page: int = 50,
        max_pages: int | None = None,
    ) -> tuple[list[dict[str, Any]], int, bool]:
        """Paginate GET /v1/ndr until next_page is None (or optional max_pages cap).

        Returns (items, pages_fetched, reached_end).
        """
        collected: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        page: int | None = 1
        pages_fetched = 0

        async with httpx.AsyncClient(timeout=self.timeout_seconds, verify=_SHARED_SSL_CONTEXT) as shared_client:
            while page is not None and (max_pages is None or pages_fetched < max_pages):
                res = await self.list_ndrs(status=status, page=page, per_page=per_page, http_client=shared_client)
                for item in res.get("data") or []:
                    nid = item.get("ndr_id")
                    if nid and nid not in seen_ids:
                        seen_ids.add(nid)
                        collected.append(item)
                page = res.get("next_page")
                pages_fetched += 1
        return collected, pages_fetched, page is None

    async def fetch_all_ndrs(
        self,
        status: str = "open",
        per_page: int = 50,
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        items, _, _ = await self.fetch_all_ndrs_paginated(status=status, per_page=per_page, max_pages=max_pages)
        return items

    async def get_ndr_by_awb(self, awb: str) -> dict[str, Any] | None:
        for st in ("open", "closed"):
            res = await self.list_ndrs(status=st, page=1, per_page=10, awb=awb)
            items = res.get("data") or []
            if items:
                return items[0]
        return None

    async def get_shipment(self, awb: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/shipments/{awb}")

    async def check_pincode(self, pincode: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/pincodes/{pincode}")

    async def register_webhook(self, url: str) -> dict[str, Any]:
        return await self._request("POST", "/v1/webhooks", json_body={"url": url})

    async def execute_idempotent_write(
        self,
        db: Session,
        *,
        awb: str,
        action_type: str,
        path: str,
        payload: dict[str, Any],
        conversation_id: str | None = None,
        action_dedup_key: str | None = None,
    ) -> dict[str, Any]:
        dedup_key = action_dedup_key or f"{action_type}:{awb}:{conversation_id or _canonical_hash(payload)[:12]}"
        req_hash = _canonical_hash(payload)

        # 1. Check existing operation by dedup key (prevents duplicate reschedules/writes)
        existing_op = db.query(TmsWriteOperation).filter(TmsWriteOperation.action_dedup_key == dedup_key).first()
        if existing_op is not None:
            if existing_op.status in ("succeeded", "reconciled"):
                logger.info("Skipping duplicate TMS write %s (already %s)", action_type, existing_op.status)
                return existing_op.response_payload or {}
            idem_key = existing_op.idempotency_key
            op = existing_op
            idem = db.get(IdempotencyRecord, idem_key)
        else:
            # Extra safeguard against double-booking reattempt on the same shipment when already scheduled
            if action_type == "reattempt":
                shipment = db.get(Shipment, awb)
                if (
                    shipment is not None
                    and shipment.status == "REATTEMPT_SCHEDULED"
                    and shipment.next_attempt_date == payload.get("date")
                    and shipment.next_attempt_slot == payload.get("slot")
                ):
                    logger.info("Shipment %s already has identical reattempt scheduled; skipping duplicate write", "[AWB_REDACTED]")
                    return {
                        "awb": awb,
                        "status": shipment.status,
                        "next_attempt": {"date": shipment.next_attempt_date, "slot": shipment.next_attempt_slot},
                    }

            idem_key = f"ndr-{action_type}-{uuid.uuid4().hex[:20]}"
            idem = IdempotencyRecord(
                idempotency_key=idem_key,
                awb=awb,
                action_type=action_type,
                request_hash=req_hash,
                status="pending",
            )
            op = TmsWriteOperation(
                conversation_id=conversation_id,
                awb=awb,
                action_type=action_type,
                action_dedup_key=dedup_key,
                idempotency_key=idem_key,
                request_payload=payload,
                status="pending",
                attempts=0,
            )
            db.add(idem)
            db.add(op)
            db.commit()

        url = f"{self.base_url}{path}"
        limiter_key = self.api_key or "__public__"

        async with httpx.AsyncClient(timeout=self.timeout_seconds, verify=_SHARED_SSL_CONTEXT) as client:
            for attempt in range(self.max_retries + 1):
                # If resuming an uncertain op from an earlier failed attempt, reconcile BEFORE issuing another POST
                if op.status == "uncertain":
                    reconciled = await self._try_reconcile_with_shipment(db, op, idem, awb, action_type, payload)
                    if reconciled is not None:
                        return reconciled

                op.attempts += 1
                db.commit()

                await self.rate_limiter.acquire(limiter_key)
                try:
                    resp = await client.post(
                        url,
                        json=payload,
                        headers=self._headers(extra={"Idempotency-Key": idem_key}),
                    )
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    op.status = "uncertain"
                    op.last_error = f"Transport/Timeout: {type(exc).__name__}"
                    db.commit()
                    logger.warning(
                        "TMS write %s uncertain (response lost/timeout, attempt %d): %s",
                        action_type,
                        attempt + 1,
                        type(exc).__name__,
                    )
                    # Crucial: reconcile against shipment timeline immediately!
                    reconciled = await self._try_reconcile_with_shipment(db, op, idem, awb, action_type, payload)
                    if reconciled is not None:
                        return reconciled
                    if attempt >= self.max_retries:
                        op.status = "failed"
                        if idem:
                            idem.status = "failed"
                        db.commit()
                        raise TmsWriteError(f"TMS write {action_type} lost response and failed reconciliation") from exc
                    await asyncio.sleep(self._backoff_delay(attempt))
                    continue

                if resp.status_code == 429:
                    retry_after = _parse_retry_after(resp.headers.get("Retry-After"), default=2.0)
                    self.rate_limiter.notify_rate_limited(limiter_key, retry_after)
                    op.http_status = 429
                    op.last_error = f"429 Retry-After {retry_after}s"
                    db.commit()
                    if attempt >= self.max_retries:
                        op.status = "failed"
                        if idem:
                            idem.status = "failed"
                        db.commit()
                        raise TmsWriteError(f"TMS write {action_type} rate limited", status_code=429)
                    await asyncio.sleep(retry_after)
                    continue

                if resp.status_code >= 500:
                    op.status = "uncertain"
                    op.http_status = resp.status_code
                    op.last_error = f"HTTP {resp.status_code}"
                    db.commit()
                    reconciled = await self._try_reconcile_with_shipment(db, op, idem, awb, action_type, payload)
                    if reconciled is not None:
                        return reconciled
                    if attempt >= self.max_retries:
                        op.status = "failed"
                        if idem:
                            idem.status = "failed"
                        db.commit()
                        raise TmsWriteError(f"TMS write {action_type} failed with {resp.status_code}", status_code=resp.status_code)
                    await asyncio.sleep(self._backoff_delay(attempt))
                    continue

                if 400 <= resp.status_code < 500:
                    try:
                        err_body = resp.json()
                    except Exception:
                        err_body = resp.text
                    op.status = "failed"
                    op.http_status = resp.status_code
                    op.last_error = json.dumps(err_body)[:500]
                    if idem:
                        idem.status = "failed"
                        idem.response_status = resp.status_code
                    db.commit()
                    raise TmsValidationError(f"TMS write {action_type} rejected ({resp.status_code})", status_code=resp.status_code, body=err_body)

                data = resp.json()
                op.status = "succeeded"
                op.http_status = resp.status_code
                op.response_payload = data
                op.last_error = None
                if idem:
                    idem.status = "succeeded"
                    idem.response_status = resp.status_code
                    idem.response_body = data
                self._apply_tms_response_to_shipment(db, awb, action_type, data)
                db.commit()
                return data

        raise TmsWriteError(f"TMS write {action_type} did not complete")

    async def _try_reconcile_with_shipment(
        self,
        db: Session,
        op: TmsWriteOperation,
        idem: IdempotencyRecord | None,
        awb: str,
        action_type: str,
        payload: dict[str, Any],
    ) -> dict[str, Any] | None:
        try:
            shipment_data = await self.get_shipment(awb)
        except Exception as exc:
            logger.warning("Reconciliation GET shipment failed: %s", type(exc).__name__)
            return None

        if _is_write_reflected_in_shipment(action_type, payload, shipment_data):
            op.status = "reconciled"
            op.reconciled_from_timeline = True
            op.http_status = 200
            op.response_payload = shipment_data
            op.last_error = None
            if idem:
                idem.status = "reconciled"
                idem.response_status = 200
                idem.response_body = shipment_data
            self._apply_tms_response_to_shipment(db, awb, action_type, shipment_data)
            db.add(
                ShipmentTimeline(
                    awb=awb,
                    source="agent",
                    event_type="WRITE_BACK_RECONCILED",
                    detail=f"Reconciled {action_type} from TMS shipment timeline after uncertain response",
                    event_at=datetime.now(timezone.utc),
                    external_key=f"reconciled:{op.idempotency_key}",
                )
            )
            db.commit()
            logger.info("Reconciled uncertain %s write from TMS shipment timeline", action_type)
            return shipment_data
        return None

    @staticmethod
    def _apply_tms_response_to_shipment(db: Session, awb: str, action_type: str, data: dict[str, Any]) -> None:
        shipment = db.get(Shipment, awb)
        if shipment is None:
            return
        if data.get("status"):
            shipment.status = data["status"]
        if data.get("payment_mode"):
            shipment.payment_mode = data["payment_mode"]
        if "payment_link" in data:
            shipment.payment_link = data.get("payment_link")
        if "opted_out" in data:
            shipment.opted_out = bool(data.get("opted_out"))
        if data.get("next_attempt"):
            shipment.next_attempt_date = data["next_attempt"].get("date")
            shipment.next_attempt_slot = data["next_attempt"].get("slot")
        if data.get("address"):
            addr = data["address"]
            shipment.address_line1 = addr.get("line1") or shipment.address_line1
            shipment.address_landmark = addr.get("landmark") or shipment.address_landmark
            shipment.address_city = addr.get("city") or shipment.address_city
            shipment.address_pincode = addr.get("pincode") or shipment.address_pincode
        # Sync timeline items if returned
        for ev in data.get("timeline") or []:
            ext_key = hashlib.sha256(
                f"{awb}|{ev.get('at')}|{ev.get('event')}|{ev.get('detail', '')}".encode("utf-8")
            ).hexdigest()[:40]
            if not db.query(ShipmentTimeline).filter(ShipmentTimeline.external_key == ext_key).first():
                try:
                    ev_at = datetime.fromisoformat(str(ev.get("at")).replace("Z", "+00:00"))
                except Exception:
                    ev_at = datetime.now(timezone.utc)
                db.add(
                    ShipmentTimeline(
                        awb=awb,
                        source="tms",
                        event_type=ev.get("event", "TMS_EVENT"),
                        detail=ev.get("detail", ""),
                        event_at=ev_at,
                        external_key=ext_key,
                    )
                )
