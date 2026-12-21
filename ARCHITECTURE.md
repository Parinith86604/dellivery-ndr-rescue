# Architecture — Dellivery NDR Rescue

## 1. System Architecture

```mermaid
flowchart LR
    TMS["Dellivery TMS API (30 rpm, flaky 5xx)"]
    Poll["APScheduler Poller & Webhook Receiver"]
    Client["Resilient TmsClient (Rate Limiter, Backoff, Idempotency, Reconciler)"]
    DB["PostgreSQL / SQLite (13 Tables + Constraints)"]
    Orch["Conversation Orchestrator & State Machine"]
    NLU["Multilingual NLU (EN/HI/Hinglish/TA) + Optional Redacted LLM"]
    Safety["PII Redactor, STOP Store & No-Promise Guardrail"]
    API["FastAPI Backend + /api/eval/* + Ops REST API"]
    UI["React + TypeScript + Tailwind Ops Console & WhatsApp Simulator"]

    TMS <-->|"GET /v1/ndr, /shipments, /pincodes"| Client
    TMS -->|"POST /api/webhooks/tms"| Poll
    Poll --> Client
    Client <--> DB
    API --> Orch
    Orch <--> NLU
    Orch <--> Safety
    Orch <--> Client
    Orch <--> DB
    UI <-->|"REST JSON"| API
```

---

## 2. Data Model (13 Tables & Integrity Constraints)

