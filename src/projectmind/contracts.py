"""Versioned JSON change contracts and deterministic completeness checks."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
VAGUE = re.compile(r"\b(works?|properly|correctly|good|valid)\b", re.I)


def load_contract(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"Cannot read contract {path}: {exc}. Fix the JSON and retry.") from exc
    if not isinstance(data, dict):
        raise ValueError("Contract root must be an object; replace it with a JSON object.")
    if data.get("schema_version", 0) > SCHEMA_VERSION:
        raise ValueError(f"Contract schema {data['schema_version']} is newer than supported {SCHEMA_VERSION}; upgrade ProjectMind.")
    return data


def completeness(contract: dict[str, Any]) -> dict[str, Any]:
    errors: list[str] = []
    warnings: list[str] = []
    if not str(contract.get("why", "")).strip():
        errors.append("CC-1 why is empty")
    criteria = contract.get("criteria", [])
    if not criteria:
        errors.append("CC-2 no criteria")
    seen: set[str] = set()
    for item in criteria:
        if not isinstance(item, dict):
            errors.append("CC-3 criterion must be an object")
            continue
        ident, text = str(item.get("id", "")).strip(), str(item.get("text", "")).strip()
        if not ident or not text or ident in seen:
            errors.append(f"CC-3 duplicate or missing criterion id/text: {ident or '(missing)'}")
        seen.add(ident)
        if not item.get("steps") and not item.get("covers"):
            warnings.append(f"CC-9 {ident or '(missing id)'} has no steps or covering test")
        if VAGUE.search(text):
            warnings.append(f"CC-10 {ident} may not be observable: {text}")
    if not contract.get("edge") and not contract.get("error_criteria"):
        warnings.append("CC-4 no edge or error criterion")
    if not contract.get("preserve"):
        warnings.append("CC-5 preserve is empty")
    paths = contract.get("allowed_paths", [])
    if not paths:
        errors.append("CC-6 allowed_paths is empty")
    for value in paths:
        candidate = Path(str(value))
        if candidate.is_absolute() or ".." in candidate.parts:
            errors.append(f"CC-6 unsafe path: {value}")
    if not contract.get("out_of_scope"):
        warnings.append("CC-7 out_of_scope is empty")
    if contract.get("open_questions"):
        errors.append("CC-8 open_questions are not empty")
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def suggested_questions(title: str, why: str, criteria: list[dict[str, Any]]) -> list[str]:
    text = " ".join([title, why, *(str(c.get("text", "")) for c in criteria)]).lower()
    catalog = {
        "cancel": ["Who can cancel?", "When does cancellation take effect?", "What happens to payments and access?", "Can cancellation be reversed?"],
        "delete": ["Who can delete this?", "Can deletion be undone?", "What related records are removed?"],
        "payment": ["What happens when payment is declined?", "Can the action be submitted twice?"],
        "search": ["What does an empty search return?", "How are no matches shown?", "How are special characters handled?"],
        "upload": ["What file types and sizes are allowed?", "What happens after an interrupted upload?"],
    }
    return [question for key, questions in catalog.items() if key in text for question in questions]


def edge_case_suggestions() -> list[str]:
    return ["empty input", "invalid input", "boundary values", "double submit", "refresh mid-flow", "unauthorized access", "repeated action", "very long text", "unicode"]
