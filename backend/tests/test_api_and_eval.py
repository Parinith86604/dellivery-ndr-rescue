import httpx
import respx
from fastapi.testclient import TestClient

from backend.app.config import get_settings
from backend.app.database import get_db
from backend.app.main import create_app
from backend.app.safety.auth import login_rate_limiter


def _test_client(db_session):
    app = create_app()

    def _override_db():
        try:
            yield db_session
        finally:
            pass

    app.dependency_overrides[get_db] = _override_db
    return TestClient(app)


def _login_ops(client: TestClient):
    settings = get_settings()
    resp = client.post("/api/auth/login", json={"email": settings.demo_ops_email, "password": settings.demo_ops_password})
    assert resp.status_code == 200
    return resp


def test_public_health_and_unauthenticated_ops_routes_return_401(db_session):
    get_settings.cache_clear()
    with _test_client(db_session) as client:
        # Public /health must work and expose zero PII
        h = client.get("/health")
        assert h.status_code == 200
        h_json = h.json()
        assert set(h_json.keys()) == {"status", "app", "eval_endpoints_enabled", "llm_mode", "tms_configured"}

        # Every ops route must reject unauthenticated callers with 401
        protected_gets = [
            "/api/auth/me",
            "/api/metrics",
            "/api/ndrs",
            "/api/conversations/fake-id",
            "/api/brands",
            "/api/pincodes/560038",
            "/api/evaluation/summary",
            "/api/audit/writes",
            "/api/scheduler/status",
        ]
        for path in protected_gets:
            r = client.get(path)
            assert r.status_code == 401, f"{path} returned {r.status_code} instead of 401"

        protected_posts = [
            ("/api/conversations/start/DLV1", {}),
            ("/api/conversations/fake-id/customer-reply", {"text": "hi"}),
            ("/api/conversations/fake-id/takeover", {"operator_name": "x"}),
            ("/api/conversations/fake-id/operator-message", {"operator_name": "x", "text": "hi"}),
            ("/api/conversations/fake-id/resume", {"operator_name": "x"}),
            ("/api/conversations/fake-id/reminder", {}),
            ("/api/conversations/fake-id/voice-fallback", {}),
            ("/api/tms/provision-sandbox", {}),
            ("/api/tms/sync", {"max_pages": 1}),
            ("/api/tms/sandbox-ndr", {"reason_code": "CUSTOMER_NOT_REACHABLE"}),
        ]
        for path, body in protected_posts:
            r = client.post(path, json=body)
            assert r.status_code == 401, f"POST {path} returned {r.status_code} instead of 401"

        assert client.put("/api/brands/Wakefit", json={"tone": "warm", "supported_languages": ["en"], "allowed_actions": ["reattempt"]}).status_code == 401


def test_session_cookie_flags_and_logout_revocation(db_session):
    get_settings.cache_clear()
    login_rate_limiter.clear()
    settings = get_settings()
    app = create_app()
    app.dependency_overrides[get_db] = lambda: db_session

    with TestClient(app, base_url="https://testserver") as client:
        # Wrong password rejected
        bad = client.post("/api/auth/login", json={"email": settings.demo_ops_email, "password": "wrong-password"})
        assert bad.status_code == 401

        # HTTPS request sets Secure, HttpOnly, SameSite=lax
        good = client.post(
            "/api/auth/login",
            json={"email": settings.demo_ops_email, "password": settings.demo_ops_password},
        )
        assert good.status_code == 200
        set_cookie = good.headers.get("set-cookie", "")
        assert "HttpOnly" in set_cookie
        assert "SameSite=lax" in set_cookie
        assert "Secure" in set_cookie
        assert "ndr_session=" in set_cookie

        # Authenticated access works over HTTPS
        assert client.get("/api/auth/me").status_code == 200
        assert client.get("/api/metrics").status_code == 200
        assert client.get("/api/ndrs").status_code == 200

        # Logout revokes session server-side
        saved_cookie = client.cookies.get("ndr_session")
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/metrics").status_code == 401

    # Replaying old cookie after logout on a fresh client also fails
    with TestClient(app, base_url="https://testserver") as client2:
        client2.cookies.set("ndr_session", saved_cookie)
        assert client2.get("/api/metrics").status_code == 401


