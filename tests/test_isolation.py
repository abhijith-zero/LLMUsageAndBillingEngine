"""Tenants never see or affect each other's data."""
from tests.conftest import gen_body, headers


def test_usage_is_per_tenant(client, make_tenant):
    _, key_a = make_tenant("tenant-a")
    _, key_b = make_tenant("tenant-b")
    for i in range(3):
        client.post("/v1/generate", json=gen_body(), headers=headers(key_a, f"a-{i}"))

    a = client.get("/v1/usage", headers=headers(key_a)).json()
    b = client.get("/v1/usage", headers=headers(key_b)).json()
    assert a["tenant"] == "tenant-a" and a["api_calls"]["used"] == 3
    assert b["tenant"] == "tenant-b" and b["api_calls"]["used"] == 0


def test_same_idempotency_key_in_two_tenants_is_two_requests(client, make_tenant):
    _, key_a = make_tenant()
    _, key_b = make_tenant()
    ra = client.post("/v1/generate", json=gen_body(), headers=headers(key_a, "shared-key"))
    rb = client.post("/v1/generate", json=gen_body(), headers=headers(key_b, "shared-key"))
    assert ra.headers["Idempotent-Replayed"] == rb.headers["Idempotent-Replayed"] == "false"
    assert ra.json()["tenant_id"] != rb.json()["tenant_id"]


def test_tenant_cannot_be_chosen_in_the_body(client, make_tenant):
    tid_a, _ = make_tenant()
    _, key_b = make_tenant()
    r = client.post("/v1/generate", json={**gen_body(), "tenant_id": str(tid_a)}, headers=headers(key_b, "x"))
    assert r.status_code == 422  # unknown fields are refused outright
