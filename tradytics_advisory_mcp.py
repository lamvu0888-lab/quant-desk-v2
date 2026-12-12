"""Explicit, standalone research lookup. Never imported by the worker or dashboards."""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import time
from datetime import datetime, timezone

MCP_URL = "https://tradytics.com/mcp"
VIEWS = {
    "market": ("get_insights", {"view": "market"}),
    "movers": ("get_insights", {"view": "movers", "limit": 20}),
    "fund": ("get_ai_fund", {"view": "book"}),
    "spx-gamma": ("get_dealer_positioning", {"view": "exposure", "symbol": "SPX",
                                            "greek": "gamma", "dte": 0, "by": "strike", "limit": 100}),
}


def _records(value):
    if isinstance(value, list):
        return value
    if isinstance(value, dict):
        columns, rows = value.get("columns"), value.get("rows")
        if isinstance(columns, list) and isinstance(rows, list) and all(isinstance(k, str) for k in columns):
            return [dict(zip(columns, row)) for row in rows[:100] if isinstance(row, list) and len(row) == len(columns)]
    return []


def _select(row, *keys):
    if not isinstance(row, dict):
        return {}
    return {k: row[k][:500] if isinstance(row[k], str) else row[k]
            for k in keys if type(row.get(k)) in (int, float, str)}


def _preview(view, result):
    # Deliberately do not pass raw tool responses to any model, log, or UI.
    if result.isError:
        raise ValueError("Tool returned an error")
    data = result.structuredContent
    if not data:
        data = json.loads(next(c.text for c in result.content if c.type == "text"))
    if isinstance(data, dict) and "data" in data:
        data = data["data"]
    if view == "movers":
        return [_select(row, "symbol", "time", "title") for row in _records(data)[:20]]
    if not isinstance(data, dict):
        raise ValueError("Expected a record")
    if view == "market":
        return _select(data, "title", "summary", "time")
    if view == "fund":
        return {"exposure": _select(data.get("exposure"), "net_delta", "gross_delta", "names"),
                "positions": [_select(row, "title", "direction", "opened_at")
                              for row in _records(data.get("positions"))[:10]]}
    return {**_select(data, "symbol", "date", "time", "spot_at", "spot", "unit", "total"),
            "levels": _select(data.get("levels"), "call_wall", "put_wall", "flip", "gamma_flip")}


async def lookup(session, view):
    """Discover consented read tools. Make at most one explicitly chosen call."""
    if view != "list" and view not in VIEWS:
        raise ValueError("Unsupported view")
    started = time.monotonic()
    await session.initialize()
    tools, cursor = set(), None
    for _ in range(5):
        page = await session.list_tools(cursor=cursor)
        tools.update(t.name for t in page.tools)
        cursor = page.nextCursor
        if not cursor:
            break
    available = [k for k, (name, _) in VIEWS.items() if name in tools]
    report = {"available_views": available, "list_truncated": bool(cursor),
              "discovery_ms": round(1000 * (time.monotonic() - started), 2)}
    if view == "list":
        return report
    if view not in available:
        raise ValueError("Tool is absent or permission was not granted")
    name, arguments = VIEWS[view]
    start = time.monotonic()
    response = await session.call_tool(name, arguments=dict(arguments))
    return {**report, "view": view, "received_at": datetime.now(timezone.utc).isoformat(),
            "tool_ms": round(1000 * (time.monotonic() - start), 2), "preview": _preview(view, response)}


async def _run(view, token):
    import httpx
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    async with httpx.AsyncClient(headers={"Authorization": "Bearer " + token},
                                follow_redirects=False, trust_env=False, timeout=8) as client:
        async with streamable_http_client(MCP_URL, http_client=client) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                return await lookup(session, view)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("view", choices=["list", *VIEWS])
    parser.add_argument("--online", action="store_true", help="Use the Tradytics OAuth session and shared allowance")
    args = parser.parse_args()
    if not args.online:
        parser.error("Remote access is off. Use --online only in a private authorized environment.")
    token = os.getenv("TRADYTICS_MCP_ACCESS_TOKEN", "").strip()
    if not token:
        parser.error("Missing a dedicated Tradytics MCP OAuth access token.")
    try:
        result = asyncio.run(asyncio.wait_for(_run(args.view, token), timeout=20))
        encoded = json.dumps(result, indent=2, allow_nan=False)
        if token in encoded:
            raise ValueError("Unexpected result")
    except Exception:
        parser.exit(1, "MCP preview unavailable. Check optional SDK, OAuth scopes, quota and connectivity.\n")
    print(encoded)


if __name__ == "__main__":
    main()
