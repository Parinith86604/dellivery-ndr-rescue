import asyncio
import json
from pathlib import Path
import time
import httpx
import pytest
import respx

from backend.app.models import IdempotencyRecord, NdrEvent, Shipment, ShipmentTimeline, TmsWriteOperation
from backend.app.tms.client import TmsClient
from backend.app.tms.ingestion import ingest_ndr_payload
from backend.app.tms.rate_limiter import KeyRateLimiterRegistry


@pytest.mark.asyncio
async def test_tms_auth_and_pagination():
    with respx.mock() as mock:
        def _page_handler(request: httpx.Request) -> httpx.Response:
            assert request.headers.get("Authorization") == "Bearer tms_secret_test"
            page = int(request.url.params.get("page", "1"))
            if page == 1:
                return httpx.Response(
                    200,
                    json={
                        "data": [{"ndr_id": "NDR1", "awb": "DLV1"}, {"ndr_id": "NDR2", "awb": "DLV2"}],
                        "page": 1,
                        "per_page": 2,
                        "total": 3,
                        "next_page": 2,
                    },
                )
            return httpx.Response(
                200,
                json={
                    "data": [{"ndr_id": "NDR2", "awb": "DLV2"}, {"ndr_id": "NDR3", "awb": "DLV3"}],
                    "page": 2,
                    "per_page": 2,
                    "total": 3,
                    "next_page": None,
                },
            )

        mock.get("https://tms.test/v1/ndr").mock(side_effect=_page_handler)
        client = TmsClient(api_key="tms_secret_test", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))
        items = await client.fetch_all_ndrs(per_page=2)
        assert [i["ndr_id"] for i in items] == ["NDR1", "NDR2", "NDR3"]


@pytest.mark.asyncio
async def test_tms_full_pagination_exceeds_10_pages_and_accounts_for_2000_source_events(db_session):
    """Verify full pagination past 10 pages (40 pages x 50 = 2,000 events) reaches next_page=None."""
    pack_path = Path("data/source_pack/ndr_events.jsonl")
    source_events = [json.loads(line) for line in pack_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(source_events) == 2000

    per_page = 50
    total_pages = (len(source_events) + per_page - 1) // per_page  # 40 pages (> 10 pages)
    assert total_pages == 40

    with respx.mock() as mock:
        def _paged_2000(request: httpx.Request) -> httpx.Response:
            page = int(request.url.params.get("page", "1"))
            start = (page - 1) * per_page
            chunk = source_events[start : start + per_page]
            next_p = page + 1 if page < total_pages else None
            return httpx.Response(
                200,
                json={"data": chunk, "page": page, "per_page": per_page, "total": len(source_events), "next_page": next_p},
            )

        mock.get("https://tms.test/v1/ndr").mock(side_effect=_paged_2000)
        client = TmsClient(api_key="tms_secret_test", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0))
        items, pages_fetched, reached_end = await client.fetch_all_ndrs_paginated(per_page=per_page)
        assert pages_fetched == 40
        assert reached_end is True
        assert len(items) == 2000

        from backend.app.models import Conversation
        from backend.app.tms.ingestion import batch_ingest_ndrs_and_start_conversations

        ingested, started = batch_ingest_ndrs_and_start_conversations(db_session, items, source="poll", start_conversations=True)
        assert ingested == 2000
        assert started == 2000
        assert db_session.query(NdrEvent).count() == 2000
        assert db_session.query(Conversation).count() == 2000

        # Second pass on same 2,000 items is completely deduplicated
        ingested2, started2 = batch_ingest_ndrs_and_start_conversations(db_session, items, source="poll", start_conversations=True)
        assert ingested2 == 0
        assert started2 == 0


@pytest.mark.asyncio
async def test_rate_limiter_enforces_window():
    limiter = KeyRateLimiterRegistry(max_requests_per_minute=2, window_seconds=0.35)
    t0 = time.monotonic()
    await limiter.acquire("keyA")
    await limiter.acquire("keyA")
    waited = await limiter.acquire("keyA")
    elapsed = time.monotonic() - t0
    assert waited > 0.2
    assert elapsed >= 0.3


@pytest.mark.asyncio
async def test_retry_after_429_and_500_recovery():
    calls = {"count": 0}
    with respx.mock() as mock:
        def _flaky(request: httpx.Request) -> httpx.Response:
            calls["count"] += 1
            if calls["count"] == 1:
                return httpx.Response(429, headers={"Retry-After": "0.1"})
            if calls["count"] == 2:
                return httpx.Response(500, json={"error": {"code": "INTERNAL"}})
            return httpx.Response(200, json={"pincode": "560038", "valid": True, "serviceable": True})

        mock.get("https://tms.test/v1/pincodes/560038").mock(side_effect=_flaky)
        client = TmsClient(
            api_key="k",
            base_url="https://tms.test",
            rate_limiter=KeyRateLimiterRegistry(0),
            backoff_base_seconds=0.05,
        )
        res = await client.check_pincode("560038")
        assert res["serviceable"] is True
        assert calls["count"] == 3


