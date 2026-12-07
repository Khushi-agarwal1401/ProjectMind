"""HMAC-SHA256 webhook signing and bounded delivery helper."""
from __future__ import annotations

import hashlib
import hmac
import json
import time
from typing import Any
from urllib.parse import urlparse
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def signature(payload: bytes, secret: str) -> str:
    if not secret:
        raise ValueError("webhook signing secret must not be empty")
    return "sha256=" + hmac.new(secret.encode("utf-8"), payload, hashlib.sha256).hexdigest()


def verify_signature(payload: bytes, supplied: str, secret: str) -> bool:
    if not supplied or not secret:
        return False
    return hmac.compare_digest(signature(payload, secret), supplied)


def deliver_webhook(url: str, event: str, payload: dict[str, Any], secret: str, *, retries: int = 3,
                    timeout: int = 5, base_delay: float = 0.25) -> dict[str, Any]:
    """POST one event and retry failures with bounded exponential backoff."""
    parsed = urlparse(url)
    if not (parsed.scheme == "https" and parsed.hostname) and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}):
        raise ValueError("webhook URL must use HTTPS or loopback HTTP")
    body = json.dumps({"event": event, "data": payload}, sort_keys=True, separators=(",", ":")).encode("utf-8")
    headers = {"Content-Type": "application/json", "X-ProjectMind-Event": event,
               "X-ProjectMind-Signature": signature(body, secret)}
    outcomes = []
    attempts = max(1, min(5, retries))
    for index in range(attempts):
        try:
            with urlopen(Request(url, data=body, headers=headers, method="POST"), timeout=timeout) as response:
                status = response.status
        except HTTPError as exc:
            status = exc.code
            error = None
        except (URLError, TimeoutError, OSError) as exc:
            status = None
            error = type(exc).__name__
        else:
            error = None
        outcomes.append({"attempt": index + 1, "status": status, "error": error})
        if status is not None and 200 <= status < 300:
            return {"delivered": True, "attempts": outcomes, "event": event}
        if index + 1 < attempts:
            time.sleep(min(5.0, base_delay * (2 ** index)))
    return {"delivered": False, "attempts": outcomes, "event": event}
