"""Metering + quotas through the real HTTP API and a real Postgres."""
from datetime import UTC, datetime

from app.db import SessionLocal
from app.models import UsageEvent
from app.repositories import usage_events
from tests.conftest import gen_body, headers


def _preload(tenant_id, api_calls: int, tokens: int = 0):
    with SessionLocal() as s:
        s.add(UsageEvent(tenant_id=tenant_id, usage_type="api_call", quantity=api_calls,
                         idempotency_key="preload", occurred_at=datetime.now(UTC)))
        if tokens:
            s.add(UsageEvent(tenant_id=tenant_id, usage_type="ai_tokens", quantity=tokens,
                             input_tokens=tokens, cached_input_tokens=0, output_tokens=0, reasoning_tokens=0,
                             idempotency_key="preload", occurred_at=datetime.now(UTC)))
        s.commit()


def _count(tenant_id, key):
    with SessionLocal() as s:
        return usage_events.count_for_key(s, tenant_id, key)


# ---------- PROBE 1: same request twice -> one event, mirrored response ----------
def test_same_request_twice_records_one_event_and_mirrors_response(client, make_tenant):
    tid, key = make_tenant()
    first = client.post("/v1/generate", json=gen_body(), headers=headers(key, "req-1"))
    second = client.post("/v1/generate", json=gen_body(), headers=headers(key, "req-1"))

    assert first.status_code == second.status_code == 200
    assert first.content == second.content                     # byte-identical body
    assert first.headers["Idempotent-Replayed"] == "false"
    assert second.headers["Idempotent-Replayed"] == "true"
    assert _count(tid, "req-1") == 2                           # ONE api_call row + ONE ai_tokens row
    usage = client.get("/v1/usage", headers=headers(key)).json()
    assert usage["api_calls"]["used"] == 1


def test_same_key_with_different_body_is_rejected(client, make_tenant):
    tid, key = make_tenant()
    client.post("/v1/generate", json=gen_body(), headers=headers(key, "req-1"))
    r = client.post("/v1/generate", json=gen_body(output_tokens=999), headers=headers(key, "req-1"))
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "idempotency_key_reused"
    assert _count(tid, "req-1") == 2


def test_different_keys_are_different_requests(client, make_tenant):
    _, key = make_tenant()
    client.post("/v1/generate", json=gen_body(), headers=headers(key, "a"))
    client.post("/v1/generate", json=gen_body(), headers=headers(key, "b"))
    assert client.get("/v1/usage", headers=headers(key)).json()["api_calls"]["used"] == 2


# ---------- PROBE 2: the exact boundary ----------
def test_request_at_boundary_allowed_then_429(client, make_tenant):
    tid, key = make_tenant()
    _preload(tid, api_calls=999)

    at_limit = client.post("/v1/generate", json=gen_body(), headers=headers(key, "call-1000"))
    assert at_limit.status_code == 200
    assert at_limit.json()["usage_after"]["api_calls"] == {"used": 1000, "limit": 1000}

    over = client.post("/v1/generate", json=gen_body(), headers=headers(key, "call-1001"))
    assert over.status_code == 429
    err = over.json()["error"]
    assert err["code"] == "quota_exceeded"
    assert "1,000 used + 1 requested would exceed the limit of 1,000" in err["message"]
    assert "Upgrade to Pro" in err["message"]
    assert int(over.headers["Retry-After"]) > 0
    assert _count(tid, "call-1001") == 0                       # nothing recorded

    # a RETRY of the request that succeeded at the boundary still gets its original 200
    retry = client.post("/v1/generate", json=gen_body(), headers=headers(key, "call-1000"))
    assert retry.status_code == 200 and retry.content == at_limit.content


def test_token_quota_boundary(client, make_tenant):
    tid, key = make_tenant()
    _preload(tid, api_calls=0, tokens=99_850)
    ok = client.post("/v1/generate", json=gen_body(input_tokens=100, output_tokens=50), headers=headers(key, "t1"))
    assert ok.status_code == 200 and ok.json()["usage_after"]["ai_tokens"]["used"] == 100_000
    r = client.post("/v1/generate", json=gen_body(input_tokens=1, output_tokens=0), headers=headers(key, "t2"))
    assert r.status_code == 429 and r.json()["error"]["details"]["usage_type"] == "ai_tokens"


def test_past_due_tenant_gets_402(client, make_tenant):
    _, key = make_tenant(plan="pro", status="past_due")
    r = client.post("/v1/generate", json=gen_body(), headers=headers(key, "x"))
    assert r.status_code == 402
    assert r.json()["error"]["code"] == "payment_required"
    assert "past_due" in r.json()["error"]["message"]


# ---------- validation at the boundary: clean 4xx, never 500 ----------
def test_missing_api_key_is_401(client):
    r = client.post("/v1/generate", json=gen_body(), headers={"Idempotency-Key": "x"})
    assert r.status_code == 401 and r.json()["error"]["code"] == "unauthorized"


def test_wrong_api_key_is_401(client):
    r = client.post("/v1/generate", json=gen_body(), headers=headers("nope", "x"))
    assert r.status_code == 401


def test_missing_idempotency_key_is_400(client, make_tenant):
    _, key = make_tenant()
    r = client.post("/v1/generate", json=gen_body(), headers=headers(key))
    assert r.status_code == 400 and r.json()["error"]["code"] == "idempotency_key_required"


def test_bad_bodies_are_422(client, make_tenant):
    _, key = make_tenant()
    bad_bodies = [
        gen_body(cached_input_tokens=500, input_tokens=100),   # cached > input
        gen_body(output_tokens=-1),
        gen_body(input_tokens="100"),                          # strings are not ints
        gen_body(input_tokens=1.5),
        gen_body(unknown_field=1),
        {"output_tokens": 1},                                  # input_tokens missing
    ]
    for i, body in enumerate(bad_bodies):
        r = client.post("/v1/generate", json=body, headers=headers(key, f"bad-{i}"))
        assert r.status_code == 422, body
        assert r.json()["error"]["code"] == "validation_error"
    r = client.post("/v1/generate", content=b"{not json", headers={**headers(key, "bad-json"),
                                                                    "Content-Type": "application/json"})
    assert r.status_code == 422


def test_unknown_route_is_clean_404(client):
    r = client.get("/nope")
    assert r.status_code == 404 and r.json()["error"]["code"] == "http_error"
