# EVIDENCE

One proof per requirement checkbox. The transcripts are real output from `docker compose up` + `scripts.seed` on 2026-12-10. Reproduce them with the commands in the README.

Full test run (`docker compose exec api pytest -v`): **46 passed**.

---

## Metering

### ☑ A billable action creates exactly one usage event, even under retries, de-duplicated by idempotency key

Tests:
```
tests/test_metering_api.py::test_same_request_twice_records_one_event_and_mirrors_response PASSED
tests/test_metering_api.py::test_same_key_with_different_body_is_rejected PASSED
tests/test_concurrency.py::test_20_parallel_retries_with_one_key_record_one_event PASSED
tests/test_isolation.py::test_same_idempotency_key_in_two_tenants_is_two_requests PASSED
```
`test_20_parallel_retries…` fires the same key from 20 threads at once. Exactly one call is the original, 19 are replays, and the database holds one event pair.

### ☑ Proof that double-counting cannot happen: the same request sent twice

```
$ curl -i -X POST localhost:8000/v1/generate -H "X-API-Key: mk_demo_acme" -H "Idempotency-Key: demo-req-1" \
    -d '{"input_tokens":10000,"cached_input_tokens":4000,"output_tokens":2000,"reasoning_tokens":3000}'
HTTP/1.1 200 OK
idempotent-replayed: false
{"cost":{"ai_tokens_micros":58000,"api_call_micros":100,"total_micros":58100,"total_usd":"$0.058100"},"event_ids":{"ai_tokens":4,"api_call":3},"idempotency_key":"demo-req-1",…,"usage_after":{"ai_tokens":{"limit":100000,"used":15000},"api_calls":{"limit":1000,"used":1},"plan":"free"}}

$ (same command again)
HTTP/1.1 200 OK
idempotent-replayed: true
{"cost":{"ai_tokens_micros":58000,"api_call_micros":100,"total_micros":58100,"total_usd":"$0.058100"},"event_ids":{"ai_tokens":4,"api_call":3},"idempotency_key":"demo-req-1",…,"usage_after":{"ai_tokens":{"limit":100000,"used":15000},"api_calls":{"limit":1000,"used":1},"plan":"free"}}

$ psql -c "SELECT usage_type, quantity, idempotency_key FROM usage_events WHERE idempotency_key='demo-req-1';"
 usage_type | quantity | idempotency_key
------------+----------+-----------------
 api_call   |        1 | demo-req-1
 ai_tokens  |    15000 | demo-req-1
(2 rows)
```
Both bodies are byte-identical (same event ids, same `recorded_at`). The database holds one `api_call` row and one `ai_tokens` row, not two of each. As a last line of defence, the unique constraint `uq_usage_events_tenant_key_type (tenant_id, idempotency_key, usage_type)` makes a second insert impossible even if the code were wrong.

---

## Quotas

### ☑ Usage is checked against the tenant's plan; requests over the limit are rejected

Tenant `initech` is seeded at 999 / 1,000 API calls:
```
$ curl -i -X POST localhost:8000/v1/generate -H "X-API-Key: mk_demo_initech" -H "Idempotency-Key: call-1000" -d '{"input_tokens":100,"output_tokens":50}'
HTTP/1.1 200 OK
… "usage_after":{"ai_tokens":{"limit":100000,"used":99150},"api_calls":{"limit":1000,"used":1000},"plan":"free"}}

$ curl -i … -H "Idempotency-Key: call-1001" …
HTTP/1.1 429 Too Many Requests
retry-after: 1831388
{"error":{"code":"quota_exceeded","details":{"limit":1000,"plan":"free","remaining":0,"requested":1,"resets_at":"2027-01-01T00:00:00+00:00","upgrade":"POST /v1/billing/checkout","usage_type":"api_call","used":1000},"message":"Monthly API call quota exceeded on the 'free' plan: 1,000 used + 1 requested would exceed the limit of 1,000. Nothing was recorded. The quota resets at 2027-01-01T00:00:00+00:00. Need more? Upgrade to Pro: POST /v1/billing/checkout."}}
```
Documented rule: allowed iff `used + requested ≤ limit`. So request #1000 succeeds and #1001 is rejected.

