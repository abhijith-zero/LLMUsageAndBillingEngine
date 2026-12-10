# Usage Metering & Billing Engine

A backend service that answers the three questions every SaaS has:

1. **How much has this customer used?** Every billable request is recorded as usage events, **exactly once**, even when the client retries.
2. **What does it cost?** API calls and AI tokens are priced with integer money math. Cached input tokens are cheaper, and reasoning tokens are billed as output.
3. **Have they hit their limit?** Quotas are checked *before* the action. Over the limit you get `429`; a failed payment gets `402`. Both come with a message explaining why.

Plans are paid through **Stripe Checkout in test mode**. Signed, de-duplicated webhooks keep each tenant's plan in sync with Stripe.

Stack: Python 3.12 · FastAPI · PostgreSQL 16 · SQLAlchemy 2 + Alembic · Stripe (test mode) · pytest · Docker Compose.

---

## Quick start

Needs only **Docker** (Docker Desktop on Windows/macOS).

```bash
cp .env.example .env                                  # Stripe values are only needed for Checkout
docker compose up --build -d                          # run: db + migrations + api + worker
docker compose exec api python -m scripts.seed        # seed: demo tenants
docker compose exec api pytest -q                     # test: 46 tests, separate test database
```

API: http://localhost:8000 · interactive docs: http://localhost:8000/docs

Demo API keys (created by the seed step; they are local demo credentials, not secrets):

| Tenant | `X-API-Key` | State after seeding |
|---|---|---|
| acme | `mk_demo_acme` | Free, no usage |
| globex | `mk_demo_globex` | Free, no usage |
| initech | `mk_demo_initech` | Free, **999 / 1,000** API calls, 99,000 / 100,000 tokens |

Re-running the seed step resets these three tenants.

### Try it

```bash
# a billable request (the AI tokens are simulated: you report the counts)
curl -X POST localhost:8000/v1/generate \
  -H "X-API-Key: mk_demo_acme" -H "Idempotency-Key: my-req-1" -H "Content-Type: application/json" \
  -d '{"input_tokens":10000,"cached_input_tokens":4000,"output_tokens":2000,"reasoning_tokens":3000}'

# send the exact same thing again: same response, header Idempotent-Replayed: true, no new usage
# this month's usage and cost
curl localhost:8000/v1/usage -H "X-API-Key: mk_demo_acme"
```

---

## Architecture

```
                 X-API-Key + Idempotency-Key
Client ──POST /v1/generate──▶ API layer (FastAPI: validation, auth, status codes)
                                   │
                                   ▼
                        MeterService.record()  ── one DB transaction ──────────────┐
                          1. lock tenant row (SELECT … FOR UPDATE)                 │
                          2. key seen before? ──yes──▶ return stored response      │
                          3. quota check ──over──▶ 429 / payment failed ──▶ 402    │
                          4. insert usage_events (unique per tenant+key+type)      │
                          5. store response in idempotency_records, COMMIT ────────┘

Client ──GET /v1/usage──▶ rollup(usage_events this month) → { used, limit, cost }

Client ──POST /v1/billing/checkout──▶ Stripe Checkout (test mode) ──▶ customer pays (4242…)

Stripe ──signed webhook──▶ POST /webhooks/stripe
                             │ verify signature on raw body   (forged → 400, nothing stored)
                             │ INSERT stripe_events ON CONFLICT DO NOTHING (replay → ignored)
                             ▼ 200 right away
                        stripe_events (queue) ──▶ worker (background job)
                                                   │ apply event → tenant plan / status
                                                   │ failure → retry with backoff (2s, 4s, 8s, 16s)
                                                   └ 5th failure → status=failed + ALERT (log + job_failures)
```

Code layout (layered: HTTP → services → repositories → database):

```
app/api/            HTTP only: routes, headers, status codes
app/services/       business rules: pricing, quota, metering, rollup, checkout, webhook processing
app/repositories/   the only place SQL lives
app/models.py       tables          alembic/versions/   the schema as migrations
app/worker.py       background job  scripts/seed.py     demo data
```

---

## Plans

| Plan | API calls / month | AI tokens / month | Fee |
|---|---|---|---|
| Free | 1,000 | 100,000 | $0 |
| Pro | 50,000 | 5,000,000 | $20.00 / month (Stripe test price) |

Defined once in [app/config.py](app/config.py) (`PLANS`) and synced into the `plans` table at startup.

## Pricing (pinned in [app/config.py](app/config.py))

All money is stored and computed as **integer micro-dollars** (µ$, 1 USD = 1,000,000 µ$). No floats.

| Item | Price |
|---|---|
| API call | 100 µ$ ($0.0001) each |
| Fresh input tokens | $1.25 / 1M (1,250,000 µ$) |
| Cached input tokens | $0.125 / 1M (125,000 µ$), 90% cheaper |
| Output tokens (**reasoning tokens included**) | $10.00 / 1M (10,000,000 µ$) |

