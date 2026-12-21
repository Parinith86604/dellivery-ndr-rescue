# Dellivery NDR Rescue

AI-powered Non-Delivery Report (NDR) recovery platform for D2C e-commerce logistics. Built for the **India AI Open — Forward Deployed Engineer (Round 2)** challenge.

Dellivery NDR Rescue ingests failed COD delivery events from the Dellivery TMS API, automatically reaches out to customers in **English, Hindi (Devanagari), Hinglish, and Tamil (Tamil script)** on a WhatsApp-style chat interface, validates business rules (IST delivery dates, non-Sunday guardrails, pincode serviceability, customer confirmations), executes idempotent TMS write-backs with lost-response timeline reconciliation, and gives human operators a live Operations Console with human takeover.

---

## Key Features

- **Resilient TMS Integration (`backend/app/tms/`)**:
  - Full unbounded paginated `GET /v1/ndr` polling (`next_page` loop until `null`, accounting for all 2,000 events across 40 pages) + `POST /api/webhooks/tms` receiver deduplicated by `ndr_id`.
  - Global per-API-key rate limiter (`26 req/min` cap < 30 rpm TMS limit) + synchronized `Retry-After` cooldown on HTTP `429`.
  - Exponential backoff with jitter on HTTP `5xx` and transport timeouts.
  - Persistent `Idempotency-Key` records + DB `action_dedup_key` constraints preventing duplicate re-attempt bookings.
  - **Lost-response reconciliation:** On timeout/dropped response after a `POST`, inspects `GET /v1/shipments/{awb}` timeline (`REATTEMPT_SCHEDULED`, `ADDRESS_UPDATED`, `PAYMENT_LINK_SENT`, `RTO_CONFIRMED`, `CUSTOMER_OPTED_OUT`) before retrying.
- **Multilingual AI Conversation State Machine (`backend/app/agent/`)**:
  - Full support for **English (`en`)**, **Hindi Devanagari (`hi`)**, **Hinglish (`hinglish`)**, and **Tamil script (`ta`)** with dynamic per-turn language detection.
  - Handles `CUSTOMER_NOT_REACHABLE`, `FUTURE_DELIVERY_REQUESTED`, `ADDRESS_ISSUE`, `COD_NOT_READY`, and `CUSTOMER_REFUSED`.
  - Validates re-attempt window (`today` to `+3 days` IST, **never Sunday**), rejects incomplete/unserviceable pincodes via `GET /v1/pincodes/{pincode}`, confirms details back before every TMS write, sends **at most 1** no-reply reminder before ops escalation, escalates abuse politely without arguing, redirects off-topic queries, and enforces persistent `STOP` opt-out.
  - Works offline/zero-key via deterministic NLU + supports optional PII-redacted OpenAI/Gemini classification.
- **Privacy & Guardrails (`backend/app/safety/`)**:
  - Phone numbers stored only as SHA-256 hash + masked (`91******21`).
  - PII redaction filter applied across application logs and external LLM prompts.
  - Outbound policy guardrail prevents false promises of refunds, discounts, or fee waivers.
- **Ops Console Authentication (`backend/app/safety/auth.py`, `auth_routes.py`)**:
  - Server-side database sessions (`operator_sessions` table storing SHA-256 token hashes) issued via `HttpOnly`, `SameSite=Lax`, `Secure` (on HTTPS/production) cookies (`ndr_session`).
  - Sliding-window **login rate limiting** (`5` failed attempts per IP per `60s` returns HTTP `429` with `Retry-After`) protects against brute-force attempts on the shared judge demo account.
  - All operations routes (`/api/metrics`, `/api/ndrs`, `/api/conversations/*`, `/api/brands*`, `/api/pincodes/*`, `/api/tms/*`, `/api/audit/*`, `/api/evaluation/summary`, `/api/scheduler/status`) require authenticated sessions (`HTTP 401` when unauthenticated).
  - TMS webhooks (`POST /api/webhooks/tms`) enforce constant-time **header-only** shared-secret verification (`X-Webhook-Secret` or `Authorization: Bearer`); query-string secrets are explicitly rejected so secrets cannot leak into proxy/access logs.
  - Public endpoints are strictly `GET /health` (zero PII) and `POST /api/eval/conversations*` (when `ENABLE_EVAL_ENDPOINTS=true`). No credentials or passwords are embedded in frontend source code.
