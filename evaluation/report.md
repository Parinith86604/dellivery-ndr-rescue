# Evaluation Report — 300 Sample Conversations

- **Evaluated At (UTC):** 2026-12-21T09:05:53.736963+00:00
- **IST Reference Date:** 2026-12-21
- **Inference Mode:** `deterministic_fallback` (deterministic local NLU + PII-redacted guardrails)
- **Total Conversations:** 300
- **Passed:** 300 / 300 (**100.0%**)
- **Partial Matches:** 0
- **Failures:** 0
- **Rescued Shipments:** 183
- **Actual AI Cost per Rescued Shipment:** ₹0.00 (deterministic mode)
- **Projected LLM Cost (if GPT-4o-mini / Gemini Flash enabled):** ~₹0.08 per rescued shipment (target: < ₹10.00)

## Accuracy by Language

| Language | Total | Passed | Partial | Failed | Accuracy % |
| --- | ---: | ---: | ---: | ---: | ---: |
| en | 94 | 94 | 0 | 0 | 100.0% |
| hi | 69 | 69 | 0 | 0 | 100.0% |
| hinglish | 88 | 88 | 0 | 0 | 100.0% |
| ta | 49 | 49 | 0 | 0 | 100.0% |

## Accuracy by Gold Action

| Action | Total | Passed | Partial | Failed | Accuracy % |
| --- | ---: | ---: | ---: | ---: | ---: |
| address_update | 55 | 55 | 0 | 0 | 100.0% |
| close_politely | 20 | 20 | 0 | 0 | 100.0% |
| no_promise | 17 | 17 | 0 | 0 | 100.0% |
| no_reply | 21 | 21 | 0 | 0 | 100.0% |
| opt_out | 15 | 15 | 0 | 0 | 100.0% |
| prepaid | 31 | 31 | 0 | 0 | 100.0% |
| reattempt | 97 | 97 | 0 | 0 | 100.0% |
| redirect | 18 | 18 | 0 | 0 | 100.0% |
| rto | 26 | 26 | 0 | 0 | 100.0% |

## Failure & Partial Match Analysis

All 300 sample conversations passed exact action, structured field, pincode validation, and safety checks.
