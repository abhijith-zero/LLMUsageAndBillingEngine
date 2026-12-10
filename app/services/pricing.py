"""Money math. Pure functions, integers only.

The token rules:
  * cached input tokens are PART OF the input tokens, and are cheaper
      -> fresh input = input - cached, each priced at its own rate
  * reasoning tokens are billed as OUTPUT tokens
  * so the categories cannot simply be added together and multiplied by one price
"""
from dataclasses import dataclass

from app.config import API_CALL_PRICE_MICROS, MICROS_PER_USD, TOKEN_PRICING, TOKENS_PER_PRICE_UNIT, TokenPricing


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int = 0          # total prompt tokens, INCLUDING cached ones
    cached_input_tokens: int = 0   # the subset of input served from cache
    output_tokens: int = 0         # visible output
    reasoning_tokens: int = 0      # hidden "thinking" tokens — billed as output

    def __post_init__(self):
        validate_tokens(self)

    @property
    def fresh_input_tokens(self) -> int:
        return self.input_tokens - self.cached_input_tokens

    @property
    def billable_output_tokens(self) -> int:
        return self.output_tokens + self.reasoning_tokens

    @property
    def quota_tokens(self) -> int:
        """Tokens counted against the monthly token quota. Cached is already
        inside input_tokens, so it is NOT added again."""
        return self.input_tokens + self.output_tokens + self.reasoning_tokens


def validate_tokens(u: TokenUsage) -> None:
    for name in ("input_tokens", "cached_input_tokens", "output_tokens", "reasoning_tokens"):
        value = getattr(u, name)
        if not isinstance(value, int) or isinstance(value, bool) or value < 0:
            raise ValueError(f"{name} must be a non-negative integer")
    if u.cached_input_tokens > u.input_tokens:
        raise ValueError("cached_input_tokens cannot exceed input_tokens")


def _round_half_up_div(numerator: int, denominator: int) -> int:
    return (numerator + denominator // 2) // denominator


def token_cost_micros(u: TokenUsage, pricing: TokenPricing = TOKEN_PRICING) -> int:
    """Cost of a set of tokens in µ$. Every term is multiplied out exactly first;
    we divide (and round half-up) only ONCE at the very end, so no rounding drift."""
    numerator = (u.fresh_input_tokens * pricing.input_micros_per_mtok
                 + u.cached_input_tokens * pricing.cached_input_micros_per_mtok
                 + u.billable_output_tokens * pricing.output_micros_per_mtok)
    return _round_half_up_div(numerator, TOKENS_PER_PRICE_UNIT)


def api_call_cost_micros(calls: int) -> int:
    return calls * API_CALL_PRICE_MICROS


def format_usd(micros: int) -> str:
    """Display only — never feed this back into math. 58_000 -> "$0.058000"."""
    sign = "-" if micros < 0 else ""
    whole, frac = divmod(abs(micros), MICROS_PER_USD)
    return f"{sign}${whole}.{frac:06d}"