- **Operations Console & WhatsApp Simulator (`frontend/`)**:
  - Protected behind an operator login screen with zero embedded passwords in client bundles.
  - Honest sandbox metrics distinguishing `external_whatsapp_delivered` (`0` without external BSP) from `simulated_outreach_sessions`, `customer_replied_conversations`, and `rescued_shipments` strictly verified against confirmed TMS writes (`succeeded` or `reconciled`).
  - Live filterable NDR queue, authentic WhatsApp chat simulator, human takeover / operator messaging / AI resume with authenticated audit trail, TMS write & idempotency inspector, shipment timeline, per-brand configuration (`G2`), live TMS pincode check, and outbound voice script fallback (Bonus).
- **300-Case Evaluation Harness (`evaluation/`)**:
  - Offline benchmark across all 300 `sample_conversations.jsonl` cases (accuracy by language, action, and INR cost).

---

## Documentation

- **Discovery Note (M1):** [`docs/discovery.md`](docs/discovery.md)
- **System Architecture & Trade-offs:** [`ARCHITECTURE.md`](ARCHITECTURE.md)
- **300-Conversation Evaluation Report (G1):** [`evaluation/report.md`](evaluation/report.md)

---

## Project Structure

```text
backend/
  app/
    agent/          # Language detector, NLU, multilingual templates, state machine, optional redacted LLM
    api/            # Mandatory /api/eval/* hooks, ops console routes, auth routes
    safety/         # PII redaction, logging filter, outbound promise guardrails
    services/       # APScheduler background TMS poller & single no-reply reminder job
    tms/            # Rate-limited resilient TmsClient, idempotency, timeline reconciler, ingestion
    models.py       # 13 SQLAlchemy models with dedup constraints
    main.py         # FastAPI entry point & static SPA server
  tests/            # Automated pytest suite
frontend/           # React + TypeScript + Vite + Tailwind CSS Operations Console
evaluation/         # 300-conversation evaluation harness, results.json, report.md
docs/discovery.md   # 2-page discovery brief
ARCHITECTURE.md     # Diagrams, data model, flows, trade-offs
Dockerfile          # Multi-stage production container (Node + Python)
```

---

## Local Installation & Setup

### Prerequisites
- Python 3.11+
- Node.js 20+ and npm

### 1. Backend Setup
```powershell
python -m venv .venv
.\.venv\Scripts\pip install -r requirements.txt
Copy-Item .env.example .env
```

### 2. Frontend Build
```powershell
cd frontend
npm install
npm run build
cd ..
```

### 3. Run Locally
```powershell
.\.venv\Scripts\uvicorn backend.app.main:app --host 0.0.0.0 --port 8000
```
Open `http://localhost:8000` in your browser.

> If `TMS_API_KEY` is blank in `.env`, the app seeds 50 sample pilot events on first startup and lets you click **"Connect Live TMS Sandbox"** in the top navbar to provision a live tenant key (`POST /v1/sandbox/tenants`) and sync live TMS shipments at any time.

---

## Environment Variables (`.env.example`)

