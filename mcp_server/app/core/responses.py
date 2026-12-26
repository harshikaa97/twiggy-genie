import json
from typing import Any

from starlette.types import Send


async def send_json(
    send: Send,
    status_code: int,
    payload: dict[str, Any],
    *,
    headers: dict[str, str] | None = None,
) -> None:
    body = json.dumps(payload).encode("utf-8")
    response_headers = {
        "content-type": "application/json",
        "content-length": str(len(body)),
    }
    if headers:
        response_headers.update({key.lower(): value for key, value in headers.items()})
    await send(
        {
            "type": "http.response.start",
            "status": status_code,
            "headers": [
                (key.encode("latin-1"), value.encode("latin-1"))
                for key, value in response_headers.items()
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})
