"""Deterministic behavior-step validation, generation and integrity locks."""
from __future__ import annotations

import hashlib
import json
import re
import shlex
from pathlib import Path
from typing import Any

from .engine import canonical_json, sha256

ACTION_STEPS = {"goto", "click", "fill", "press", "select", "reload", "back", "request", "run"}
ASSERT_STEPS = {"expect_text", "expect_visible", "expect_hidden", "expect_url", "expect_count", "expect_exit", "expect_stdout_contains", "expect_status", "expect_json", "expect_header"}
SUPPORTED_STEPS = ACTION_STEPS | ASSERT_STEPS


def normalize_step(step: str | dict[str, Any]) -> tuple[str, list[str]]:
    if isinstance(step, str):
        tokens = shlex.split(step)
        if not tokens:
            raise ValueError("empty step")
        return tokens[0].lower(), tokens[1:]
    if not isinstance(step, dict) or not isinstance(step.get("command"), str):
        raise ValueError("step table needs a command string")
    command = step["command"].lower()
    args = step.get("argv", step.get("args", []))
    if isinstance(args, str):
        args = [args]
    if not isinstance(args, list) or not all(isinstance(x, (str, int, float)) for x in args):
        raise ValueError(f"{command} step args must be a list of strings or numbers")
    for key, value in step.items():
        if key not in {"command", "args", "argv"}:
            args.append(f"{key}={value}")
    return command, [str(x) for x in args]


def validate_steps(steps: list[Any]) -> dict[str, Any]:
    errors: list[str] = []
    actions = assertions = 0
    normalized = []
    for index, raw in enumerate(steps, 1):
        try:
            command, args = normalize_step(raw)
        except ValueError as exc:
            errors.append(f"step {index}: {exc}")
            continue
        if command not in SUPPORTED_STEPS:
            errors.append(f"step {index}: unsupported command {command!r}")
            continue
        if command in ACTION_STEPS:
            actions += 1
        else:
            assertions += 1
        minimum = {"run": 1, "request": 2, "goto": 1, "click": 1, "fill": 2, "press": 2, "select": 2,
                   "expect_text": 1, "expect_visible": 1, "expect_hidden": 1, "expect_url": 1, "expect_count": 2,
                   "expect_exit": 1, "expect_stdout_contains": 1, "expect_status": 1, "expect_json": 2, "expect_header": 2}.get(command, 0)
        if len(args) < minimum:
            errors.append(f"step {index}: {command} needs at least {minimum} argument(s)")
        if command == "expect_stdout_contains" and args == [""]:
            errors.append(f"step {index}: empty output assertion is trivially true")
        if command == "expect_text" and args == [""]:
            errors.append(f"step {index}: empty text assertion is trivially true")
        normalized.append({"command": command, "args": args})
    if not actions:
        errors.append("check has no action or navigation step")
    if not assertions:
        errors.append("check has no meaningful assertion")
    return {"valid": not errors, "errors": errors, "steps": normalized}


def contract_digest(contract: dict[str, Any]) -> str:
    return sha256(canonical_json(contract).encode("utf-8"))


def generate_checks(contract: dict[str, Any], directory: Path) -> dict[str, Any]:
    digest = contract_digest(contract)
    directory.mkdir(parents=True, exist_ok=True)
    results = []
    for criterion in contract.get("criteria", []):
        ident = str(criterion.get("id", "criterion"))
        safe_id = re.sub(r"[^A-Za-z0-9_-]", "_", ident)
        steps = criterion.get("steps", [])
        validation = validate_steps(steps) if steps else {"valid": False, "errors": ["criterion has no executable steps"], "steps": []}
        if validation["valid"]:
            body = (
                "\"\"\"Generated from an approved ProjectMind contract.\"\"\"\n"
                "import unittest\nfrom projectmind.checks_runtime import execute_steps\n\n"
                f"CONTRACT_HASH = {digest!r}\nCRITERION_ID = {ident!r}\nSTEPS = {validation['steps']!r}\n"
                f"BASE_URL = {(contract.get('app') or {}).get('base_url', '')!r}\nALLOWED_ENV = {(contract.get('app') or {}).get('env', [])!r}\n\n"
                "class GeneratedBehaviorCheck(unittest.TestCase):\n"
                "    def test_behavior(self):\n"
                "        execute_steps(STEPS, BASE_URL, ALLOWED_ENV)\n\n"
                "if __name__ == '__main__':\n    unittest.main()\n"
            )
            path = directory / f"{safe_id}.py"
            path.write_text(body, encoding="utf-8")
            results.append({"criterion": ident, "valid": True, "path": str(path), "sha256": sha256(body.encode("utf-8")), "errors": []})
        else:
            results.append({"criterion": ident, "valid": False, "path": None, "sha256": None, "errors": validation["errors"]})
    return {"contract_hash": digest, "checks": results}


def lock_checks(contract: dict[str, Any], directory: Path, lock_path: Path, approved_hash: str) -> dict[str, Any]:
    digest = contract_digest(contract)
    if approved_hash != digest:
        raise ValueError("contract approval hash does not match the current contract")
    old = json.loads(lock_path.read_text(encoding="utf-8")) if lock_path.exists() else None
    hashes = {}
    for path in sorted(directory.glob("*.py")):
        hashes[path.name] = sha256(path.read_bytes())
    if old and old.get("checks") != hashes and old.get("contract_hash") == digest:
        raise ValueError("a locked check changed without a new approved contract version")
    lock = {"schema_version": 1, "contract_hash": digest, "checks": hashes,
            "previous_contract_hash": old.get("contract_hash") if old else None}
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(canonical_json(lock), encoding="utf-8")
    return lock


def check_lock_status(contract: dict[str, Any], directory: Path, lock_path: Path) -> dict[str, Any]:
    if not lock_path.exists():
        return {"locked": False, "tampered": False, "reason": "checks have not been locked"}
    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {"locked": True, "tampered": True, "reason": "lock file is unreadable"}
    actual = {path.name: sha256(path.read_bytes()) for path in sorted(directory.glob("*.py"))}
    expected_contract = contract_digest(contract)
    changed = actual != lock.get("checks") or expected_contract != lock.get("contract_hash")
    return {"locked": True, "tampered": changed, "reason": "contract or generated check hash changed" if changed else None,
            "contract_hash": expected_contract, "checks": actual}
