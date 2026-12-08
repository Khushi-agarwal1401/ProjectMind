"""Deterministic evidence primitives used by CLI and reports."""
from __future__ import annotations

import hashlib
import json
import os
import re
import random
import subprocess
import ast
from pathlib import Path
from typing import Any

from . import REPORT_SCHEMA_VERSION
from .explanations import explain


class ProjectMindError(RuntimeError):
    """Actionable user-facing failure."""


def clean_subprocess_env(extra: dict[str, str] | None = None, *, include_python_defaults: bool = True) -> dict[str, str]:
    """Return a minimal subprocess environment preserving OS runtime essentials without leaking secrets."""
    env: dict[str, str] = {"PATH": os.environ.get("PATH", "")}
    if include_python_defaults:
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONIOENCODING"] = "utf-8"
    if os.name == "nt":
        for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP"):
            value = os.environ.get(key)
            if value:
                env[key] = value
    if extra:
        env.update(extra)
    return env


def run(argv: list[str], cwd: Path, timeout: int = 120) -> subprocess.CompletedProcess[str]:
    env = clean_subprocess_env()
    try:
        return subprocess.run(argv, cwd=cwd, env=env, text=True, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ProjectMindError(f"Command timed out after {timeout}s; inspect projectmind debug-bundle and increase --timeout.") from exc


def changed_lines(diff: str, head_tree: Path | None = None) -> dict[str, set[int]]:
    """Return added executable head lines; optionally exclude Python docstrings."""
    result: dict[str, set[int]] = {}
    filename: str | None = None
    head_line = 0
    for line in diff.splitlines():
        if line.startswith("+++ b/"):
            filename = line[6:]
            result.setdefault(filename, set())
        elif line.startswith("+++ "):
            filename = None
        elif line.startswith("@@"):
            match = re.search(r"\+(\d+)(?:,(\d+))?", line)
            if match:
                head_line = int(match.group(1))
        elif line.startswith("+") and not line.startswith("+++"):
            if filename and line[1:].strip() and not line[1:].lstrip().startswith("#"):
                result[filename].add(head_line)
            head_line += 1
        elif line.startswith(" "):
            head_line += 1
    if head_tree is not None:
        for name, changed in result.items():
            if not name.endswith(".py"):
                continue
            path = head_tree / name
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError, SyntaxError):
                continue
            docstring_lines: set[int] = set()
            for node in ast.walk(tree):
                body = getattr(node, "body", None)
                if isinstance(body, list) and body and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
                    docstring_lines.update(range(body[0].lineno, body[0].end_lineno + 1))
            changed.difference_update(docstring_lines)
    return {name: lines for name, lines in result.items() if lines}


def classify_test(before: str, after: str) -> str:
    if after != "passed":
        return "failing_after"
    if before == "passed":
        return "non_discriminating"
    if before in {"import_error", "collection_error"}:
        return "weak_discriminating"
    return "discriminating"


def mutation_candidates(source: str, changed: set[int], limit: int = 30) -> list[dict[str, Any]]:
    """Produce deterministic source-span mutants on changed Python lines."""
    tree = ast.parse(source)
    candidates: list[dict[str, Any]] = []
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))

    def span(node: ast.AST) -> tuple[int, int]:
        start_line, end_line = node.lineno - 1, node.end_lineno - 1
        start_prefix = lines[start_line].encode("utf-8")[:node.col_offset].decode("utf-8")
        end_prefix = lines[end_line].encode("utf-8")[:node.end_col_offset].decode("utf-8")
        return offsets[start_line] + len(start_prefix), offsets[end_line] + len(end_prefix)

    def add(node: ast.AST, old: str, new: str, start: int | None = None, end: int | None = None) -> None:
        node_start, node_end = span(node)
        start = node_start if start is None else start
        end = node_end if end is None else end
        candidates.append({"line": node.lineno, "operator": old, "source": source[start:end], "mutated": new, "start": start, "end": end})
    replacements = {"==": "!=", "!=": "==", "<": ">=", ">=": "<", ">": "<=", "<=": ">",
                   "+": "-", "-": "+", "and": "or", "or": "and"}
    for node in ast.walk(tree):
        if getattr(node, "lineno", None) not in changed:
            continue
        if isinstance(node, (ast.Compare, ast.BoolOp, ast.BinOp)):
            segment = ast.get_source_segment(source, node)
            if not segment:
                continue
            if isinstance(node, ast.Compare):
                allowed = {"==", "!=", "<", ">=", ">", "<="}
            elif isinstance(node, ast.BoolOp):
                allowed = {"and" if isinstance(node.op, ast.And) else "or"}
            else:
                allowed = {"+" if isinstance(node.op, ast.Add) else "-"}
            for old, new in replacements.items():
                if old not in allowed:
                    continue
                tokens = list(re.finditer(rf"(?<!\w){re.escape(old)}(?!\w)", segment))
                for token in tokens:
                    mutated = segment[:token.start()] + new + segment[token.end():]
                    add(node, old, mutated)
        elif isinstance(node, ast.Constant) and isinstance(node.value, bool):
            segment = ast.get_source_segment(source, node)
            if segment in {"True", "False"}:
                add(node, "boolean", "False" if segment == "True" else "True")
        elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            segment = ast.get_source_segment(source, node)
            add(node, "not", ast.get_source_segment(source, node.operand) or "")
        elif isinstance(node, ast.Return) and node.value is not None:
            segment = ast.get_source_segment(source, node)
            if segment:
                add(node, "return_none", "return None")
    # Stable ordering and fixed cap make the selected set reproducible.
    candidates.sort(key=lambda item: (item["line"], item["start"], item["operator"], item["source"]))
    if len(candidates) <= limit:
        return candidates
    chooser = random.Random(1337)
    selected = set(chooser.sample(range(len(candidates)), max(0, limit)))
    return [item for index, item in enumerate(candidates) if index in selected]