| Variable | Default | Description |
| --- | --- | --- |
| `APP_ENV` | `development` | `development`, `production`, or `test` |
| `ENABLE_EVAL_ENDPOINTS` | `true` | Enables `/api/eval/conversations*` grading hooks |
| `DATABASE_URL` | `sqlite:///./data/ndr_rescue.db` | PostgreSQL (`postgresql+psycopg://...`) or SQLite URL |
| `TMS_BASE_URL` | `https://d2fx6o52qv8n2b.cloudfront.net` | Dellivery TMS base URL |
| `TMS_API_KEY` | *(empty)* | Bearer token from `POST /v1/sandbox/tenants` |
| `TMS_WEBHOOK_SECRET` | *(derived from `SECRET_KEY` if unset)* | Shared secret required on `POST /api/webhooks/tms` |
| `TMS_RATE_LIMIT_PER_MIN` | `26` | Global per-key cap below TMS 30 rpm limit |
| `TMS_POLL_INTERVAL_SECONDS` | `120` | Background polling interval |
| `REMINDER_DELAY_SECONDS` | `900` | Delay before sending the single no-reply reminder |
| `NO_REPLY_ESCALATION_SECONDS` | `1800` | Delay after reminder before handing to human ops |
| `LLM_PROVIDER` | `none` | `none` (deterministic fallback), `openai`, or `gemini` |
| `LLM_API_KEY` | *(empty)* | Optional API key (PII is always redacted before prompts) |
| `DEMO_OPS_EMAIL` | `ops@dellivery.in` | Demo login email |
| `DEMO_OPS_PASSWORD` | `dellivery-ops-2026` | Demo login password |

---

## Demo Login

The Operations Console enforces session-cookie authentication (`POST /api/auth/login`) with sliding-window login rate limiting (`429 Retry-After` after 5 failed attempts in 60s) and starts on a dedicated sign-in screen. Reviewers and judges can sign in using the **shared sandbox demo credentials** below (configured via `DEMO_OPS_EMAIL` / `DEMO_OPS_PASSWORD`, never embedded in frontend code):
- **Email:** `ops@dellivery.in`
- **Password:** `dellivery-ops-2026`

> **Security Note:** These are **shared demonstration credentials** intended strictly for competition evaluation of the sandbox console — not individual production operator identities. For any production rollout, rotate or disable `DEMO_OPS_*` and connect individual operator SSO/OIDC accounts.

---

## Mandatory Evaluation & Core API Endpoints

- `POST /api/eval/conversations` — Body: `{"awb": "...", "tms_api_key": "..."}` → Returns `{"conversation_id": "...", "messages": [{"text": "..."}]}`
- `POST /api/eval/conversations/{id}/messages` — Body: `{"text": "..."}` → Returns `{"messages": [{"text": "..."}]}` after completing any TMS write-backs
- `GET /health` — Health & active mode indicator (`llm_mode`, `eval_endpoints_enabled`)
- `GET /api/metrics` — Live DB KPIs & brand/reason/language breakdowns
- `GET /api/ndrs` — Paginated, searchable, filterable NDR list
- `GET /api/conversations/{id}` — Chat history, extracted outcome, TMS idempotency writes & full timeline
- `POST /api/conversations/{id}/takeover` | `/operator-message` | `/resume` — Human takeover controls
- `POST /api/webhooks/tms` — Webhook ingestion receiver (`ndr.created`)
- `GET /api/brands` | `PUT /api/brands/{brand}` — Brand configuration management
- `GET /api/pincodes/{pincode}` — Live TMS pincode serviceability check

---

## Test & Evaluation Results

### Automated Pytest Suite
```powershell
.\.venv\Scripts\pytest -v backend\tests
```
**32 / 32 tests passing** (expanded from the prior 26/26 and 24/24 baselines), covering authentication & unauthenticated `401` enforcement, `HttpOnly`/`Secure`/`SameSite=lax` cookie flags, login brute-force rate limiting (`429 Retry-After`), server-side logout revocation, header-only webhook shared-secret verification (rejecting query-string secrets), hardened PII log redaction (`PiiRedactingFilter` with `redact_addresses=True`, customer names, pincodes, AWBs, phone numbers, API tokens, structured payload/message scrubbing, and `uvicorn.access` formatter safety), AES-256-GCM authenticated encryption at rest for `eval_tms_api_key` (HKDF-SHA256 derived from `SECRET_KEY`, decrypted only when constructing `TmsClient`, plus safe legacy DB migration), deterministic 2,009-record NDR pagination (`offset=1950&limit=100` returning `total=2009` and `59` items), TMS full pagination (>10 pages across 40 pages / all 2,000 source dataset events until `next_page=null`), per-key rate limiting, `Retry-After` `429` handling, `5xx` backoff, lost-write response timeline reconciliation, persistent `Idempotency-Key` reuse, duplicate NDR dedup, duplicate reschedule prevention, IST Sunday & out-of-range rejection, pincode validation, customer confirmations, STOP persistence & eval-mode AWB isolation, single no-reply reminder, abuse/off-topic handling, Tamil/Hindi/unseen multilingual phrasing, PII-redacted optional LLM fallback, background scheduler execution, restart persistence, human takeover, honest metrics, and public `/api/eval/*` contracts.

