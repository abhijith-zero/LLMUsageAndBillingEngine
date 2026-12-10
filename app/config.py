"""Settings (from the environment) and the PINNED plan + pricing constants.

Money is always an integer number of micro-dollars (µ$): 1 USD = 1_000_000 µ$.
Floats never appear in the money path.
"""
from dataclasses import dataclass
from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

MICROS_PER_USD = 1_000_000
TOKENS_PER_PRICE_UNIT = 1_000_000  # token prices are quoted "per 1M tokens"


@dataclass(frozen=True)
class PlanSpec:
    id: str
    name: str
    api_call_limit: int       # API calls per calendar month
    token_limit: int          # AI tokens per calendar month
    monthly_fee_micros: int   # flat subscription fee


PLANS: dict[str, PlanSpec] = {
    "free": PlanSpec("free", "Free", api_call_limit=1_000, token_limit=100_000, monthly_fee_micros=0),
    "pro": PlanSpec("pro", "Pro", api_call_limit=50_000, token_limit=5_000_000, monthly_fee_micros=20_000_000),
}


@dataclass(frozen=True)
class TokenPricing:
    """µ$ per 1,000,000 tokens."""
    input_micros_per_mtok: int = 1_250_000          # $1.25 / M fresh input tokens
    cached_input_micros_per_mtok: int = 125_000     # $0.125 / M cached input tokens (90% cheaper)
    output_micros_per_mtok: int = 10_000_000        # $10.00 / M output tokens (reasoning billed here too)


TOKEN_PRICING = TokenPricing()
API_CALL_PRICE_MICROS = 100  # $0.0001 per API call


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://billing:billing@localhost:5433/billing"
    stripe_secret_key: SecretStr = SecretStr("")      # SecretStr: never printed in logs/reprs
    stripe_webhook_secret: SecretStr = SecretStr("")
    stripe_pro_price_id: str = ""
    app_base_url: str = "http://localhost:8000"
    webhook_tolerance_seconds: int = 300
    worker_poll_seconds: float = 1.0
    worker_max_attempts: int = 5


@lru_cache
def get_settings() -> Settings:
    return Settings()
