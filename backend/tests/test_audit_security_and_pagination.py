from datetime import datetime, timedelta, timezone
import logging

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from backend.app.agent.orchestrator import ConversationOrchestrator
from backend.app.brand_seed import ensure_default_brands
from backend.app.config import get_settings
from backend.app.database import Base, ensure_schema_migrations, get_db
from backend.app.main import create_app
from backend.app.models import Conversation
from backend.app.safety.crypto import (
    ENC_PREFIX,
    decrypt_eval_tms_api_key,
    encrypt_eval_tms_api_key,
)
from backend.app.safety.logging_filter import PiiRedactingFilter, configure_safe_logging
from backend.app.tms.ingestion import ingest_ndr_payload


def test_pii_logging_filter_redacts_addresses_names_tokens_and_payloads(caplog):
    configure_safe_logging("INFO")
    caplog.set_level(logging.INFO)

    app_logger = logging.getLogger("backend.app.audit_log_test")
    with caplog.at_level(logging.INFO):
        app_logger.info(
            "Dispatching for Customer Ananya Sharma at 108, Civil Lines, Bengaluru 560038, "
            "AWB DLV13ED100000, phone +91 9845012345, key Bearer tms_live_secret_987"
        )
        app_logger.warning(
            "Alternate delivery Mr. Suresh Menon to Flat 302, Shanti Apartments, Sector 21, "
            "pin 110033, contact 98765-43210, api_key=tms_secondary_token_42"
        )
        app_logger.info(
            "Incoming event payload=%s",
            {
                "awb": "DLV99887766",
                "tms_api_key": "tms_payload_secret_key",
                "customer": {"name": "Kavya Pillai", "phone": "9215336851"},
                "address": {"line1": "332, Gandhi Nagar", "pincode": "400013"},
                "text": "RAW_CUSTOMER_CHAT_MESSAGE_SHOULD_NOT_LOG",
            },
        )
        app_logger.info("customer_text='ANOTHER_RAW_CUSTOMER_TEXT_99' for B-17, Green Park Extension")

    joined = caplog.text + "\n" + "\n".join(str(r.args) for r in caplog.records if r.args)
    sensitive_values = [
        "Ananya Sharma",
        "108, Civil Lines",
        "560038",
        "DLV13ED100000",
        "9845012345",
        "tms_live_secret_987",
        "Suresh Menon",
        "Flat 302",
        "Shanti Apartments",
        "Sector 21",
        "110033",
        "98765-43210",
        "tms_secondary_token_42",
        "DLV99887766",
        "tms_payload_secret_key",
        "Kavya Pillai",
        "9215336851",
        "332, Gandhi Nagar",
        "400013",
        "RAW_CUSTOMER_CHAT_MESSAGE_SHOULD_NOT_LOG",
        "ANOTHER_RAW_CUSTOMER_TEXT_99",
        "Green Park Extension",
    ]
    for secret in sensitive_values:
        assert secret not in joined, f"Sensitive PII/payload leaked to logs: {secret}"


def test_uvicorn_access_formatter_compatibility_with_pii_filter():
    from uvicorn.logging import AccessFormatter

    redactor = PiiRedactingFilter()
    record = logging.LogRecord(
        name="uvicorn.access",
        level=logging.INFO,
        pathname="uvicorn",
        lineno=1,
        msg='%s - "%s %s HTTP/%s" %d',
        args=("10.29.158.196:0", "GET", "/api/pincodes/560038?awb=DLV13ED100000", "1.1", 200),
        exc_info=None,
    )
    assert redactor.filter(record) is True
    formatted = AccessFormatter().format(record)
    assert "560038" not in formatted
    assert "DLV13ED100000" not in formatted
    assert "GET" in formatted
    assert "200" in formatted