def test_login_rate_limiting_blocks_brute_force_with_429(db_session):
    get_settings.cache_clear()
    login_rate_limiter.clear()
    settings = get_settings()
    try:
        with _test_client(db_session) as client:
            for _ in range(5):
                r = client.post("/api/auth/login", json={"email": settings.demo_ops_email, "password": "wrong"})
                assert r.status_code == 401
            # 6th attempt within window must be rate-limited with 429 and Retry-After
            r_limited = client.post("/api/auth/login", json={"email": settings.demo_ops_email, "password": settings.demo_ops_password})
            assert r_limited.status_code == 429
            assert "Retry-After" in r_limited.headers
    finally:
        login_rate_limiter.clear()


def test_webhook_requires_shared_secret(db_session):
    get_settings.cache_clear()
    settings = get_settings()
    payload = {
        "ndr_id": "NDRWHSEC01",
        "awb": "DLVWHSEC01",
        "brand": "Snitch",
        "reason_code": "CUSTOMER_REFUSED",
        "customer": {"name": "Dev", "phone": "9812345678", "preferred_language": "ta"},
        "address": {"line1": "5 Anna Nagar", "city": "Chennai", "pincode": "600020"},
    }
    with _test_client(db_session) as client:
        assert client.post("/api/webhooks/tms", json=payload).status_code == 401
        assert client.post("/api/webhooks/tms", json=payload, headers={"X-Webhook-Secret": "wrong"}).status_code == 401
        # Query-string secrets MUST be rejected so secrets do not leak into URLs/logs
        assert client.post(f"/api/webhooks/tms?secret={settings.effective_webhook_secret}", json=payload).status_code == 401

        ok = client.post(
            "/api/webhooks/tms",
            json=payload,
            headers={"X-Webhook-Secret": settings.effective_webhook_secret},
        )
        assert ok.status_code == 200
        assert ok.json()["received"] is True

        # Bearer header also accepted and deduplicates same ndr_id
        ok_bearer = client.post(
            "/api/webhooks/tms",
            json=payload,
            headers={"Authorization": f"Bearer {settings.effective_webhook_secret}"},
        )
        assert ok_bearer.status_code == 200
        assert ok_bearer.json()["deduplicated"] is True


def test_eval_endpoints_exact_contract_and_tms_writeback_publicly_accessible(db_session):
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
            # Must work WITHOUT operator login cookie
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

            # Authenticated ops console verifies metrics count confirmed rescue & 0 external WhatsApp
            _login_ops(client)
            m = client.get("/api/metrics").json()
            assert m["sandbox_environment"] is True
            assert m["external_whatsapp_delivered"] == 0
            assert m["simulated_outreach_sessions"] == 1
            assert m["customer_replied_conversations"] == 1
            assert m["rescued_shipments"] == 1