def grade(coverage: float | None, kill_rate: float | None, discriminating: bool, failed: bool = False, flaky: bool = False) -> str:
    if failed:
        return "Broken"
    if flaky or coverage is None or kill_rate is None or not discriminating:
        return "Unverified"
    if coverage >= .8 and kill_rate >= .8:
        return "High"
    if coverage >= .8 and kill_rate >= .5:
        return "Medium"
    return "Low"


def grade_evidence(head_status: str, regressions: list[str], flaky: bool, coverage: float | None,
                   kill_rate: float | None, classifications: list[str], behavior: list[str] | None = None,
                   weakened_tests: bool = False) -> str:
    """Apply the same measured trust thresholds to CLI verification and demos."""
    behavior = behavior or []
    if regressions or head_status == "failed" or "broken" in behavior:
        result = "Broken"
    elif (head_status not in {"passed", "no_tests", "skipped"} or flaky or "flaky" in behavior
          or "unverified" in behavior or coverage is None or coverage < .5
          or not any(label in {"discriminating", "weak_discriminating", "non_discriminating"} for label in classifications)):
        result = "Unverified"
    elif coverage >= .8 and kill_rate is not None and kill_rate >= .8 and "discriminating" in classifications:
        result = "High"
    elif coverage >= .8 and kill_rate is not None and kill_rate >= .5 and "discriminating" in classifications:
        result = "Medium"
    else:
        result = "Low"
    if weakened_tests and result not in {"Broken", "Unverified"}:
        result = "Low"
    return result


def gate(trust_grade: str, flags: list[dict[str, Any]], contract_complete: bool, tampered: bool = False, criteria_proven: bool = True, contract_warnings: bool = False) -> tuple[str, list[str]]:
    reasons = []
    if tampered:
        reasons.append("contract or check lock was changed")
    if trust_grade == "Broken":
        reasons.append("a check failed or regression exists")
    if any(f.get("severity") == "high" for f in flags):
        reasons.append("a high-severity finding exists")
    if tampered or trust_grade == "Broken" or any(f.get("severity") == "high" for f in flags):
        return "BLOCK", reasons
    if not contract_complete:
        reasons.append("requirements not verified: no complete contract")
    if contract_complete and not criteria_proven:
        reasons.append("one or more contract criteria are not proven")
    if contract_warnings:
        reasons.append("contract completeness warnings need review")
    if trust_grade != "High":
        reasons.append(f"trust grade is {trust_grade}")
    if flags:
        reasons.append("findings need review")
    return ("PASS", []) if contract_complete and criteria_proven and not contract_warnings and trust_grade == "High" and not flags else ("REVIEW", reasons)


def report_for(diff: str = "", contract: dict[str, Any] | None = None) -> dict[str, Any]:
    changed = changed_lines(diff)
    complete = bool(contract and contract.get("why") and contract.get("criteria") and contract.get("allowed_paths"))
    trust = "Unverified"
    verdict, reasons = gate(trust, [], complete)
    return {"schema_version": REPORT_SCHEMA_VERSION, "repo": str(Path.cwd()),
            "changed_lines": {k: sorted(v) for k, v in changed.items()},
            "coverage": {"ratio": None, "changed_lines": sum(map(len, changed.values()))},
            "mutation": {"kill_rate": None, "survivors": []}, "trust_grade": trust,
            "gate": {"verdict": verdict, "reasons": reasons}, "flags": [],
            "explanations": {k: explain(k) for k in (trust, verdict)},
            "limits": ["The report builder does not execute tests itself.", "Mutation survivors may be equivalent mutants.", "Coverage is line level only."]}


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
