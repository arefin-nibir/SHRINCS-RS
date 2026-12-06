"""Minimal HTTP client for public chain APIs (stdlib only).

Public endpoints rate-limit aggressively (HTTP 429). The client is deliberately
patient: it spaces requests out, honours ``Retry-After``, and backs off
exponentially (capped at two minutes) instead of failing a multi-hour collection.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

USER_AGENT = "pqc-bench/2.0 (academic research; read-only)"
MIN_INTERVAL_S = 1.0  # spacing between requests to one public endpoint (be polite)
MAX_BACKOFF_S = 120.0
_last_request = 0.0


def _throttle() -> None:
    global _last_request
    wait = _last_request + MIN_INTERVAL_S - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    _last_request = time.monotonic()


def _retry_after(exc: Exception) -> float | None:
    headers = getattr(exc, "headers", None)
    value = headers.get("Retry-After") if headers else None
    try:
        return float(value) if value else None
    except ValueError:
        return None


def _request(req: urllib.request.Request, timeout: float, retries: int) -> bytes:
    delay = 2.0
    for attempt in range(retries + 1):
        _throttle()
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.read()
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            status = getattr(exc, "code", None)
            transient = status is None or status == 429 or status >= 500
            if attempt == retries or not transient:
                raise
            wait = min(MAX_BACKOFF_S, max(delay, _retry_after(exc) or 0.0))
            print(f"    {req.full_url}: {exc}; retry {attempt + 1}/{retries} in {wait:.0f}s", file=sys.stderr)
            time.sleep(wait)
            delay = min(MAX_BACKOFF_S, delay * 2)
    raise AssertionError("unreachable")


def get_bytes(url: str, timeout: float = 60, retries: int = 10) -> bytes:
    return _request(urllib.request.Request(url, headers={"User-Agent": USER_AGENT}), timeout, retries)


def get_text(url: str, timeout: float = 60, retries: int = 10) -> str:
    return get_bytes(url, timeout, retries).decode().strip()


def json_rpc(url: str, method: str, params: list[Any], timeout: float = 60, retries: int = 10) -> Any:
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(url, body, {"User-Agent": USER_AGENT, "Content-Type": "application/json"})
    reply = json.loads(_request(req, timeout, retries))
    if "error" in reply:
        raise RuntimeError(f"{method}: {reply['error']}")
    return reply["result"]