def test_eval_stop_does_not_poison_separate_awb_with_same_sandbox_phone(db_session):
    get_settings.cache_clear()
    with respx.mock(assert_all_called=False) as mock:
        for awb, rc in (("DLVSBX1", "CUSTOMER_NOT_REACHABLE"), ("DLVSBX2", "COD_NOT_READY")):
            mock.get("https://d2fx6o52qv8n2b.cloudfront.net/v1/ndr", params={"status": "open", "page": 1, "per_page": 10, "awb": awb}).mock(
                return_value=httpx.Response(
                    200,
                    json={
                        "data": [
                            {
                                "ndr_id": f"NDR-{awb}",
                                "awb": awb,
                                "brand": "Wakefit",
                                "reason_code": rc,
                                "customer": {"name": "Sandbox", "phone": "9167021521", "preferred_language": "en"},
                                "address": {"line1": "108 Civil Lines", "city": "Mumbai", "pincode": "400013"},
                            }
                        ],
                        "page": 1,
                        "per_page": 10,
                        "total": 1,
                        "next_page": None,
                    },
                )
            )
            mock.get(f"https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/{awb}").mock(
                return_value=httpx.Response(
                    200,
                    json={"awb": awb, "brand": "Wakefit", "status": "NDR", "payment_mode": "COD", "cod_amount": 399, "opted_out": False, "timeline": []},
                )
            )
        mock.post("https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/DLVSBX1/opt-out").mock(
            return_value=httpx.Response(200, json={"awb": "DLVSBX1", "opted_out": True})
        )
        mock.post("https://d2fx6o52qv8n2b.cloudfront.net/v1/shipments/DLVSBX2/payment-mode").mock(
            return_value=httpx.Response(200, json={"awb": "DLVSBX2", "payment_mode": "PREPAID_PENDING", "payment_link": "https://pay.dellivery.example/DLVSBX2"})
        )

        with _test_client(db_session) as client:
            c1 = client.post("/api/eval/conversations", json={"awb": "DLVSBX1", "tms_api_key": "k"}).json()["conversation_id"]
            r_stop = client.post(f"/api/eval/conversations/{c1}/messages", json={"text": "STOP"})
            assert len(r_stop.json()["messages"]) == 1
            assert client.post(f"/api/eval/conversations/{c1}/messages", json={"text": "hello"}).json()["messages"] == []

            # Second AWB sharing sandbox phone 9167021521 MUST still receive outreach and complete prepaid!
            r2_start = client.post("/api/eval/conversations", json={"awb": "DLVSBX2", "tms_api_key": "k"}).json()
            assert len(r2_start["messages"]) == 1
            c2 = r2_start["conversation_id"]
            client.post(f"/api/eval/conversations/{c2}/messages", json={"text": "Send UPI link"})
            r2_done = client.post(f"/api/eval/conversations/{c2}/messages", json={"text": "Yes, correct"}).json()
            assert any("DLVSBX2" in m["text"] for m in r2_done["messages"])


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


def test_human_takeover_and_honest_metrics_without_confirmed_tms_write(db_session):
    get_settings.cache_clear()
    settings = get_settings()
    with _test_client(db_session) as client:
        # Ingest via authenticated webhook
        r_wh = client.post(
            "/api/webhooks/tms",
            headers={"X-Webhook-Secret": settings.effective_webhook_secret},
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

        # Log in as operator
        _login_ops(client)

        # Before customer reply: contacted_customers == 0 (not inflated by greeting), simulated_outreach_sessions == 1
        m0 = client.get("/api/metrics").json()
        assert m0["simulated_outreach_sessions"] == 1
        assert m0["contacted_customers"] == 0
        assert m0["external_whatsapp_delivered"] == 0

        # Takeover pauses AI replies and attributes authenticated operator
        assert client.post(f"/api/conversations/{cid}/takeover", json={"operator_name": "spoofed"}).status_code == 200
        r_cust = client.post(f"/api/conversations/{cid}/customer-reply", json={"text": "I never ordered this"})
        assert r_cust.json()["messages"] == []

        r_op = client.post(
            f"/api/conversations/{cid}/operator-message",
            json={"operator_name": "spoofed", "text": "Hi Dev, Ops here. Shall I cancel?"},
        )
        assert r_op.status_code == 200
        assert client.post(f"/api/conversations/{cid}/resume", json={"operator_name": "spoofed"}).status_code == 200

        detail = client.get(f"/api/conversations/{cid}").json()
        assert detail["conversation"]["human_takeover"] is False
        assert detail["operator_actions"][0]["operator_name"] == "Demo Ops Reviewer (Shared Account)"
        assert len(detail["operator_actions"]) == 3