### 300-Conversation Evaluation Harness
```powershell
.\.venv\Scripts\python evaluation\run_eval.py
```
- **Score:** **300 / 300 passed (100.0%)**, 0 partial, 0 failed (against mocked TMS with IST anchor `2026-12-21`).
- **Languages:** `en` 94/94, `hi` 69/69, `hinglish` 88/88, `ta` 49/49.
- **Cost per Rescued Shipment:** **₹0.00** in deterministic NLU mode (`~₹0.08` projected if GPT-4o-mini/Gemini Flash enabled; well under ₹10.00 budget).
- Full breakdown in [`evaluation/report.md`](evaluation/report.md).

---

## Deployment & Availability Notes

- **Live Application URL:** https://dellivery-ndr-rescue-mf6u.onrender.com
- **GitHub Repository:** https://github.com/Parinith86604/dellivery-ndr-rescue
- **Hosting Architecture:** Docker Web Service on Render (Free tier `$0/mo`, Singapore) + Persistent Neon PostgreSQL (`$0/mo`, `ap-southeast-1`, no 30-day expiry).
- **Always-On Note:** Render's Free tier spins down after 15 minutes of inactivity (~30–50s cold start, during which background polling/reminders pause). Upgrading the web service instance to Render **Starter (`$7/month`, 512 MB RAM / 0.5 CPU)** keeps the container and APScheduler running 24/7 with zero cold starts.

---

## Feature Status

- [x] M1 Discovery Note (`docs/discovery.md`)
- [x] M2 Resilient TMS Integration (pagination, <30 rpm rate limit, 429 `Retry-After`, 5xx backoff+jitter, idempotency, lost-write reconciliation, polling + webhooks)
- [x] M3 Multilingual Conversation Agent (EN, HI Devanagari, Hinglish, TA Tamil script) across all 5 NDR reason codes
- [x] M4 Idempotent TMS Write-Back & Per-Shipment Timeline
- [x] M5 Operations Console (metrics, filters, chat simulator, human takeover, audit trail)
- [x] M6 Safety (SHA-256 phone hashing, log & prompt PII masking, no-promise guardrail, persisted STOP)
- [x] G1 300-Case Evaluation Harness + INR Cost Calculation
- [x] G2 Brand Configuration System
- [x] Bonus: Live Pincode Serviceability Lookup, Native Hindi/Tamil Script Replies, Outbound Multilingual Voice Fallback Script

---

## AI Usage Log

- Used **Antigravity** as the AI engineering assistant to design the system architecture, scaffold FastAPI/SQLAlchemy models, build the multilingual NLU/state machine, author the React TypeScript Ops Console, write the 300-case evaluation harness, and draft documentation.
- Every module was verified by executing `pytest`, running the full 300-conversation evaluation harness, building the production Vite bundle, and running live end-to-end tests against the Dellivery TMS CloudFront sandbox (`https://d2fx6o52qv8n2b.cloudfront.net`).

---

## Known Limitations

- **Voice Call Bonus:** Generates localized IVR voice scripts and records `OUTBOUND_VOICE_FALLBACK` in the shipment timeline rather than dialing live PSTN numbers (no carrier SIP trunk provisioned in the sandbox).
- **Relative Date Anchor in Offline Eval:** The offline 300-case evaluation pins the IST reference date to Monday `2026-12-21` so `day_offset` 1–2 gold cases don't fall on Sunday; live runtime always evaluates against current IST time (`Asia/Kolkata`).
- **Prepaid Link Generation:** Uses the TMS sandbox's simulated payment link (`https://pay.dellivery.example/...`) without live UPI gateway webhook settlement callbacks.
