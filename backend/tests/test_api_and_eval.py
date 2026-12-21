import httpx
import respx
from fastapi.testclient import TestClient

from backend.app.config import get_settings
from backend.app.database import get_db
from backend.app.main import create_app


def _test_client(db_session):
    app = create_app()

    def _override_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def test_eval_endpoints_exact_contract_and_tms_writeback(db_session):
    get_settings.cache_clear()
    with respx.mock(assert_all_called=False) as mock:
        mock.get("https://d2fx6o52qv8n2b.cloudfront.net/v1/ndr").mock(
            return_value=httpx.Response(
                200,
                json={
                    "data": [
                        {
                            "ndr_id": "NDREVAL99",
                            "awb": "DLVEVAL99",
                            "brand": "boAt",
                            "reason_code": "COD_NOT_READY",
                            "courier_remark": "Customer did not have cash",
                            "attempt_no": 1,
                            "payment_mode": "COD",
                            "cod_amount": 899,
                            "customer": {"name": "Rohan", "phone": "9900112233", "preferred_language": "en"},
                            "address": {"line1": "21 Park Lane", "city": "Delhi", "pincode": "110016"},
                            "items": [{"sku": "SKU1", "name": "Earbuds", "qty": 1}],
                        }
                    ],
                    "page": 1,
                    "per_page": 10,
                    "total": 1,
                    "next_page": None,
                },
            )
        )
        mock.get("https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/DLVEVAL99").mock(
            return_value=httpx.Response(
                200,
                json={
                    "awb": "DLVEVAL99",
                    "brand": "boAt",
                    "status": "NDR",
                    "payment_mode": "COD",
                    "cod_amount": 899,
                    "address": {"line1": "21 Park Lane", "city": "Delhi", "pincode": "110016"},
                    "timeline": [],
                },
            )
        )
        mock.post("https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/DLVEVAL99/payment-mode").mock(
            return_value=httpx.Response(
                200,
                json={
                    "awb": "DLVEVAL99",
                    "status": "NDR",
                    "payment_mode": "PREPAID_PENDING",
                    "payment_link": "https://pay.dellivery.example/DLVEVAL99",
                },
            )
        )

        with _test_client(db_session) as client:
            r_start = client.post("/api/eval/conversations", json={"awb": "DLVEVAL99", "tms_api_key": "tms_eval_key"})
            assert r_start.status_code == 200
            body = r_start.json()
            assert set(body.keys()) == {"conversation_id", "messages"}
            assert len(body["messages"]) == 1
            cid = body["conversation_id"]

            r_m1 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Send me a UPI link, I will pay now"})
            assert r_m1.status_code == 200
            assert "messages" in r_m1.json()

            r_m2 = client.post(f"/api/eval/conversations/{cid}/messages", json={"text": "Yes, correct"})
            assert r_m2.status_code == 200
            msgs2 = r_m2.json()["messages"]
            assert any("pay.dellivery.example/DLVEVAL99" in m["text"] for m in msgs2)


def test_eval_endpoints_disabled_when_flag_false(db_session, monkeypatch):
    monkeypatch.setenv("ENABLE_EVAL_ENDPOINTS", "false")
    get_settings.cache_clear()
    try:
        with _test_client(db_session) as client:
            resp = client.post("/api/eval/conversations", json={"awb": "X", "tms_api_key": "Y"})
            assert resp.status_code == 404
    finally:
        monkeypatch.delenv("ENABLE_EVAL_ENDPOINTS", raising=False)
        get_settings.cache_clear()


def test_human_takeover_and_ops_console_endpoints(db_session):
    get_settings.cache_clear()
    with _test_client(db_session) as client:
        # Ingest via webhook
        r_wh = client.post(
            "/api/webhooks/tms",
            json={
                "ndr_id": "NDRWH01",
                "awb": "DLVWH01",
                "brand": "Snitch",
                "reason_code": "CUSTOMER_REFUSED",
                "customer": {"name": "Dev", "phone": "9812345678", "preferred_language": "ta"},
                "address": {"line1": "5 Anna Nagar", "city": "Chennai", "pincode": "600020"},
            },
        )
        assert r_wh.status_code == 200
        cid = r_wh.json()["conversation_id"]

        # Takeover pauses AI replies
        assert client.post(f"/api/conversations/{cid}/takeover", json={"operator_name": "Fatima"}).status_code == 200
        r_cust = client.post(f"/api/conversations/{cid}/customer-reply", json={"text": "I never ordered this"})
        assert r_cust.json()["messages"] == []

        # Operator replies directly
        r_op = client.post(
            f"/api/conversations/{cid}/operator-message",
            json={"operator_name": "Fatima", "text": "Hi Dev, Fatima from Ops here. Shall I cancel?"},
        )
        assert r_op.status_code == 200

        # Resume agent
        assert client.post(f"/api/conversations/{cid}/resume", json={"operator_name": "Fatima"}).status_code == 200

        detail = client.get(f"/api/conversations/{cid}").json()
        assert detail["conversation"]["human_takeover"] is False
        assert len(detail["operator_actions"]) == 3
        assert client.get("/api/metrics").json()["total_ndrs"] >= 1
