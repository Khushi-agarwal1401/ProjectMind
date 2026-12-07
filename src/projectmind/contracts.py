"""Versioned TOML change contracts and deterministic completeness checks."""
from __future__ import annotations

import json
import re
import tomllib
from pathlib import Path
from typing import Any

SCHEMA_VERSION = 1
VAGUE = re.compile(r"\b(works?|properly|correctly|good|valid)\b", re.I)


def load_contract(path: Path) -> dict[str, Any]:
    try:
        content = path.read_text(encoding="utf-8")
        data = tomllib.loads(content) if path.suffix.lower() == ".toml" else json.loads(content)
    except (OSError, json.JSONDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ValueError(f"Cannot read contract {path}: {exc}. Fix the JSON and retry.") from exc
    if not isinstance(data, dict):
        raise ValueError("Contract root must be an object; replace it with a JSON object.")
    if data.get("schema_version", 0) > SCHEMA_VERSION:
        raise ValueError(f"Contract schema {data['schema_version']} is newer than supported {SCHEMA_VERSION}; upgrade ProjectMind.")
    return data


def dump_contract(contract: dict[str, Any]) -> str:
    """Serialize the supported contract subset as deterministic TOML."""
    def value(item: Any) -> str:
        if isinstance(item, str):
            return json.dumps(item, ensure_ascii=False)
        if isinstance(item, bool):
            return "true" if item else "false"
        if isinstance(item, (int, float)):
            return repr(item)
        if isinstance(item, list) and all(not isinstance(x, (dict, list)) for x in item):
            return "[" + ", ".join(value(x) for x in item) + "]"
        raise ValueError(f"Unsupported TOML contract value: {type(item).__name__}")

    lines = []
    criteria = contract.get("criteria", [])
    top = {k: v for k, v in contract.items() if k not in {"criteria", "app", "conventions"} and v is not None}
    for key, item in top.items():
        if isinstance(item, (str, bool, int, float)) or isinstance(item, list) and all(not isinstance(x, dict) for x in item):
            lines.append(f"{key} = {value(item)}")
    if not criteria:
        lines.append("criteria = []")
    for table_name in ("app", "conventions"):
        table = contract.get(table_name)
        if isinstance(table, dict):
            lines.extend(["", f"[{table_name}]"])
            for key, item in table.items():
                lines.append(f"{key} = {value(item)}")
    for criterion in criteria:
        lines.extend(["", "[[criteria]]"])
        for key, item in criterion.items():
            if key != "steps" and (isinstance(item, (str, bool, int, float)) or isinstance(item, list) and all(not isinstance(x, dict) for x in item)):
                lines.append(f"{key} = {value(item)}")
        steps = criterion.get("steps", [])
        if isinstance(steps, list) and all(not isinstance(x, dict) for x in steps):
            lines.append(f"steps = {value(steps)}")
        elif isinstance(steps, list):
            for step in steps:
                lines.extend(["", "[[criteria.steps]]"])
                for key, item in step.items():
                    lines.append(f"{key} = {value(item)}")
    return "\n".join(lines) + "\n"


def write_contract(path: Path, contract: dict[str, Any]) -> None:
    if path.suffix.lower() == ".json":
        from .engine import canonical_json
        content = canonical_json(contract)
    else:
        content = dump_contract(contract)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def completeness(contract: dict[str, Any], require_resolved_questions: bool = False) -> dict[str, Any]:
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
        message = "CC-8 open_questions are not empty"
        (errors if require_resolved_questions else warnings).append(message)
    return {"valid": not errors, "errors": errors, "warnings": warnings}


def suggested_questions(title: str, why: str, criteria: list[dict[str, Any]]) -> list[str]:
    text = " ".join([title, why, *(str(c.get("text", "")) for c in criteria)]).lower()
    catalog = {
        "cancel": ["Who can cancel?", "When does cancellation take effect?", "What happens to payments and access?", "Can cancellation be reversed?"],
        "delete": ["Who can delete this?", "Can deletion be undone?", "What related records are removed?"],
        "refund": ["Who can request a refund?", "What amount and time limits apply?", "Can a refund be reversed?"],
        "payment": ["What happens when payment is declined?", "Can the action be submitted twice?", "How are duplicate charges prevented?"],
        "subscription": ["When does a plan change take effect?", "How are renewals and proration handled?", "What happens after a failed renewal?"],
        "role": ["Which roles can perform this action?", "What does a denied action show?"],
        "permission": ["Which roles can perform this action?", "Is authorization checked on every entry point?"],
        "login": ["What happens after repeated failed attempts?", "How does a user recover access?"],
        "password": ["What password rules apply?", "How does password reset expire and behave after reuse?"],
        "email": ["How are invalid addresses handled?", "Can a user change or unsubscribe from this address?"],
        "notification": ["Can notifications be duplicated?", "How can a user mute or retry delivery?"],
        "import": ["What happens for malformed or duplicate rows?", "Are partial imports rolled back?"],
        "export": ["Which fields are included?", "How are empty exports and large files handled?"],
        "search": ["What does an empty search return?", "How are no matches shown?", "How are special characters handled?"],
        "upload": ["What file types and sizes are allowed?", "What happens after an interrupted upload?"],
        "date": ["Which timezone determines the date?", "How are daylight-saving transitions and invalid dates handled?"],
        "currency": ["Which rounding rule and minor units apply?", "How are negative and very large amounts handled?"],
        "concurrency": ["What should happen when two users update at once?", "Which update wins and how is a conflict shown?"],
    }
    return [question for key, questions in catalog.items() if key in text for question in questions]


def edge_case_suggestions() -> list[str]:
    return ["empty input", "invalid input", "boundary values", "double submit", "refresh mid-flow", "unauthorized access", "repeated action", "very long text", "unicode"]