def test_eval_and_tms_failures_never_log_raw_messages_or_pii(db_session, caplog):
    get_settings.cache_clear()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    caplog.set_level(logging.INFO)

    sentinel_name = "Zorawar Kulkarni"
    sentinel_addr = "46, Indiranagar 2nd Stage"
    sentinel_pin = "560038"
    sentinel_awb = "DLVLOGAUDIT99"
    sentinel_phone = "9822011223"
    sentinel_key = "tms_audit_eval_key_777"
    sentinel_msg = "SENTINEL_RAW_CUSTOMER_MESSAGE_DO_NOT_LOG tomorrow evening please"

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://d2fx6o52qv8n2b.cloudfront.net/v1/ndr").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDRLOGAUDIT99",
                            "awb": sentinel_awb,
                            "brand": "Wakefit",
                            "reason_code": "CUSTOMER_NOT_REACHABLE",
                            "cod_amount": 699,
                            "customer": {"name": sentinel_name, "phone": sentinel_phone, "preferred_language": "en"},
                            "address": {"line1": sentinel_addr, "city": "Bengaluru", "pincode": sentinel_pin},
                        }
                    ],
                    "page": 1,
                    "per_page": 10,
                    "total": 1,
                    "next_page": None,
                },
            )
        )
        mock.get(f"https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/{sentinel_awb}").mock(
            return_value=httpx.Response(
                200,
                json={
                    "awb": sentinel_awb,
                    "brand": "Wakefit",
                    "status": "NDR",
                    "payment_mode": "COD",
                    "cod_amount": 699,
                    "address": {"line1": sentinel_addr, "city": "Bengaluru", "pincode": sentinel_pin},
                    "timeline": [],
                },
            )
        )
        # First reattempt write returns 500 to force TMS client warning log, second succeeds
        mock.post(f"https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/{sentinel_awb}/reattempt").mock(
            side_effect=[
                httpx.Response(500, json={"error": "transient"}),
                httpx.Response(
                    200,
                    json={"awb": sentinel_awb, "status": "REATTEMPT_SCHEDULED", "next_attempt": {"date": "2026-12-22", "slot": "evening"}},
                ),
            ]
        )

        with TestClient(app) as client:
            r_start = client.post("/api/eval/conversations", json={"awb": sentinel_awb, "tms_api_key": sentinel_key})
            assert r_start.status_code == 200
            cid = r_start.json()["conversation_id"]

            r_msg = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": sentinel_msg})
            assert r_msg.status_code == 200
            r_confirm = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
            assert r_confirm.status_code == 200

    captured = caplog.text + "\n" + "\n".join(str(r.msg) + str(r.args) for r in caplog.records)
    for forbidden in (
        sentinel_name,
        sentinel_addr,
        "Indiranagar 2nd Stage",
        sentinel_pin,
        sentinel_awb,
        sentinel_phone,
        sentinel_key,
        "SENTINEL_RAW_CUSTOMER_MESSAGE_DO_NOT_LOG",
    ):
        assert forbidden not in captured, f"Forbidden value found in captured logs: {forbidden}"


