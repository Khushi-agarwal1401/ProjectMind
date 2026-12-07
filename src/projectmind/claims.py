"""Keyword-based agent claim comparison against measured report evidence."""
from __future__ import annotations

import re
from collections import Counter, defaultdict
from typing import Any


RULES = (
    ("tests_pass", re.compile(r"\btests?\s+(?:all\s+)?pass(?:ed|ing)?\b", re.I)),
    ("no_other_files_changed", re.compile(r"\bno\s+(?:other\s+)?files?\s+(?:were\s+)?changed\b", re.I)),
    ("fixed_behavior", re.compile(r"\bfix(?:ed|es)?\b", re.I)),
    ("all_callers_updated", re.compile(r"\ball\s+callers?\s+(?:were\s+)?updated\b", re.I)),
)


def analyze_claims(summary: str, report: dict[str, Any]) -> dict[str, Any]:
    claims = []
    for line in summary.splitlines():
        text = line.strip(" \t-*•")
        if not text:
            continue
        for category, pattern in RULES:
            if not pattern.search(text):
                continue
            status, evidence = "unverifiable", "No deterministic evidence supports this claim type."
            if category == "tests_pass":
                head = (report.get("tests") or {}).get("head", {}).get("status")
                if head == "passed":
                    status, evidence = "supported", "Recorded head test suite status is passed."
                elif head in {"failed", "no_tests"}:
                    status, evidence = "contradicted", f"Recorded head test suite status is {head}."
                else:
                    evidence = "Head tests did not produce a pass/fail measurement."
            elif category == "no_other_files_changed":
                changed = sorted(report.get("changed_files", report.get("changed_lines", {})))
                allowed = set(((report.get("contract") or {}).get("allowed_paths") or []))
                if not changed:
                    status, evidence = "supported", "The measured diff contains no executable changed lines."
                elif allowed and all(any(path == item or path.startswith(item.rstrip("/") + "/") for item in allowed) for path in changed):
                    status, evidence = "supported", f"Measured changed files are within the approved paths: {', '.join(changed)}."
                else:
                    status, evidence = "contradicted", f"Measured changed files include: {', '.join(changed)}."
            elif category == "fixed_behavior":
                criteria = report.get("criteria", {})
                match = next((ident for ident, item in criteria.items() if ident.casefold() in text.casefold() or
                              any(word.casefold() in text.casefold() for word in str(item.get("text", "")).split() if len(word) > 5)), None)
                if match and criteria[match].get("status") == "proven":
                    status, evidence = "supported", f"Criterion {match} is proven by recorded checks."
                elif match:
                    status, evidence = "contradicted", f"Criterion {match} is {criteria[match].get('status', 'unproven')}."
            claims.append({"category": category, "text": text, "status": status, "evidence": evidence})
            break
    counts = Counter(item["status"] for item in claims)
    return {"claims": claims, "counts": dict(sorted(counts.items())), "detected": len(claims)}


def reliability_ledger(reports: list[dict[str, Any]]) -> dict[str, Any]:
    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for report in reports:
        project = str(report.get("repo") or (report.get("contract") or {}).get("id") or "unknown")
        agent = str(report.get("agent") or "manual")
        groups[(project, agent)].append(report)
    rows = []
    for (project, agent), items in sorted(groups.items()):
        items.sort(key=lambda item: (item.get("created_at", ""), item.get("run_id", "")))
        claim_counts: Counter[str] = Counter()
        categories: dict[str, Counter[str]] = defaultdict(Counter)
        flags: Counter[str] = Counter()
        for item in items:
            for claim in (item.get("claims") or {}).get("claims", []):
                claim_counts[claim.get("status", "unverifiable")] += 1
                categories[claim.get("category", "unknown")][claim.get("status", "unverifiable")] += 1
            for flag in item.get("flags", []):
                flags[flag.get("kind", "unknown")] += 1
        total_claims = sum(claim_counts.values())
        backed = [item.get("evidence_backed", {}).get("ratio") for item in items]
        accountable = [item.get("accountability", {}).get("ratio") for item in items]
        rows.append({"project": project, "agent": agent, "runs": len(items),
                     "claims": {"counts": dict(sorted(claim_counts.items())),
                                "categories": {category: {"counts": dict(sorted(counts.items())),
                                                          "overclaim_rate": counts["contradicted"] / sum(counts.values()) if sum(counts.values()) else None}
                                               for category, counts in sorted(categories.items())},
                                "overclaim_rate": claim_counts["contradicted"] / total_claims if total_claims else None},
                     "flags_per_change": {"counts": dict(sorted(flags.items())),
                                          "rates": {kind: count / len(items) for kind, count in sorted(flags.items())} if items else {}},
                     "first_pass_gate": (items[0].get("gate") or {}).get("verdict"),
                     "accountability_ratios": accountable, "evidence_backed_ratios": backed,
                     "gate_trend": [(item.get("run_id"), (item.get("gate") or {}).get("verdict")) for item in items]})
    return {"projects": len({row["project"] for row in rows}), "agents": sorted({row["agent"] for row in rows}), "entries": rows}
