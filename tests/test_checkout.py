"""Checkout session creation — Stripe's API is stubbed so tests need no network."""
from types import SimpleNamespace

import stripe

from tests.conftest import headers


def test_checkout_passes_tenant_id_to_stripe(client, make_tenant, monkeypatch):
    tid, key = make_tenant()
    captured = {}

    def fake_create(**params):
        captured.update(params)
        return SimpleNamespace(url="https://checkout.stripe.com/c/pay/cs_test_123", id="cs_test_123")

    monkeypatch.setattr(stripe.checkout.Session, "create", fake_create)
    r = client.post("/v1/billing/checkout", headers=headers(key))
    assert r.status_code == 200
    assert r.json() == {"checkout_url": "https://checkout.stripe.com/c/pay/cs_test_123", "session_id": "cs_test_123"}
    assert captured["mode"] == "subscription"
    assert captured["client_reference_id"] == str(tid)
    assert captured["subscription_data"] == {"metadata": {"tenant_id": str(tid)}}
    assert captured["line_items"] == [{"price": "price_test_pro", "quantity": 1}]


def test_checkout_refused_for_active_pro(client, make_tenant):
    _, key = make_tenant(plan="pro")
    assert client.post("/v1/billing/checkout", headers=headers(key)).status_code == 409


def test_checkout_does_not_change_the_plan(client, make_tenant, monkeypatch):
    _, key = make_tenant()
    monkeypatch.setattr(stripe.checkout.Session, "create",
                        lambda **_: SimpleNamespace(url="https://x", id="cs_1"))
    client.post("/v1/billing/checkout", headers=headers(key))
    assert client.get("/v1/usage", headers=headers(key)).json()["plan"] == "free"
