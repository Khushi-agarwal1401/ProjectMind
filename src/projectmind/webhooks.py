"""HMAC-SHA256 webhook signing and bounded delivery helper."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
from pathlib import Path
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


def deliver_report_events(root: Path, report: dict[str, Any]) -> dict[str, Any]:
    """Deliver configured run.completed and gate.changed events without persisting secrets."""
    config_path = root / ".projectmind" / "webhooks.json"
    if not config_path.is_file():
        return {"status": "not_configured", "deliveries": []}
    try:
        config = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {"status": "invalid_configuration", "deliveries": []}
    targets = config.get("targets", []) if isinstance(config, dict) else []
    events = ["run.completed"]
    previous = []
    runs = root / ".projectmind" / "runs"
    if runs.exists():
        for path in runs.glob("*/report.json"):
            if path.parent.name == str(report.get("run_id", "")):
                continue
            try:
                item = json.loads(path.read_text(encoding="utf-8"))
                if item.get("contract", {}).get("id") == report.get("contract", {}).get("id"):
                    previous.append(item)
            except (OSError, json.JSONDecodeError):
                continue
    if previous:
        previous.sort(key=lambda item: (item.get("created_at", ""), item.get("run_id", "")))
        if (previous[-1].get("gate") or {}).get("verdict") != (report.get("gate") or {}).get("verdict"):
            events.append("gate.changed")
    outcomes = []
    for target in targets:
        if not isinstance(target, dict):
            continue
        url, env_name = target.get("url"), target.get("secret_env")
        if not isinstance(url, str) or not isinstance(env_name, str) or not env_name.isidentifier() or not os.environ.get(env_name):
            outcomes.append({"status": "skipped", "reason": "target URL or secret environment variable is missing"})
            continue
        for event in events:
            try:
                result = deliver_webhook(url, event, {"run_id": report.get("run_id"), "gate": report.get("gate"),
                                                      "trust_grade": report.get("trust_grade"), "repo": report.get("repo")}, os.environ[env_name])
            except ValueError as exc:
                result = {"delivered": False, "event": event, "reason": str(exc)}
            outcomes.append({"url": url, **result})
    log_path = root / ".projectmind" / "webhook-deliveries.json"
    old = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else []
    old.extend({"run_id": report.get("run_id"), **item} for item in outcomes)
    log_path.write_text(json.dumps(old[-500:], sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return {"status": "complete", "deliveries": outcomes}
