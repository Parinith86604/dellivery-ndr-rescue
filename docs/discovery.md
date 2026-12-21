# Discovery Note — Dellivery NDR Rescue Pilot

**Prepared by:** Forward Deployed Engineer (5-Day Placement)  
**Sponsor:** Ritu Malhotra (Head of Last-Mile Operations, Dellivery)  
**Operational Lead:** Fatima (NDR Desk Lead, Gurugram)  
**Systems Lead:** Karan (Transport Management System Engineering)

---

## 1. Business Problem & Today's Process

Dellivery fulfills last-mile shipping for ~2,000 D2C brands across India. Roughly **18% of Cash-on-Delivery (COD) shipments fail on the first delivery attempt**, triggering a Non-Delivery Report (NDR).

Today, a **40-person NDR desk in Gurugram** exports daily NDR spreadsheets and manually dials customers:
- Manual calling reaches only **~35% of NDR customers**, frequently after the courier has already initiated Return-to-Origin (RTO).
- Each failed delivery turning into RTO costs the brand **₹150–₹200** in two-way freight.
- Baseline RTO on pilot brands sits at **~31%**, causing brand churn.

### Stakeholders & Users
- **D2C Customers (EN, Hindi Devanagari, Hinglish, Tamil):** Receive outreach and resolve issues via familiar WhatsApp-style chat in their preferred language/script.
- **NDR Desk Ops Agents (Gurugram, led by Fatima):** Monitor live conversations, handle escalated abuse/no-reply cases, and take over any thread seamlessly.
- **Last-Mile Ops Leadership (Ritu Malhotra):** Tracks rescue %, median time-to-resolve, RTO reduction, and AI cost per rescued shipment.
- **TMS Engineering (Karan):** Owns upstream NDR feeds and write-back integrity (re-attempt runs, address edits, COD-to-prepaid, RTO, opt-out).
- **Brand Partners (e.g., Wakefit, Plum, boAt, Bewakoof, Snitch, Sugar Cosmetics, Mamaearth):** Enforce strict brand tone and zero unauthorized discount/refund promises.

---

## 2. Success Metrics (4-Week Pilot Targets)

| Metric | Baseline (Manual) | 4-Week Pilot Target | How Measured |
| --- | --- | --- | --- |
| Customer Outreach Latency | Hours / missed | **< 30 minutes** from NDR | `conversation.started_at - ndr.attempted_at` |
| Pilot Brand RTO Rate | 31% | **< 24%** | `RTO_CONFIRMED / total NDRs` |
| Re-attempt Delivery Success | Manual ~35% reach | **> 70%** | Confirmed slot/address/prepaid outcomes delivered |
| Median Time to Resolve | > 4 hours | **< 2 hours** | `median(resolved_at - started_at)` |
| AI Cost per Rescued Shipment | N/A | **< ₹10.00 / shipment** | Tracked per token (`₹0.00` deterministic fallback, `~₹0.08` LLM hybrid) |

---

## 3. Scope & Non-Scope

### In Scope (5-Day FDE Build)
1. **Resilient TMS Integration:** Paginated NDR polling + webhook ingestion (`ndr_id` deduplicated), global per-key rate limiting (<30 req/min), exponential backoff + `Retry-After`, persistent `Idempotency-Key`, and **lost-response reconciliation** via `GET /v1/shipments/{awb}` timeline.
2. **Multilingual Conversation Agent:** Handles `CUSTOMER_NOT_REACHABLE`, `FUTURE_DELIVERY_REQUESTED`, `ADDRESS_ISSUE`, `COD_NOT_READY`, and `CUSTOMER_REFUSED` in English, Hindi (Devanagari), Hinglish, and Tamil (Tamil script).
3. **Strict Domain Guardrails:** Valid re-attempt dates (today to +3 days IST, **no Sundays**), TMS pincode serviceability validation before address updates, explicit customer confirmation before every write-back, single no-reply reminder before ops handoff, polite escalation on abuse, and immediate persisted `STOP` opt-out.
4. **Ops Console & Brand Config:** Live filtered queue, WhatsApp-style simulator, human takeover/resume with audit trail, live metrics, and per-brand tone/action/language settings.
5. **Offline 300-Case Evaluation Harness & Required Eval APIs.**

### Explicitly Out of Scope
- Meta WhatsApp Business API BSP billing/template approval (simulated cleanly via web WhatsApp-style chat + evaluation APIs).
- Payment gateway checkout processing (TMS `POST /payment-mode` generates the official `payment_link`).
- Issuing promotional discounts, fee waivers, or instant refunds.
- Live carrier PSTN/SIP telephony trunking (voice fallback generates multilingual IVR scripts & logs outreach audit events).

---

## 4. Risks & Mitigations

| Risk | Category | Mitigation |
| --- | --- | --- |
| **Double-booked courier re-attempts** (penalises couriers) | Operational | Persistent `Idempotency-Key` + unique DB `action_dedup_key` + shipment `REATTEMPT_SCHEDULED` guard + timeline reconciliation on timeouts. |
| **TMS 500s, 30 rpm cap, dropped webhooks** | Operational | Hybrid polling + webhook ingestion; per-API-key sliding-window limiter (26 rpm) + `Retry-After` global cooldown; exponential backoff with jitter. |
| **PII leakage to third-party AI logs** | Privacy / Legal | Phone numbers stored only as SHA-256 hash + masked (`91******21`); regex/NER PII redactor strips names, phones, AWBs, addresses, pincodes from logs and LLM prompts; deterministic local parsing works with zero external LLM calls. |
| **Messaging after `STOP` / spam reminders** | Privacy / Legal | `opt_out_records` persisted across restarts, synced to TMS `/opt-out`, checked before every outbound message; `reminder_jobs` DB unique constraint limits reminders to exactly one. |
| **Unauthorized discount/refund promises** | Brand / Financial | Deterministic intent handler + outbound policy filter blocks all discount/refund/cashback promises across all 4 languages. |

---

## 5. Phased Rollout Plan

1. **Week 1 (Shadow + Controlled Pilot):** Enable on 2 brands (e.g., Wakefit, Bewakoof); verify zero duplicate re-attempts against TMS logs and review every `handed_to_ops` escalation with Fatima's desk.
2. **Week 2–3 (Expand to 10 Brands):** Enable automated single-reminder + human takeover SLA (<15 min for escalations); tune per-brand tone and allowed actions.
3. **Week 4 (Full Measurement):** Compare pilot vs control cohorts on RTO rate (<24%), re-attempt success (>70%), median resolve time (<2h), and finance unit cost (<₹10/rescued shipment).