**Token rules:**

```
fresh_input     = input_tokens - cached_input_tokens     (cached is PART of input)
billable_output = output_tokens + reasoning_tokens       (reasoning is billed as output)
cost µ$ = round_half_up( (fresh_input × 1,250,000 + cached × 125,000 + billable_output × 10,000,000) / 1,000,000 )
tokens counted against the quota = input + output + reasoning   (cached is not added a 2nd time)
```

The monthly cost in `/v1/usage` is computed from the month's **summed** token categories, so rounding happens once on the totals. Per-request costs in `/v1/generate` responses are informational and are each rounded on their own.

## The rules (what the acceptance probes check)

| Situation | Result |
|---|---|
| Same `Idempotency-Key` + same body again | Original response replayed (`Idempotent-Replayed: true`), **no new usage** |
| Same key, **different** body | `422 idempotency_key_reused` |
| Missing `Idempotency-Key` | `400`. Billable calls must be retry-safe. |
| `used + requested ≤ limit` | **Allowed.** At 999/1000, a 1-call request succeeds and lands exactly on 1000. |
| `used + requested > limit` | `429 quota_exceeded`, message with used/requested/limit, `Retry-After` until the 1st of next month (UTC), plus an upgrade hint on Free. **Nothing is recorded.** |
| Subscription `past_due` / `unpaid` | `402 payment_required`, even if quota is left |
| Retry of a request that succeeded at the boundary | Still gets its original `200` (the replay check runs before the quota check) |
| Rejected requests (402/429) | Not stored as idempotent results, so a retry after upgrading/paying is evaluated again |
| Forged / tampered / stale webhook | `400`, nothing stored |
| Same Stripe event delivered twice | Second delivery returns `duplicate: true` and is not processed again |
| Billing period | Calendar month, UTC |

### Stripe → tenant mapping

| Stripe event / status | Tenant |
|---|---|
| `checkout.session.completed` (paid) | → Pro, active |
| `customer.subscription.updated` `active`/`trialing` | → Pro, active |
| `…updated` `past_due`/`unpaid` | Pro, but billable calls get **402** |
| `customer.subscription.deleted`, `canceled` | → Free |
| Event older than the last one applied | ignored (Stripe doesn't guarantee order) |

---

## Stripe test-mode setup (for real Checkout)

No credit card is needed, and only `sk_test_…` keys are accepted (the app refuses live keys).

1. In the Stripe dashboard (test mode), create a product "Pro" with a $20/month recurring price. Put its `price_…` id into `.env` as `STRIPE_PRO_PRICE_ID`, and your test secret key as `STRIPE_SECRET_KEY`.
2. Install the [Stripe CLI](https://docs.stripe.com/stripe-cli) and run:
   ```bash
   stripe login
   stripe listen --forward-to localhost:8000/webhooks/stripe
   ```
   Copy the printed `whsec_…` into `.env` as `STRIPE_WEBHOOK_SECRET`, then `docker compose up -d` to reload.
3. Start a checkout and pay with card `4242 4242 4242 4242`, any future expiry, any CVC:
   ```bash
   curl -X POST localhost:8000/v1/billing/checkout -H "X-API-Key: mk_demo_acme"   # open checkout_url
   curl localhost:8000/v1/usage -H "X-API-Key: mk_demo_acme"                     # plan: "pro"
   ```
4. Replay an event to see the de-duplication: `stripe events resend evt_…`, then check `docker compose logs worker`.

---

## Limitations (honest)

- **Calendar-month periods** for every plan, not aligned to each Stripe billing cycle. No proration, invoices or overage billing (out of scope).
- **Rollups use `SUM` over `usage_events`** with a composite index. That's fine at this scale. A high-volume system would keep per-period counters or pre-aggregated rollups.
- **One row lock per tenant** serializes that tenant's billable requests. That's correct, but one very hot tenant is limited by that row's throughput.
- **Failure alerts** are a structured `ERROR` log line plus a `job_failures` row. Wiring them to Slack/email/pager is left out.
- **Token counts are trusted from the client** (they're simulated). A real system would take them from the model provider's response.
- **Missed webhooks** are not reconciled (no nightly job comparing against Stripe yet).
- API keys are SHA-256 hashed, with no key rotation/management endpoints. Demo tenants come from the seed script.

## Files

- [EVIDENCE.md](EVIDENCE.md): one proof per requirement
- [BUILDLOG.md](BUILDLOG.md): where AI helped, where it was wrong
- [capstone.yaml](capstone.yaml): run / seed / test commands for the evaluator
- [.env.example](.env.example): every environment variable, with placeholders