def test_eval_tms_api_key_encrypted_at_rest_never_exposed_and_decrypted_only_for_tms(db_session, caplog):
    get_settings.cache_clear()
    settings = get_settings()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    caplog.set_level(logging.DEBUG)

    secret_tms_key = "tms_eval_confidential_9911223344"
    saw_auth_headers: list[str] = []

    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://d2fx6o52qv8n2b.cloudfront.net/v1/ndr").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDRCRYPT1",
                            "awb": "DLVCRYPT1",
                            "brand": "boAt",
                            "reason_code": "COD_NOT_READY",
                            "cod_amount": 499,
                            "customer": {"name": "Neha Joshi", "phone": "9812340001", "preferred_language": "en"},
                            "address": {"line1": "12 MG Road", "city": "Pune", "pincode": "411001"},
                        }
                    ],
                    "page": 1,
                    "per_page": 10,
                    "total": 1,
                    "next_page": None,
                },
            )
        )
        mock.get("https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/DLVCRYPT1").mock(
            return_value=httpx.Response(
                200,
                json={"awb": "DLVCRYPT1", "brand": "boAt", "status": "NDR", "payment_mode": "COD", "cod_amount": 499, "timeline": []},
            )
        )

        def _payment_mode(req: httpx.Request) -> httpx.Response:
            saw_auth_headers.append(req.headers.get("Authorization", ""))
            return httpx.Response(
                200,
                json={"awb": "DLVCRYPT1", "status": "NDR", "payment_mode": "PREPAID_PENDING", "payment_link": "https://pay.example/DLVCRYPT1"},
            )

        mock.post("https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/DLVCRYPT1/payment-mode").mock(side_effect=_payment_mode)

        with TestClient(app) as client:
            r_start = client.post("/api/eval/conversations", json={"awb": "DLVCRYPT1", "tms_api_key": secret_tms_key})
            assert r_start.status_code == 200
            assert secret_tms_key not in r_start.text
            cid = r_start.json()["conversation_id"]

            # Inspect raw persisted DB column directly via SQL — must be AEAD ciphertext, never plaintext
            raw_stored = db_session.execute(
                text("SELECT eval_tms_api_key FROM conversations WHERE id = :id"), {"id": cid}
            ).scalar_one()
            assert raw_stored.startswith(ENC_PREFIX)
            assert secret_tms_key not in raw_stored
            assert decrypt_eval_tms_api_key(raw_stored) == secret_tms_key

            # Tampered or plaintext values MUST be rejected
            with pytest.raises(ValueError):
                decrypt_eval_tms_api_key(raw_stored[:-4] + "XXXX")
            with pytest.raises(ValueError):
                decrypt_eval_tms_api_key("tms_unencrypted_key")

            # Execute eval conversation turn -> decrypts only to authenticate TMS write
            r1 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Send me a UPI link, I will pay now"})
            assert r1.status_code == 200
            assert secret_tms_key not in r1.text
            r2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
            assert r2.status_code == 200
            assert secret_tms_key not in r2.text
            assert saw_auth_headers == [f"Bearer {secret_tms_key}"]

            # Authenticated ops endpoints must never return eval_tms_api_key or raw secret
            assert client.post(
                "/api/auth/login", json={"email": settings.demo_ops_email, "password": settings.demo_ops_password}
            ).status_code == 200
            detail_resp = client.get(f"/api/conversations/{cid}")
            assert detail_resp.status_code == 200
            assert "eval_tms_api_key" not in detail_resp.json()["conversation"]
            assert secret_tms_key not in detail_resp.text

    assert secret_tms_key not in caplog.text


