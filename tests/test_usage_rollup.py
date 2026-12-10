"""PROBE 5 — /usage matches the pinned pricing constants."""
from tests.conftest import gen_body, headers

WORKED = gen_body(input_tokens=10_000, cached_input_tokens=4_000, output_tokens=2_000, reasoning_tokens=3_000)


def test_worked_example_through_the_api(client, make_tenant):
    _, key = make_tenant()
    r = client.post("/v1/generate", json=WORKED, headers=headers(key, "worked"))
    assert r.status_code == 200
    assert r.json()["cost"] == {"api_call_micros": 100, "ai_tokens_micros": 58_000,
                                "total_micros": 58_100, "total_usd": "$0.058100"}

    usage = client.get("/v1/usage", headers=headers(key)).json()
    assert usage["ai_tokens"]["used"] == 15_000                      # 10,000 + 2,000 + 3,000
    assert usage["ai_tokens"]["breakdown"] == {"input": 10_000, "cached_input": 4_000, "fresh_input": 6_000,
                                               "output": 2_000, "reasoning": 3_000, "billable_output": 5_000}
    assert usage["cost"] == {"plan_fee_micros": 0, "api_calls_micros": 100, "ai_tokens_micros": 58_000,
                             "total_micros": 58_100, "total_usd": "$0.058100"}


def test_monthly_cost_is_rounded_once_on_totals(client, make_tenant):
    _, key = make_tenant()
    one_token = gen_body(input_tokens=1, output_tokens=0)
    a = client.post("/v1/generate", json=one_token, headers=headers(key, "r1")).json()
    client.post("/v1/generate", json=one_token, headers=headers(key, "r2"))
    assert a["cost"]["ai_tokens_micros"] == 1            # 1.25 µ$ on its own -> 1
    usage = client.get("/v1/usage", headers=headers(key)).json()
    assert usage["cost"]["ai_tokens_micros"] == 3        # 2 tokens = 2.50 µ$ -> 3, not 1 + 1


def test_pro_plan_fee_included(client, make_tenant):
    _, key = make_tenant(plan="pro")
    usage = client.get("/v1/usage", headers=headers(key)).json()
    assert usage["plan"] == "pro"
    assert usage["api_calls"]["limit"] == 50_000 and usage["ai_tokens"]["limit"] == 5_000_000
    assert usage["cost"]["plan_fee_micros"] == 20_000_000 and usage["cost"]["total_usd"] == "$20.000000"
