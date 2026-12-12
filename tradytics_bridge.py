"""Local read-only endpoint for the extension. Cannot request a feed refresh."""
from __future__ import annotations

import hmac
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
from urllib.parse import urlsplit, parse_qs

from data_utils import utc, DataError
from tradytics_shared import SharedCache, SYMBOLS


def sources(symbol):
    if symbol not in SYMBOLS:
        raise ValueError("Unsupported symbol")
    views = {
        "flow": ("flow", dict(symbol=symbol, limit=250)),
        "timeline": ("timeline", dict(symbol=symbol, interval="1m")),
        "insights": ("insights_market", {}),
    }
    if symbol == "SPX":
        views["dealer"] = ("gamma_0dte", dict(symbol="SPX", view="strikes"))
    else:
        views["dealer"] = ("exposure", dict(symbol=symbol, greek="gamma", by="strike", dte=0))
        views["darkpool"] = ("dark_levels", dict(symbol=symbol, window=5, limit=4))
    return views


def quotes(path, symbol):
    """Optional private, independently collected broker quotes. No candle proxies."""
    if not path:
        return []
    result = []
    try:
        with Path(path).open("rb") as handle:
            size = handle.seek(0, 2)
            handle.seek(max(0, size - 512000))
            if size > 512000:
                handle.readline()
            lines = handle.read(512000).splitlines()
    except OSError:
        return []
    for line in lines:
        try:
            item = json.loads(line)
            if (not isinstance(item, dict) or item.get("symbol") != symbol
                    or item.get("source") not in ("Schwab", "Webull")
                    or item.get("verified") is not True
                    or any(item.get(k) for k in ("stale", "delayed", "synthetic", "sandbox", "demo", "delay_minutes"))):
                continue
            stamp, seen = utc(item["time"]), utc(item["received_at"])
            price = float(item["price"])
            if not isinstance(item["price"], bool) and 0 < price < math.inf and stamp <= seen:
                result.append(dict(symbol=symbol, price=price, time=stamp.isoformat(), received_at=seen.isoformat()))
        except (ValueError, TypeError, DataError, KeyError, OverflowError):
            continue
    return result[-1200:]


def serve(cache, token, *, port=8767, quote_path=None):
    if len(token) < 32 or not token.isascii() or any(t.isspace() for t in token):
        raise ValueError("Use a private random bridge token of at least 32 ASCII characters")

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            url = urlsplit(self.path)
            if (self.headers.get("Host") != f"127.0.0.1:{self.server.server_port}"
                    or not hmac.compare_digest(self.headers.get("Authorization", "").encode(),
                                               ("Bearer " + token).encode())):
                return self.send_error(403)
            query = parse_qs(url.query, keep_blank_values=True)
            if (url.path != "/v1/snapshot" or url.netloc or list(query) != ["symbol"]
                    or len(query["symbol"]) != 1 or query["symbol"][0] not in SYMBOLS):
                return self.send_error(400)
            symbol = query["symbol"][0]
            try:
                data = cache.read(sources(symbol))
                body = json.dumps(dict(data, symbol=symbol, quotes=quotes(quote_path, symbol)),
                                  allow_nan=False).encode()
            except Exception:
                return self.send_error(503)
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    return ThreadingHTTPServer(("127.0.0.1", port), Handler)


if __name__ == "__main__":
    with serve(SharedCache.from_env(), os.getenv("TRADYTICS_BRIDGE_TOKEN", ""),
               quote_path=os.getenv("QD_VERIFIED_QUOTE_FILE")) as server:
        server.serve_forever()
