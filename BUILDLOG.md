# BUILDLOG — AI usage log

AI assistant used: Claude (Claude Code), for planning, code generation, tests and docs.
I (the author) own every line. Below: where it helped, where it was wrong, what changed.

> Add your own entries as you review and extend the code. Honesty is graded, perfection is not.

## Where AI helped
- **Planning:** turned the capstone brief into a per-function plan (inputs, outputs, reasoning) before any code was written.
- **Idempotency design:** suggested three layers (tenant row lock, stored response, unique DB constraint) and putting the replay check *before* the quota check, so a retry of a request that succeeded at exactly 1000/1000 still gets its 200.
- **Money math:** integer micro-dollars, with a single rounding step on the monthly totals instead of summing per-call rounded costs.
- **Tests:** a concurrency test (30 parallel requests at 990/1000 → exactly 10 succeed) that a naive check-then-insert would fail.

## Where AI was wrong / what I changed
1. **Alembic couldn't import the app.** The first `docker compose up` failed with `ModuleNotFoundError: No module named 'app'`, because the alembic CLI doesn't put the working directory on `sys.path`. Fix: `prepend_sys_path = .` in `alembic.ini`.
2. **Forged webhook returned 503, not 400.** With no `STRIPE_WEBHOOK_SECRET` set, the first version answered `503 not configured`. Probe 4 expects a forged webhook to get 400, and an event we can't verify must never be trusted. It now returns `400 invalid_signature` (and logs that the secret is missing).
3. **Replays weren't byte-identical (caught during design).** Postgres `JSONB` re-orders object keys, so a replayed body would differ in key order from the original. Fix: every JSON response is rendered with sorted keys (`CanonicalJSONResponse`).
4. **Stale tenant data after locking (caught during design).** The auth step loads the tenant *before* the row lock. Without `populate_existing=True`, SQLAlchemy would reuse that cached object and could check the quota against an old plan/status. The lock query now forces a fresh read.

## Things I verified by hand
- Worked pricing example (58,000 µ$) recomputed on paper.
- `docker compose up` → seed → 46 tests passing → live curl transcripts in EVIDENCE.md.