@pytest.mark.asyncio
async def test_lost_write_response_reconciles_from_timeline_with_same_idempotency_key(db_session):
    ingest_ndr_payload(
        db_session,
        {
            "ndr_id": "NDR-LOST-1",
            "awb": "DLVLOST1",
            "brand": "Wakefit",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "customer": {"name": "Asha", "phone": "9876543210"},
            "address": {"line1": "10 MG Road", "city": "Bengaluru", "pincode": "560038"},
        },
    )

    seen_keys = []
    post_calls = {"n": 0}

    with respx.mock() as mock:
        def _lost_post(request: httpx.Request) -> httpx.Response:
            post_calls["n"] += 1
            seen_keys.append(request.headers.get("Idempotency-Key"))
            # Simulate TMS applying the write but dropping the HTTP response
            raise httpx.ReadTimeout("Simulated response lost after TMS commit")

        def _get_ship(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "awb": "DLVLOST1",
                    "brand": "Wakefit",
                    "status": "REATTEMPT_SCHEDULED",
                    "payment_mode": "COD",
                    "cod_amount": 499,
                    "address": {"line1": "10 MG Road", "city": "Bengaluru", "pincode": "560038"},
                    "next_attempt": {"date": "2026-12-22", "slot": "morning"},
                    "opted_out": False,
                    "timeline": [
                        {"at": "2026-12-21T08:00:00Z", "event": "REATTEMPT_SCHEDULED", "detail": "2026-12-22 morning"}
                    ],
                },
            )

        mock.post("https://tms.test/v1/shipments/DLVLOST1/reattempt").mock(side_effect=_lost_post)
        mock.get("https://tms.test/v1/shipments/DLVLOST1").mock(side_effect=_get_ship)

        client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0), backoff_base_seconds=0.02)
        res = await client.execute_idempotent_write(
            db_session,
            awb="DLVLOST1",
            action_type="reattempt",
            path="/v1/shipments/DLVLOST1/reattempt",
            payload={"date": "2026-12-22", "slot": "morning", "note": "test"},
            action_dedup_key="reattempt:DLVLOST1:conv1",
        )
        assert res["status"] == "REATTEMPT_SCHEDULED"
        assert post_calls["n"] == 1  # Reconciled immediately without sending a second POST!

        op = db_session.query(TmsWriteOperation).filter(TmsWriteOperation.awb == "DLVLOST1").first()
        assert op.status == "reconciled"
        assert op.reconciled_from_timeline is True

        # Calling the same logical operation again MUST NOT hit TMS POST again
        res2 = await client.execute_idempotent_write(
            db_session,
            awb="DLVLOST1",
            action_type="reattempt",
            path="/v1/shipments/DLVLOST1/reattempt",
            payload={"date": "2026-12-22", "slot": "morning", "note": "test"},
            action_dedup_key="reattempt:DLVLOST1:conv1",
        )
        assert post_calls["n"] == 1
        assert res2["status"] == "REATTEMPT_SCHEDULED"


@pytest.mark.asyncio
async def test_retry_reuses_exact_same_idempotency_key_when_not_yet_committed(db_session):
    ingest_ndr_payload(
        db_session,
        {
            "ndr_id": "NDR-RETRY-1",
            "awb": "DLVRET1",
            "brand": "Plum",
            "reason_code": "COD_NOT_READY",
            "customer": {"name": "Raj", "phone": "9811112222"},
            "address": {"line1": "22 Link Rd", "city": "Mumbai", "pincode": "400013"},
        },
    )
    keys = []
    attempts = {"n": 0}
    with respx.mock() as mock:
        def _post_pay(request: httpx.Request) -> httpx.Response:
            attempts["n"] += 1
            keys.append(request.headers.get("Idempotency-Key"))
            if attempts["n"] < 3:
                return httpx.Response(500, json={"error": {"code": "INTERNAL"}})
            return httpx.Response(
                200,
                json={"awb": "DLVRET1", "status": "NDR", "payment_mode": "PREPAID_PENDING", "payment_link": "https://pay.dellivery.example/DLVRET1"},
            )

        mock.post("https://tms.test/v1/shipments/DLVRET1/payment-mode").mock(side_effect=_post_pay)
        mock.get("https://tms.test/v1/shipments/DLVRET1").mock(
            return_value=httpx.Response(200, json={"awb": "DLVRET1", "status": "NDR", "payment_mode": "COD", "timeline": []})
        )

        client = TmsClient(api_key="k", base_url="https://tms.test", rate_limiter=KeyRateLimiterRegistry(0), backoff_base_seconds=0.01)
        res = await client.execute_idempotent_write(
            db_session,
            awb="DLVRET1",
            action_type="payment-mode",
            path="/v1/shipments/DLVRET1/payment-mode",
            payload={"mode": "prepaid"},
            action_dedup_key="prepaid:DLVRET1:conv1",
        )
        assert res["payment_mode"] == "PREPAID_PENDING"
        assert len(keys) == 3
        assert len(set(keys)) == 1  # Exact same Idempotency-Key across all 3 attempts!


def test_duplicate_ndr_ingestion_is_deduplicated(db_session):
    payload = {
        "ndr_id": "NDRDUP001",
        "awb": "DLVDUP1",
        "brand": "boAt",
        "reason_code": "ADDRESS_ISSUE",
        "customer": {"name": "Vikram", "phone": "9988776655"},
        "address": {"line1": "12 Park St", "city": "Delhi", "pincode": "110016"},
    }
    _, created1 = ingest_ndr_payload(db_session, payload, source="poll")
    _, created2 = ingest_ndr_payload(db_session, payload, source="webhook")
    assert created1 is True
    assert created2 is False
    assert db_session.query(NdrEvent).filter(NdrEvent.ndr_id == "NDRDUP001").count() == 1
