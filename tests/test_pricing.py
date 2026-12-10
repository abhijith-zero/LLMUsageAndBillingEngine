"""Pure money math — no database."""
import pytest

from app.services.pricing import TokenUsage, api_call_cost_micros, format_usd, token_cost_micros


def test_worked_example_matches_hand_calculation():
    # 10,000 input of which 4,000 cached; 2,000 output; 3,000 reasoning
    u = TokenUsage(input_tokens=10_000, cached_input_tokens=4_000, output_tokens=2_000, reasoning_tokens=3_000)
    # fresh 6,000 x $1.25/M      = 7,500 µ$
    # cached 4,000 x $0.125/M    =   500 µ$
    # (2,000+3,000) x $10/M      = 50,000 µ$
    assert token_cost_micros(u) == 58_000
    assert format_usd(58_000) == "$0.058000"


def test_cached_tokens_are_cheaper_than_fresh_input():
    fresh = TokenUsage(input_tokens=1_000_000)
    cached = TokenUsage(input_tokens=1_000_000, cached_input_tokens=1_000_000)
    assert token_cost_micros(fresh) == 1_250_000   # $1.25
    assert token_cost_micros(cached) == 125_000    # $0.125


def test_reasoning_tokens_are_billed_as_output():
    assert token_cost_micros(TokenUsage(reasoning_tokens=1_000)) == token_cost_micros(TokenUsage(output_tokens=1_000))
    assert token_cost_micros(TokenUsage(reasoning_tokens=1_000)) == 10_000


def test_categories_are_not_simply_added():
    u = TokenUsage(input_tokens=10_000, cached_input_tokens=4_000, output_tokens=2_000, reasoning_tokens=3_000)
    naive_all_at_input_rate = (10_000 + 4_000 + 2_000 + 3_000) * 1_250_000 // 1_000_000  # double-counts cached
    assert token_cost_micros(u) != naive_all_at_input_rate
    assert u.quota_tokens == 15_000  # cached is inside input, not added again


def test_rounding_is_half_up_and_happens_once():
    assert token_cost_micros(TokenUsage(input_tokens=1)) == 1      # 1.25 µ$ -> 1
    assert token_cost_micros(TokenUsage(input_tokens=2)) == 3      # 2.50 µ$ -> 3 (half-up)
    assert token_cost_micros(TokenUsage(input_tokens=1, cached_input_tokens=1)) == 0  # 0.125 -> 0


def test_api_call_cost():
    assert api_call_cost_micros(1_000) == 100_000  # $0.10


@pytest.mark.parametrize("kwargs", [
    {"input_tokens": 10, "cached_input_tokens": 11},
    {"input_tokens": -1},
    {"output_tokens": 1.5},
])
def test_invalid_token_counts_rejected(kwargs):
    with pytest.raises(ValueError):
        TokenUsage(**kwargs)
