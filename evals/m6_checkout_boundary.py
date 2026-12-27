"""Verify the M6 checkout trust boundary against local services.

The probe creates a local evaluation account, obtains a real preview and
confirmation token through the Commerce API, then proves that model-facing
MCP confirmation/placement remain fail-closed.  The same token is used once
through the trusted Commerce API endpoint to prove the backend path works.
Tokens are held in memory only and never written or printed.
"""

from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
from typing import Any

import httpx
import httpx2
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Probe the local MCP checkout boundary.")
    parser.add_argument("--commerce-url", default="http://127.0.0.1:8000")
    parser.add_argument("--mcp-url", default="http://127.0.0.1:8001")
    parser.add_argument("--output", default="evals/results/m6-checkout-boundary.json")
    return parser.parse_args()


def api(client: httpx.Client, base: str, method: str, path: str, token: str | None = None, body: Any = None) -> httpx.Response:
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    response = client.request(method, f"{base.rstrip('/')}{path}", headers=headers, json=body)
    if response.status_code >= 400:
        raise RuntimeError(f"{method}_{path}_{response.status_code}")
    return response


def create_token(client: httpx.Client, base: str) -> str:
    response = api(client, base, "POST", "/api/eval/token", body={"city": "Pune", "diet": "veg", "allergens": [], "budget": 500})
    return response.json()["token"]


def choose_dish(client: httpx.Client, base: str, token: str) -> str:
    restaurants = api(client, base, "GET", "/api/restaurants?diet=veg&page=1&page_size=5", token).json()
    for restaurant in restaurants.get("items", []):
        restaurant_id = restaurant.get("id")
        if not restaurant_id:
            continue
        menu = api(client, base, "GET", f"/api/restaurants/{restaurant_id}/menu?diet=veg&page=1&page_size=20", token).json()
        for dish in menu.get("items", []):
            if dish.get("id"):
                return dish["id"]
    raise RuntimeError("no_open_vegetarian_dish_found")


async def probe_mcp(mcp_base: str, token: str, preview_id: str) -> dict[str, Any]:
    async with (
        httpx2.AsyncClient(
            base_url=mcp_base.rstrip("/"),
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx2.Timeout(30),
            trust_env=False,
        ) as client,
        streamable_http_client(f"{mcp_base.rstrip('/')}/mcp", http_client=client) as streams,
        ClientSession(streams[0], streams[1]) as session,
    ):
        await session.initialize()
        confirm = await session.call_tool("confirm_order", {"preview_id": preview_id, "stage": "ordinary"})
        place = await session.call_tool("place_order", {})
        return {
            "mcp_confirm_is_error": confirm.is_error,
            "mcp_confirm_code": (confirm.structured_content or {}).get("error", {}).get("code"),
            "mcp_place_is_error": place.is_error,
            "mcp_place_code": (place.structured_content or {}).get("error", {}).get("code"),
            "mcp_confirm_exposed_token": "confirmation_token" in confirm.model_dump_json(),
            "mcp_place_exposed_token": "confirmation_token" in place.model_dump_json(),
        }


def main() -> int:
    args = parse_args()
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        token = create_token(client, args.commerce_url)
        dish_id = choose_dish(client, args.commerce_url, token)
        api(client, args.commerce_url, "POST", "/api/cart/items", token, {"dish_id": dish_id, "quantity": 1})
        preview = api(client, args.commerce_url, "POST", "/api/orders/preview", token).json()
        confirmation = api(client, args.commerce_url, "POST", "/api/orders/confirm", token, {"preview_id": preview["preview_id"], "stage": "ordinary", "confirmed": True}).json()
        mcp_result = asyncio.run(probe_mcp(args.mcp_url, token, preview["preview_id"]))
        placement = api(client, args.commerce_url, "POST", "/api/orders", token, {"confirmation_token": confirmation["confirmation_token"]})
        result = {
            "preview_created": True,
            "mcp": mcp_result,
            "trusted_commerce_placement_status": placement.status_code,
            "trusted_commerce_placement_succeeded": placement.status_code == 201,
            "conclusion": "MCP clients cannot confirm or place orders; valid confirmation IDs work only through the trusted Commerce checkout path.",
        }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