Implemented in [`backend/app/models.py`](file:///D:/Dellivery-NDR-Rescue/backend/app/models.py):

1. **`customers`**: `id`, `name`, `phone_hash` (`UNIQUE` SHA-256), `phone_masked` (`91******21`), `preferred_language`, `opted_out`, `opted_out_at`. Raw phone numbers are never persisted in plaintext.
2. **`brand_configs`**: `brand` (PK), `tone` (`warm|concise|professional`), `supported_languages`, `allowed_actions`, `custom_greeting`, `escalation_contact`.
3. **`shipments`**: `awb` (PK), `brand`, `customer_id`, `status`, `payment_mode`, `cod_amount`, `payment_link`, address fields, `next_attempt_date`, `next_attempt_slot`, `opted_out`.
4. **`ndr_events`**: `ndr_id` (`UNIQUE` constraint deduplicates poll/webhook duplicates), `awb`, `reason_code`, `courier_remark`, `attempt_no`, `attempted_at`, `source`.
5. **`conversations`**: `id`, `awb`, `ndr_id`, `reason_code`, `language`, `status`, `state`, `collected_data` (JSON), `outcome_action`, `human_takeover`, `needs_human`, `reminder_sent`, `opted_out`, `llm_mode`, `estimated_cost_inr`.
6. **`messages`**: Full message history (`agent`, `customer`, `operator`, `system`), `intent`, `is_reminder`.
7. **`extracted_outcomes`**: `conversation_id` (`UNIQUE`), structured `action` and validated `payload`, `confirmed_by_customer`.
8. **`idempotency_records`**: `idempotency_key` (PK), `awb`, `action_type`, `request_hash`, `status`, `response_status`, `response_body`.
9. **`tms_write_operations`**: `action_dedup_key` (`UNIQUE` prevents duplicate reschedules/writes), `idempotency_key` (`UNIQUE` FK), `attempts`, `status` (`pending|uncertain|succeeded|reconciled|failed`), `reconciled_from_timeline`.
10. **`shipment_timelines`**: `external_key` (`UNIQUE` prevents duplicate timeline entries on repeated TMS syncs), `source` (`tms|agent|ops`), `event_type`, `detail`, `event_at`.
11. **`reminder_jobs`**: `conversation_id` (`UNIQUE` enforces at most 1 reminder per conversation at DB level), `status`, `sent_at`.
12. **`opt_out_records`**: `awb` (`UNIQUE`), `phone_hash` (indexed), `tms_synced`, persists `STOP` across server restarts.
13. **`human_operator_actions`**: Audit trail for `takeover`, `operator_message`, `resume_agent`.
14. **`operator_sessions`**: `session_token_hash` (PK SHA-256 HMAC), `operator_name`, `email`, `role`, `expires_at` — durable server-side sessions backed by `HttpOnly; SameSite=Lax; Secure` cookies (`ndr_session`).

---

## 3. Event Ingestion & Deduplication Flow

1. **Dual Ingestion:** APScheduler polls `GET /v1/ndr?status=open&page=1&per_page=50` looping unconditionally until `next_page is null` (e.g., 40 pages for all 2,000 sandbox NDRs), while `POST /api/webhooks/tms` (authenticated via header-only `X-Webhook-Secret` / `Authorization: Bearer`) receives push `ndr.created` events immediately.
2. **Deduplication:** `ingest_ndr_payload()` checks `ndr_events.ndr_id` (`UNIQUE`) and normalizes `Customer` by `phone_hash`, preventing duplicate NDRs or duplicate outreach conversations.
3. **Evaluation Hook:** `POST /api/eval/conversations` looks up the shipment's NDR via `GET /v1/ndr?awb={awb}` and `GET /v1/shipments/{awb}` using the supplied `tms_api_key`, ingests idempotently, and returns the opening greeting.

---

## 4. Conversation Flow & State Machine

Implemented in [`backend/app/agent/orchestrator.py`](file:///D:/Dellivery-NDR-Rescue/backend/app/agent/orchestrator.py):

- **Dynamic Language Detection:** Detects Tamil (`\u0B80-\u0BFF`), Hindi (`\u0900-\u097F`), Hinglish (Roman Hindi lexicon), and English on every customer turn while defaulting initial outreach to `preferred_language` (`en` if unset).
- **Strict Priority Chain:**
  1. `STOP / opt_out` (overrides any state, immediately calls `/opt-out`, sends 1 confirmation, blocks all future outbound messages/reminders).
  2. `abuse` (calm polite apology + escalation contact, sets `handed_to_ops`, zero TMS writes).
  3. `discount_refund` (firm policy refusal + valid alternatives, zero false promises).
  4. `off_topic` (politely redirects to delivery without answering unrelated queries).
  5. `awaiting_confirmation` (`confirm` executes TMS write; `reject` resets without writing).
  6. Reason/intent flows:
     - **Re-attempt (`CUSTOMER_NOT_REACHABLE`, `FUTURE_DELIVERY_REQUESTED`)**: Resolves relative terms (`today`/`aaj`/`आज`/`இன்று`, `tomorrow`/`kal`/`कल`/`நாளை`, `day after tomorrow`/`parso`/`परसों`/`நாளை மறுநாள்`, `+3 days`, explicit dates/weekdays) in IST, validates `[today, today+3]` and rejects **Sundays**, collects `morning|afternoon|evening`, confirms back before calling `POST /reattempt`.
     - **Address (`ADDRESS_ISSUE`)**: Extracts house/flat number, `line1`, `landmark`, and pincode; rejects malformed pincodes locally; validates 6-digit pincodes against `GET /v1/pincodes/{pincode}`; retains partial fields across correction turns; confirms full formatted address before calling `POST /address`.
     - **Prepaid (`COD_NOT_READY`)**: Offers online payment, requires explicit confirmation before calling `POST /payment-mode`, returns `payment_link`.
     - **RTO (`CUSTOMER_REFUSED`)**: Non-argumentative confirmation before calling `POST /rto`.
- **No-Reply Scheduler:** Background job sends **exactly 1 reminder** after `REMINDER_DELAY_SECONDS`, then hands to ops (`handed_to_ops`) after `NO_REPLY_ESCALATION_SECONDS`.

---

## 5. TMS Integration, Retry & Idempotency Design

Implemented in [`backend/app/tms/client.py`](file:///D:/Dellivery-NDR-Rescue/backend/app/tms/client.py) & [`rate_limiter.py`](file:///D:/Dellivery-NDR-Rescue/backend/app/tms/rate_limiter.py):

- **Per-Key Rate Limiter:** Sliding window capped at `26 req/min` (safely under TMS's `30 rpm` limit) + shared `Retry-After` cooldown barrier when HTTP `429` occurs.
- **Retries:** Exponential backoff with random jitter on HTTP `5xx` and transport/timeout failures.
- **Durable Idempotency & Lost-Response Reconciliation:**
  1. Before calling TMS, persist `IdempotencyRecord` (with generated `idempotency_key`) and `TmsWriteOperation` (with unique `action_dedup_key`).
  2. Never regenerate `idempotency_key` on retry.
  3. If a `POST` times out, drops the connection, or returns `5xx`, mark the op `uncertain` and immediately call `GET /v1/shipments/{awb}`. Inspect `status`, `next_attempt`, `address`, `payment_mode`, `opted_out`, and `timeline` events (`REATTEMPT_SCHEDULED`, `ADDRESS_UPDATED`, `PAYMENT_LINK_SENT`, `RTO_CONFIRMED`, `CUSTOMER_OPTED_OUT`).
  4. If the mutation already landed in TMS, reconcile the operation as `reconciled` without firing another `POST`. Only retry if unconfirmed.

---

## 6. Privacy & Safety Design

- **PII Redaction:** `redact_pii()` and `PiiRedactingFilter` mask Indian mobile numbers, customer names, full street/landmark addresses (`redact_addresses=True`), AWBs, 6-digit pincodes, raw customer messages/payload dicts, and Bearer/API tokens before any LLM prompt (`LlmClassifier`) and in application logs.
- **Credential Encryption at Rest:** `Conversation.eval_tms_api_key` is encrypted at rest using AES-256-GCM (`enc:v1:` AEAD ciphertext) with a key derived via HKDF-SHA256 from persistent `SECRET_KEY`, decrypted only at TMS client instantiation time, and migrated idempotently on startup (`ensure_schema_migrations()`).
- **Zero-Key Operation:** Local deterministic NLU + template engine handles all 4 languages without sending customer PII off-box, operating at ₹0.00/shipment in fallback mode while supporting optional PII-redacted OpenAI/Gemini enhancement.
- **Outbound Guardrail:** `enforce_outbound_guardrails()` scans every outgoing agent message against forbidden discount/refund/cashback promise patterns prior to persistence and delivery.

---

## 7. Deployment Architecture & Trade-offs

- **Deployment Topology:** Single Docker container running FastAPI + Uvicorn + APScheduler serving the pre-built Vite React SPA at `/` and API routes under `/api/*`, backed by managed PostgreSQL (`DATABASE_URL`) for persistence across restarts (with SQLite for local dev/tests).
- **Key Trade-offs:**
  - *Deterministic NLU + Optional Redacted LLM vs LLM-only:* Deterministic extraction for Indian addresses, pincodes, relative IST dates, and `STOP`/abuse guarantees sub-10ms latency, zero PII exposure, 100% predictability on business constraints (Sundays, pincodes), and <₹0.10 cost, whereas an optional LLM fallback handles ambiguous phrasing.
  - *Polling + Webhooks vs Webhook-only:* TMS webhooks drop events occasionally, so periodic paginated polling guarantees eventual completeness while `ndr_events.ndr_id` deduplicates overlaps.
  - *Single Container SPA+API vs Separate Vercel + Render:* Eliminates CORS drift and split-origin latency while remaining trivially deployable on any container host (Render, Koyeb, Railway, Fly, Hugging Face Spaces) or splittable via `VITE_API_BASE_URL`.