Tests:
```
tests/test_quota.py::test_boundary_rule PASSED
tests/test_metering_api.py::test_request_at_boundary_allowed_then_429 PASSED
tests/test_metering_api.py::test_token_quota_boundary PASSED
tests/test_concurrency.py::test_parallel_requests_at_the_boundary_never_overshoot PASSED
```
`…never_overshoot` sends 30 parallel requests to a tenant at 990/1000. Exactly 10 succeed, 20 get 429, and the final total is exactly 1,000.

### ☑ Responses carry the correct status codes (429 / 402) and a message explaining why

429: see the transcript above (code, message, details, `Retry-After`).

402: a tenant whose Pro subscription is `past_due`:
```
tests/test_metering_api.py::test_past_due_tenant_gets_402 PASSED
tests/test_quota.py::test_past_due_gets_402_even_with_quota_left PASSED
tests/test_webhooks.py::test_past_due_then_402_then_recovered PASSED
```
The 402 body is `{"error":{"code":"payment_required","message":"Your 'pro' subscription payment is past_due. Billable requests are paused until the payment succeeds — update your payment method in Stripe, then retry.", …}}`.

---

## Cost calculation

### ☑ Monthly usage rolls up into a cost figure per tenant

```
$ curl localhost:8000/v1/usage -H "X-API-Key: mk_demo_acme"
{"ai_tokens":{"breakdown":{"billable_output":5000,"cached_input":4000,"fresh_input":6000,"input":10000,"output":2000,"reasoning":3000},"limit":100000,"percent_used":15,"remaining":85000,"used":15000},
 "api_calls":{"limit":1000,"percent_used":0,"remaining":999,"used":1},
 "cost":{"ai_tokens_micros":58000,"api_calls_micros":100,"plan_fee_micros":0,"total_micros":58100,"total_usd":"$0.058100"},
 "period":{"end":"2027-01-01T00:00:00+00:00","start":"2026-12-01T00:00:00+00:00"},"plan":"free",
 "pricing":{"api_call_micros":100,"tokens_per_million":{"cached_input_micros_per_mtok":125000,"input_micros_per_mtok":1250000,"output_micros_per_mtok":10000000}, …},
 "status":"active","tenant":"acme", …}
```
Tests: `tests/test_usage_rollup.py::test_worked_example_through_the_api`, `test_pro_plan_fee_included` PASSED.

### ☑ AI token pricing handles cached input tokens, reasoning tokens, and output pricing correctly

Worked example: 10,000 input (4,000 of them cached), 2,000 output, 3,000 reasoning.

| Category | Tokens | Rate (µ$ / 1M) | Exact µ$ |
|---|---|---|---|
| fresh input = 10,000 − 4,000 | 6,000 | 1,250,000 | 7,500 |
| cached input | 4,000 | 125,000 | 500 |
| billable output = 2,000 + 3,000 reasoning | 5,000 | 10,000,000 | 50,000 |
| **total** | | | **58,000 µ$ = $0.058** |

The naive "add all categories at one price" approach gives (10,000+4,000+2,000+3,000) × $1.25/M = 23,750 µ$, which is wrong: it double-counts cached tokens and prices reasoning as input.

Tests:
```
tests/test_pricing.py::test_worked_example_matches_hand_calculation PASSED
tests/test_pricing.py::test_cached_tokens_are_cheaper_than_fresh_input PASSED
tests/test_pricing.py::test_reasoning_tokens_are_billed_as_output PASSED
tests/test_pricing.py::test_categories_are_not_simply_added PASSED
tests/test_pricing.py::test_rounding_is_half_up_and_happens_once PASSED
tests/test_usage_rollup.py::test_monthly_cost_is_rounded_once_on_totals PASSED
```

### ☑ Pricing constants are pinned in config, with proof of correct totals

Constants: [app/config.py](app/config.py) (`TOKEN_PRICING`, `API_CALL_PRICE_MICROS`, `PLANS`). `/v1/usage` echoes them under `"pricing"`. The live `/v1/usage` above shows `ai_tokens_micros: 58000`, which matches the hand calculation, and `api_calls_micros: 100` = 1 call × 100 µ$.

---

## Stripe integration

### ☐→☑ Subscription checkout works end-to-end in Stripe test mode

Automated (Stripe API stubbed, webhook signed with a test secret exactly as Stripe signs):
```
tests/test_checkout.py::test_checkout_passes_tenant_id_to_stripe PASSED
tests/test_checkout.py::test_checkout_does_not_change_the_plan PASSED
tests/test_webhooks.py::test_checkout_completed_flips_free_to_pro PASSED   (free → webhook → worker → pro, /v1/usage shows 50,000 / 5,000,000)
```

