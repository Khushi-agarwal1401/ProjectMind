"""Evidence-backed line accounting and deterministic review prioritization."""
from __future__ import annotations

from pathlib import Path
from typing import Any


def evidence_backed(report: dict[str, Any]) -> dict[str, Any]:
    changed = report.get("changed_lines", {})
    all_lines = {(path, int(line)) for path, lines in changed.items() for line in lines}
    tests = report.get("tests", {}).get("tests", {})
    classes_by_module: dict[str, list[str]] = {}
    for name, item in tests.items():
        classes_by_module.setdefault(name.split("::", 1)[0], []).append(item.get("classification", "unknown"))
    # File-level tracing includes all tests collected from that file. Count it only
    # when every observed case in the file distinguishes base from head.
    discriminating_modules = {module for module, classes in classes_by_module.items()
                              if classes and all(status == "discriminating" for status in classes)}
    covered: set[tuple[str, int]] = set()
    by_test = report.get("tests", {}).get("coverage_by_test", {})
    for test_path, files in by_test.items():
        module = ".".join(Path(test_path).with_suffix("").parts)
        if module not in discriminating_modules:
            continue
        for item in files:
            path = item["file"]
            for line in item["lines"]:
                covered.add((path, int(line)))
    survivors = {(item.get("file"), int(item.get("line", -1)))
                 for item in report.get("mutation", {}).get("survivors", [])}
    trusted = all_lines & covered
    backed = trusted - survivors
    denominator = len(all_lines)
    needs = [{"file": path, "line": line,
              "reasons": (["not reached by a discriminating test"] if (path, line) not in covered else []) +
                         (["a mutant survived on this line"] if (path, line) in survivors else [])}
             for path, line in sorted(all_lines - backed)]
    backed_lines = [{"file": path, "line": line} for path, line in sorted(backed)]
    return {"ratio": len(backed) / denominator if denominator else None, "lines": backed_lines,
            "needs_human_eyes": needs, "total_changed_lines": denominator}


def review_queue(report: dict[str, Any], limit: int = 15) -> list[dict[str, Any]]:
    queue: list[dict[str, Any]] = []

    def add(score: int, reason: str, file: str = "", line: int = 0, evidence: Any = None) -> None:
        queue.append({"score": score, "reason": reason, "file": file, "line": line, "evidence": evidence})

    evidence = report.get("evidence_backed", {})
    needs = evidence.get("needs_human_eyes", [])
    by_file: dict[str, list[int]] = {}
    for item in needs:
        if "not reached by a discriminating test" in item.get("reasons", []):
            by_file.setdefault(item["file"], []).append(item["line"])
        if "a mutant survived on this line" in item.get("reasons", []):
            add(3, "A fault-injection mutant survived on this changed line.", item["file"], item["line"])
    for path, lines in by_file.items():
        add(3, f"Changed lines lack discriminating coverage: {', '.join(map(str, sorted(lines)))}.", path, min(lines), sorted(lines))
    for ident, item in report.get("criteria", {}).items():
        status = item.get("status") if isinstance(item, dict) else item
        if status == "unproven":
            add(4, f"Criterion {ident} has no proving check.", evidence={"criterion": ident})
        elif status == "weakly_proven":
            add(2, f"Criterion {ident} has only weak evidence.", evidence={"criterion": ident})
        elif status == "broken":
            add(6, f"Criterion {ident} fails on the head version.", evidence={"criterion": ident})
    for flag in report.get("flags", []):
        kind = flag.get("kind", "finding")
        score = 5 if flag.get("severity") == "high" else 2 if flag.get("severity") == "medium" else 1
        if kind == "behavior_changed":
            score = 5
        add(score, f"{kind}: {flag.get('explanation') or flag.get('plain_language', {}).get('meaning', 'Review the finding.')}",
            str(flag.get("file") or ""), int(flag.get("line") or 0), flag)
    for name in report.get("tests", {}).get("regressions", []):
        add(6, f"Previously passing test regressed: {name}.", evidence={"test": name})
    for finding in report.get("adversarial_findings", []):
        add(2, finding.get("summary", "Adversarial replay found a reproducible issue."), finding.get("file", ""), int(finding.get("line") or 0), finding)
    if report.get("trust_grade") == "Broken" and not report.get("tests", {}).get("regressions") and not any(
            isinstance(item, dict) and item.get("status") == "broken" for item in report.get("criteria", {}).values()):
        add(6, "Verification is Broken because a check failed on the head version.")
    notes = report.get("integrity", {}).get("notes", [])
    if any("large_change" in str(note) for note in notes):
        add(3, "Large change: more than 400 changed executable lines need review.")
    queue.sort(key=lambda item: (-item["score"], item["file"], item["line"], item["reason"]))
    return queue[:limit]

