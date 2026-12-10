"""PROBES 3 & 4 — Stripe webhooks: signature, dedupe, plan sync, background worker."""
import json
import time

from sqlalchemy import func, select

from app import worker
from app.db import SessionLocal
from app.models import JobFailure, StripeEvent, Tenant
from app.services import webhook_processor
from tests.conftest import gen_body, headers, post_event, sign


def _checkout_event(tenant_id, event_id="evt_checkout_1", created=1_000):
    return {"id": event_id, "type": "checkout.session.completed", "created": created,
            "data": {"object": {"object": "checkout.session", "id": "cs_test_1", "mode": "subscription",
                                "payment_status": "paid", "client_reference_id": str(tenant_id),
                                "customer": "cus_test_1", "subscription": "sub_test_1",
                                "metadata": {"tenant_id": str(tenant_id)}}}}


def _sub_event(tenant_id, status, event_id, created, etype="customer.subscription.updated"):
    return {"id": event_id, "type": etype, "created": created,
            "data": {"object": {"object": "subscription", "id": "sub_test_1", "customer": "cus_test_1",
                                "status": status, "metadata": {"tenant_id": str(tenant_id)},
                                "items": {"data": [{"price": {"id": "price_test_pro"},
                                                    "current_period_end": 1_900_000_000}]}}}}


def _drain():
    while worker.process_one():
        pass


def _tenant(tid) -> Tenant:
    with SessionLocal() as s:
        return s.get(Tenant, tid)


def _event_count():
    with SessionLocal() as s:
        return s.execute(select(func.count()).select_from(StripeEvent)).scalar_one()


# ---------- PROBE 4a: forged signature ----------
def test_forged_signature_is_400_and_changes_nothing(client, make_tenant):
    tid, _ = make_tenant()
    payload = json.dumps(_checkout_event(tid))
    for bad in (sign(payload, secret="whsec_wrong"), "t=1,v1=deadbeef", "garbage"):
        r = client.post("/webhooks/stripe", content=payload, headers={"Stripe-Signature": bad})
        assert r.status_code == 400 and r.json()["error"]["code"] == "invalid_signature"
    r = client.post("/webhooks/stripe", content=payload)  # no signature at all
    assert r.status_code == 400
    _drain()
    assert _event_count() == 0
    assert _tenant(tid).plan_id == "free"


def test_tampered_body_fails_verification(client, make_tenant):
    tid, _ = make_tenant()
    payload = json.dumps(_checkout_event(tid))
    good_sig = sign(payload)
    tampered = payload.replace("cus_test_1", "cus_evil")
    assert client.post("/webhooks/stripe", content=tampered, headers={"Stripe-Signature": good_sig}).status_code == 400


def test_old_timestamp_is_rejected(client, make_tenant):
    tid, _ = make_tenant()
    payload = json.dumps(_checkout_event(tid))
    r = client.post("/webhooks/stripe", content=payload,
                    headers={"Stripe-Signature": sign(payload, timestamp=int(time.time()) - 3600)})
    assert r.status_code == 400


# ---------- PROBE 4b: replay ----------
def test_replayed_event_is_processed_once(client, make_tenant):
    tid, _ = make_tenant()
    event = _checkout_event(tid)
    first, second = post_event(client, event), post_event(client, event)
    assert first.status_code == second.status_code == 200
    assert first.json()["duplicate"] is False and second.json()["duplicate"] is True
    assert _event_count() == 1


# ---------- PROBE 3: Free -> Pro via webhook ----------
def test_checkout_completed_flips_free_to_pro(client, make_tenant):
    tid, key = make_tenant()
    assert client.get("/v1/usage", headers=headers(key)).json()["plan"] == "free"

    post_event(client, _checkout_event(tid))
    assert _tenant(tid).plan_id == "free"          # webhook only stores; the worker applies
    _drain()

    usage = client.get("/v1/usage", headers=headers(key)).json()
    assert usage["plan"] == "pro" and usage["status"] == "active"
    assert usage["api_calls"]["limit"] == 50_000 and usage["ai_tokens"]["limit"] == 5_000_000
    assert _tenant(tid).stripe_customer_id == "cus_test_1"


def test_past_due_then_402_then_recovered(client, make_tenant):
    tid, key = make_tenant()
    post_event(client, _checkout_event(tid, created=1_000))
    post_event(client, _sub_event(tid, "past_due", "evt_2", created=2_000))
    _drain()
    assert client.post("/v1/generate", json=gen_body(), headers=headers(key, "a")).status_code == 402

    post_event(client, _sub_event(tid, "active", "evt_3", created=3_000))
    _drain()
    assert client.post("/v1/generate", json=gen_body(), headers=headers(key, "a")).status_code == 200


def test_out_of_order_stale_event_is_ignored(client, make_tenant):
    tid, _ = make_tenant()
    post_event(client, _sub_event(tid, "active", "evt_new", created=5_000))
    _drain()
    post_event(client, _sub_event(tid, "past_due", "evt_old", created=4_000))  # arrives late
    _drain()
    t = _tenant(tid)
    assert (t.plan_id, t.status) == ("pro", "active")
    with SessionLocal() as s:
        assert s.get(StripeEvent, "evt_old").status == "ignored"


def test_subscription_deleted_downgrades_to_free(client, make_tenant):
    tid, key = make_tenant()
    post_event(client, _checkout_event(tid))
    post_event(client, _sub_event(tid, "canceled", "evt_del", created=9_000, etype="customer.subscription.deleted"))
    _drain()
    usage = client.get("/v1/usage", headers=headers(key)).json()
    assert usage["plan"] == "free" and usage["api_calls"]["limit"] == 1_000


def test_event_for_unknown_tenant_is_ignored(client):
    event = _checkout_event("00000000-0000-0000-0000-000000000000")
    event["data"]["object"]["customer"] = "cus_nobody"
    post_event(client, event)
    _drain()
    with SessionLocal() as s:
        assert s.get(StripeEvent, event["id"]).status == "ignored"


# ---------- background job: retries + failure alert ----------
def test_worker_retries_then_alerts(client, make_tenant, monkeypatch):
    tid, _ = make_tenant()
    monkeypatch.setattr(webhook_processor, "process_event",
                        lambda *_: (_ for _ in ()).throw(RuntimeError("stripe is down")))
    post_event(client, _checkout_event(tid))

    from datetime import UTC, datetime, timedelta
    t = datetime.now(UTC)
    for attempt in range(5):
        assert worker.process_one(now=t) is True
        t += timedelta(seconds=2 ** (attempt + 1) + 1)   # jump past the backoff

    with SessionLocal() as s:
        ev = s.get(StripeEvent, "evt_checkout_1")
        assert ev.status == "failed" and ev.attempts == 5 and "stripe is down" in ev.last_error
        assert s.execute(select(func.count()).select_from(JobFailure)).scalar_one() == 1
    assert worker.process_one(now=t) is False           # failed events are not picked up again
