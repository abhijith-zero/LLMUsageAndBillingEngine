import json
from typing import Any

from fastapi.responses import JSONResponse


class CanonicalJSONResponse(JSONResponse):
    """JSON with sorted keys. Postgres JSONB re-orders keys when it stores a
    response, so sorting makes an idempotent replay byte-identical to the
    original response."""

    def render(self, content: Any) -> bytes:
        return json.dumps(content, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
