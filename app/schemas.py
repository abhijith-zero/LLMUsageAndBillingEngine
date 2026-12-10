from pydantic import BaseModel, ConfigDict, Field, model_validator

MAX_TOKENS_PER_REQUEST = 10_000_000


class GenerateRequest(BaseModel):
    """Simulated AI call: the client reports token counts, we meter them.
    Strict ints: "5", 5.5 or true are rejected instead of silently coerced."""
    model_config = ConfigDict(extra="forbid")

    prompt: str | None = Field(default=None, max_length=10_000)
    input_tokens: int = Field(ge=0, le=MAX_TOKENS_PER_REQUEST, strict=True)
    cached_input_tokens: int = Field(default=0, ge=0, le=MAX_TOKENS_PER_REQUEST, strict=True)
    output_tokens: int = Field(ge=0, le=MAX_TOKENS_PER_REQUEST, strict=True)
    reasoning_tokens: int = Field(default=0, ge=0, le=MAX_TOKENS_PER_REQUEST, strict=True)

    @model_validator(mode="after")
    def cached_is_part_of_input(self):
        # cached tokens are a SUBSET of input tokens, never extra
        if self.cached_input_tokens > self.input_tokens:
            raise ValueError("cached_input_tokens cannot exceed input_tokens (cached tokens are part of the input)")
        return self


class CheckoutResponse(BaseModel):
    checkout_url: str
    session_id: str