**TODO before submitting: paste the live test-mode run here.** It needs your own Stripe test account (README → "Stripe test-mode setup"):
```
<paste: POST /v1/billing/checkout response>
<paste: stripe listen output showing checkout.session.completed → 200>
<paste: docker compose logs worker line "stripe event evt_… (checkout.session.completed) -> processed">
<paste: GET /v1/usage showing "plan":"pro" and limits 50000 / 5000000>
```

### ☑ Webhooks verify signatures, ignore duplicate events, and update tenant plan/status

Forged signature, live:
```
$ curl -i -X POST localhost:8000/webhooks/stripe -H "Stripe-Signature: t=1700000000,v1=forged" -d '{"id":"evt_forged","type":"checkout.session.completed"}'
HTTP/1.1 400 Bad Request
{"error":{"code":"invalid_signature", …}}

$ psql -c "SELECT count(*) AS stripe_events_stored FROM stripe_events;"
 stripe_events_stored
----------------------
                    0
```
Tests:
```
tests/test_webhooks.py::test_forged_signature_is_400_and_changes_nothing PASSED
tests/test_webhooks.py::test_tampered_body_fails_verification PASSED
tests/test_webhooks.py::test_old_timestamp_is_rejected PASSED
tests/test_webhooks.py::test_replayed_event_is_processed_once PASSED     (2nd delivery → "duplicate": true, 1 row)
tests/test_webhooks.py::test_checkout_completed_flips_free_to_pro PASSED
tests/test_webhooks.py::test_past_due_then_402_then_recovered PASSED
tests/test_webhooks.py::test_out_of_order_stale_event_is_ignored PASSED
tests/test_webhooks.py::test_subscription_deleted_downgrades_to_free PASSED
tests/test_webhooks.py::test_event_for_unknown_tenant_is_ignored PASSED
```
**TODO:** paste a live `stripe events resend evt_…` showing `"duplicate": true`.

---

## Data model, tests & documentation

### ☑ Database includes tenants, plans, subscriptions, and usage events; customer data isolated per tenant

Schema as a migration: [alembic/versions/0001_initial.py](alembic/versions/0001_initial.py). Tables: `plans`, `tenants`, `subscriptions`, `usage_events`, `idempotency_records`, `stripe_events`, `job_failures`. Index `ix_usage_events_tenant_type_time` serves the monthly rollup.

Isolation: the tenant comes only from the hashed `X-API-Key` and never from the body, every query is filtered by `tenant_id`, and idempotency keys are scoped per tenant.
```
tests/test_isolation.py::test_usage_is_per_tenant PASSED
tests/test_isolation.py::test_same_idempotency_key_in_two_tenants_is_two_requests PASSED
tests/test_isolation.py::test_tenant_cannot_be_chosen_in_the_body PASSED
```

### ☑ README + architecture diagram + setup instructions; required files present

[README.md](README.md) (diagram, run + seed steps, limitations), [capstone.yaml](capstone.yaml), [EVIDENCE.md](EVIDENCE.md), [BUILDLOG.md](BUILDLOG.md), [.env.example](.env.example).

---

## Shared requirements

| # | Requirement | Where |
|---|---|---|
| 1 | Layered architecture | `app/api` → `app/services` → `app/repositories` → DB |
| 2 | Validation at the boundary, never a 500 | `test_bad_bodies_are_422`, `test_missing_api_key_is_401`, `test_missing_idempotency_key_is_400`, `test_unknown_route_is_clean_404`. Live: cached > input → `422 validation_error` |
| 3 | ≥1 background job with retries + failure alert | [app/worker.py](app/worker.py), `test_worker_retries_then_alerts` (5 attempts with backoff → `failed` + `job_failures` row + ERROR log) |
| 4 | Real persistence | Alembic migration, indexes, unique + check constraints |
| 5 | Idempotency | metering (`Idempotency-Key`) + webhooks (Stripe event id) |
| 6 | Secrets clean | `.env` git-ignored, `SecretStr` (never printed), only `sk_test_` keys accepted, API keys stored hashed |
| 7 | Cost tracked if AI used | No real AI calls. Simulated tokens are costed per call and per month |