def test_migration_encrypts_legacy_plaintext_eval_tms_keys_safely(tmp_path):
    db_file = tmp_path / "legacy_keys.db"
    eng = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=eng)
    Sess = sessionmaker(bind=eng, autoflush=False, autocommit=False, expire_on_commit=False)
    db = Sess()
    ensure_default_brands(db)

    ingest_ndr_payload(
        db,
        {
            "ndr_id": "NDRMIG1",
            "awb": "DLVMIG1",
            "brand": "Wakefit",
            "reason_code": "COD_NOT_READY",
            "customer": {"name": "Mina", "phone": "9800001111", "preferred_language": "en"},
            "address": {"line1": "1 Test St", "city": "Delhi", "pincode": "110001"},
        },
    )
    ingest_ndr_payload(
        db,
        {
            "ndr_id": "NDRMIG2",
            "awb": "DLVMIG2",
            "brand": "Plum",
            "reason_code": "COD_NOT_READY",
            "customer": {"name": "Tara", "phone": "9800002222", "preferred_language": "en"},
            "address": {"line1": "2 Test St", "city": "Delhi", "pincode": "110001"},
        },
    )
    db.commit()

    already_enc = encrypt_eval_tms_api_key("tms_already_encrypted_key")
    # Simulate legacy rows stored before encryption-at-rest existed
    with eng.begin() as conn:
        cust_id1 = conn.execute(text("SELECT customer_id FROM shipments WHERE awb='DLVMIG1'")).scalar_one()
        cust_id2 = conn.execute(text("SELECT customer_id FROM shipments WHERE awb='DLVMIG2'")).scalar_one()
        conn.execute(
            text(
                "INSERT INTO conversations (id, awb, ndr_id, customer_id, brand, reason_code, language, status, state, "
                "collected_data, human_takeover, needs_human, reminder_sent, opted_out, eval_mode, channel, "
                "eval_tms_api_key, llm_mode, llm_tokens_used, estimated_cost_inr, voice_call_triggered, "
                "started_at, updated_at) "
                "VALUES ('conv-legacy', 'DLVMIG1', 'NDRMIG1', :c1, 'Wakefit', 'COD_NOT_READY', 'en', 'awaiting_customer', 'greeting_sent', "
                "'{}', 0, 0, 0, 0, 1, 'eval_api', 'tms_legacy_plaintext_key_123', 'deterministic', 0, 0.0, 0, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {"c1": cust_id1},
        )
        conn.execute(
            text(
                "INSERT INTO conversations (id, awb, ndr_id, customer_id, brand, reason_code, language, status, state, "
                "collected_data, human_takeover, needs_human, reminder_sent, opted_out, eval_mode, channel, "
                "eval_tms_api_key, llm_mode, llm_tokens_used, estimated_cost_inr, voice_call_triggered, "
                "started_at, updated_at) "
                "VALUES ('conv-enc', 'DLVMIG2', 'NDRMIG2', :c2, 'Plum', 'COD_NOT_READY', 'en', 'awaiting_customer', 'greeting_sent', "
                "'{}', 0, 0, 0, 0, 1, 'eval_api', :enc, 'deterministic', 0, 0.0, 0, "
                "CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
            ),
            {"c2": cust_id2, "enc": already_enc},
        )

    ensure_schema_migrations(eng)

    with eng.begin() as conn:
        migrated_val = conn.execute(text("SELECT eval_tms_api_key FROM conversations WHERE id='conv-legacy'")).scalar_one()
        untouched_enc = conn.execute(text("SELECT eval_tms_api_key FROM conversations WHERE id='conv-enc'")).scalar_one()

    assert migrated_val.startswith(ENC_PREFIX)
    assert "tms_legacy_plaintext_key_123" not in migrated_val
    assert decrypt_eval_tms_api_key(migrated_val) == "tms_legacy_plaintext_key_123"
    assert untouched_enc == already_enc
    assert decrypt_eval_tms_api_key(untouched_enc) == "tms_already_encrypted_key"

    # Second run is idempotent
    ensure_schema_migrations(eng)
    db.close()
    eng.dispose()


def test_ndr_pagination_2009_records_offset_1950_returns_59_deterministically(db_session):
    from backend.app.tms.ingestion import batch_ingest_ndrs_and_start_conversations

    settings = get_settings()
    base_ts = datetime(2026, 12, 20, 12, 0, 0, tzinfo=timezone.utc)

    # Seed 2,009 records including tied timestamps in tail slice to test deterministic ordering
    payloads = []
    for i in range(2009):
        awb = f"DLVPAG{i:04d}"
        ndr_id = f"NDRPAG{i:04d}"
        # First 1900 have strictly increasing timestamps; last 109 share identical timestamp
        ts = base_ts - timedelta(minutes=min(i, 1900))
        payloads.append(
            {
                "ndr_id": ndr_id,
                "awb": awb,
                "brand": "Wakefit",
                "reason_code": "CUSTOMER_NOT_REACHABLE",
                "attempted_at": ts.isoformat(),
                "customer": {"name": f"Cust {i}", "phone": f"98{i % 100000000:08d}", "preferred_language": "en"},
                "address": {"line1": f"{i + 1} Main St", "city": "Delhi", "pincode": "110001"},
            }
        )
    ingested, _ = batch_ingest_ndrs_and_start_conversations(
        db_session, payloads, source="poll", start_conversations=False
    )
    assert ingested == 2009

    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session
    with TestClient(app) as client:
        assert client.post(
            "/api/auth/login", json={"email": settings.demo_ops_email, "password": settings.demo_ops_password}
        ).status_code == 200

        r_tail = client.get("/api/ndrs?limit=100&offset=1950")
        assert r_tail.status_code == 200
        body = r_tail.json()
        assert body["total"] == 2009
        assert len(body["items"]) == 59

        r_prev = client.get("/api/ndrs?limit=50&offset=1900")
        assert r_prev.status_code == 200
        prev_ids = {item["ndr_id"] for item in r_prev.json()["items"]}
        tail_ids = {item["ndr_id"] for item in body["items"]}
        assert len(prev_ids) == 50
        assert len(tail_ids) == 59
        assert prev_ids.isdisjoint(tail_ids)
