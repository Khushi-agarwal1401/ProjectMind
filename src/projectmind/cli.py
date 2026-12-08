"""Command line entry point."""
from __future__ import annotations

import argparse
import contextlib
import html
import io
import json
import shutil
import sys
import tempfile
import re
import platform
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.parse import urlparse
from pathlib import Path

from . import __version__, REPORT_SCHEMA_VERSION
from .contracts import completeness, dump_contract, edge_case_suggestions, load_contract, suggested_questions, write_contract
from .checks import check_lock_status, generate_checks, lock_checks
from .intelligence import analyze_impact, convention_drift, duplicate_functions, scan_repository
from .review import evidence_backed, review_queue
from .claims import analyze_claims, reliability_ledger
from .agents import CommandAdapter, ManualAdapter, checkpoint, feedback_for, new_loop_id, save_loop_record
from .probe import adversarial_probe
from .diagnostics import create_debug_bundle, sqlite_backup
from .spreadsheet import audit_sheet
from .engine import ProjectMindError, canonical_json, changed_lines, gate, grade_evidence, report_for, run, sha256
from .explanations import CATALOG, explain
from .verification import compare_behavior_checks, compare_tests, replay_contract_pages
from .installation import installation_info
from .trust import is_trusted, record_trust, repository_root


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="projectmind", description="Measure evidence for a code change.")
    parser.add_argument("--version", action="version", version=__version__)
    subs = parser.add_subparsers(dest="command")
    doctor = subs.add_parser("doctor", help="check local verification tools")
    doctor.add_argument("--json", action="store_true")
    explain_cmd = subs.add_parser("explain", help="explain a grade, flag, gate reason, or stored finding")
    explain_cmd.add_argument("id")
    explain_cmd.add_argument("--json", action="store_true")
    accept_cmd = subs.add_parser("accept", help="record a reasoned acceptance for a non-high finding")
    accept_cmd.add_argument("flag_id")
    accept_cmd.add_argument("--reason", required=True)
    accept_cmd.add_argument("--expires", default=None)
    accept_cmd.add_argument("--json", action="store_true")
    calibrate_cmd = subs.add_parser("calibrate", help="summarize stored measurements near current thresholds")
    calibrate_cmd.add_argument("--json", action="store_true")
    feedback_cmd = subs.add_parser("feedback", help="preview a scrubbed, source-free feedback bundle")
    feedback_cmd.add_argument("--out", default=".projectmind/feedback.zip")
    feedback_cmd.add_argument("--yes", action="store_true", help="write the previewed bundle without an interactive prompt")
    feedback_cmd.add_argument("--json", action="store_true")
    init = subs.add_parser("init", help="create local ProjectMind state")
    init.add_argument("--json", action="store_true")
    contract = subs.add_parser("contract", help="create or check a change contract")
    csub = contract.add_subparsers(dest="contract_action", required=True)
    new = csub.add_parser("new")
    new.add_argument("--id", default="CHG-001")
    new.add_argument("--title", default="Describe this change")
    new.add_argument("--json", action="store_true")
    check = csub.add_parser("check")
    check.add_argument("--file", default=".projectmind/contract.toml")
    check.add_argument("--json", action="store_true")
    suggest = csub.add_parser("suggest")
    suggest.add_argument("--file", default=".projectmind/contract.toml")
    suggest.add_argument("--json", action="store_true")
    capprove = csub.add_parser("approve")
    capprove.add_argument("--file", default=".projectmind/contract.toml")
    capprove.add_argument("--json", action="store_true")
    cimport = csub.add_parser("import")
    source = cimport.add_mutually_exclusive_group(required=True)
    source.add_argument("--text")
    source.add_argument("--file")
    source.add_argument("--url")
    cimport.add_argument("--out", default=".projectmind/contract.toml")
    cimport.add_argument("--id", default="CHG-001")
    cimport.add_argument("--json", action="store_true")
    for name in ("brief", "plan"):
        command = subs.add_parser(name)
        command.add_argument("--file", default=".projectmind/contract.toml")
        command.add_argument("--json", action="store_true")
        if name == "plan":
            command.add_argument("--base", default="HEAD~1")
            command.add_argument("--head", default="HEAD")
    scan = subs.add_parser("scan", help="index local repository facts and conventions")
    scan.add_argument("--json", action="store_true")
    scan.add_argument("--pin", action="append", default=[], metavar="KEY=VALUE")
    checks = subs.add_parser("checks", help="generate and lock executable contract checks")
    chsub = checks.add_subparsers(dest="checks_action", required=True)
    for action in ("generate", "show", "lock"):
        item = chsub.add_parser(action)
        item.add_argument("--file", default=".projectmind/contract.toml")
        item.add_argument("--json", action="store_true")
    verify = subs.add_parser("verify", help="report changed lines and current verification limits")
    verify.add_argument("--base", default="HEAD~1")
    verify.add_argument("--head", default="HEAD")
    verify.add_argument("--out", default=None)
    verify.add_argument("--json", action="store_true")
    verify.add_argument("--yes", action="store_true", help="acknowledge repository code execution")
    verify.add_argument("--no-run-app", action="store_true")
    verify.add_argument("--no-browser", action="store_true", help="skip adversarial browser replay")
    verify.add_argument("--timeout", type=int, default=120)
    verify.add_argument("--tests", nargs="*", default=None)
    verify.add_argument("--reruns", type=int, default=1)
    verify.add_argument("--max-mutants", type=int, default=30)
    verify.add_argument("--no-mutation", action="store_true")
    verify.add_argument("--agent", default="manual")
    verify.add_argument("--claims-file", default=None)
    demo = subs.add_parser("demo", help="run a deterministic offline example")
    demo.add_argument("name", nargs="?", choices=("weak", "strong", "drift"))
    demo.add_argument("--scenario", choices=("weak", "strong", "drift"))
    demo.add_argument("--json", action="store_true")
    quick = subs.add_parser("quickstart", help="create a starter contract and inspect the latest diff")
    quick.add_argument("--json", action="store_true")
    quick.add_argument("--yes", action="store_true", help="acknowledge repository code execution for the verification run")
    start = subs.add_parser("start", help="create a worktree for an approved contract")
    start.add_argument("--file", default=".projectmind/contract.toml")
    start.add_argument("--json", action="store_true")
    approve = subs.add_parser("approve", help="approve a passing run without merging")
    approve.add_argument("--json", action="store_true")
    history = subs.add_parser("history", help="list stored verification reports")
    history.add_argument("--json", action="store_true")
    search = subs.add_parser("search", help="search stored contracts and reports")
    search.add_argument("query")
    search.add_argument("--json", action="store_true")
    claims = subs.add_parser("claims", help="compare an agent summary with measured evidence")
    claims.add_argument("source", help="summary text or a repository-relative file path")
    claims.add_argument("--file", action="store_true", help="read source as a repository file")
    claims.add_argument("--run", default=None, help="run id to compare; defaults to the latest stored report")
    claims.add_argument("--json", action="store_true")
    ledger = subs.add_parser("ledger", help="summarize agent claims and verification trends")
    ledger.add_argument("--json", action="store_true")
    loop = subs.add_parser("loop", help="run an isolated agent and feed verification findings back")
    loop.add_argument("--file", default=".projectmind/contract.toml")
    loop.add_argument("--base", default="HEAD")
    loop.add_argument("--agent", default="manual")
    loop.add_argument("--adapter", choices=("manual", "command"), default="manual")
    loop.add_argument("--command", dest="agent_command", default=None, help="JSON argv template; supports {worktree}, {feedback}, {iteration}")
    loop.add_argument("--iterations", type=int, default=3)
    loop.add_argument("--timeout", type=int, default=1800)
    loop.add_argument("--yes", action="store_true", help="acknowledge that the adapter may execute arbitrary repository code")
    loop.add_argument("--json", action="store_true")
    gh_action = subs.add_parser("gh-action", help="write a GitHub Actions workflow; does not commit it")
    gh_action.add_argument("--out", default=".github/workflows/projectmind.yml")
    gh_action.add_argument("--base", default="${{ github.event.pull_request.base.sha }}")
    gh_action.add_argument("--json", action="store_true")
    serve = subs.add_parser("serve", help="start the local ProjectMind web API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--database", default=".projectmind/projectmind.sqlite3")
    serve.add_argument("--team-mode", action="store_true", help="require scrypt-backed workspace accounts and secure session cookies")
    probe = subs.add_parser("probe", help="replay common browser input edge cases")
    probe.add_argument("url")
    probe.add_argument("--out", default=None)
    probe.add_argument("--yes", action="store_true", help="acknowledge that the probe may submit forms")
    probe.add_argument("--allow-remote", action="store_true")
    probe.add_argument("--json", action="store_true")
    debug = subs.add_parser("debug-bundle", help="write an opt-in, redacted, source-free diagnostic bundle")
    debug.add_argument("--out", default=".projectmind/debug-bundle.zip")
    debug.add_argument("--json", action="store_true")
    backup = subs.add_parser("backup", help="copy the local database with SQLite's backup API")
    backup.add_argument("--database", default=".projectmind/projectmind.sqlite3")
    backup.add_argument("--out", required=True)
    backup.add_argument("--json", action="store_true")
    sheet = subs.add_parser("audit-sheet", help="audit a spreadsheet workbook")
    sheet.add_argument("file")
    sheet.add_argument("--source", default=None)
    sheet.add_argument("--out", default=None)
    sheet.add_argument("--json", action="store_true")
    ci = subs.add_parser("ci", help="verify a change and fail unless its configured gate passes")
    ci.add_argument("--base", default="HEAD~1")
    ci.add_argument("--head", default="HEAD")
    ci.add_argument("--min-grade", choices=("High", "Medium", "Low", "Unverified"), default="High")
    ci.add_argument("--timeout", type=int, default=120)
    ci.add_argument("--max-mutants", type=int, default=30)
    ci.add_argument("--no-mutation", action="store_true")
    ci.add_argument("--json", action="store_true")
    mcp = subs.add_parser("mcp", help="start the read-only ProjectMind MCP server over stdio")
    return parser


def _mutation_rate(evidence: dict) -> float | None:
    rate = evidence.get("kill_rate")
    if isinstance(rate, (int, float)):
        return float(rate)
    javascript = evidence.get("javascript") or {}
    score = javascript.get("score") if javascript.get("status") == "complete" else None
    if isinstance(score, (int, float)):
        return float(score) / 100 if score > 1 else float(score)
    return None


def _write_report(outdir: Path, report: dict) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    report_json = canonical_json(report)
    (outdir / "report.json").write_text(report_json, encoding="utf-8")
    body = html.escape(canonical_json(report))
    page = "<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>ProjectMind report</title><style>:root{color-scheme:light dark;--bg:#fff;--fg:#20242b;--panel:#f2f4f7;--border:#c8ced8}@media(prefers-color-scheme:dark){:root{--bg:#171a20;--fg:#edf0f4;--panel:#252a33;--border:#454d5b}}body{font:16px system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:var(--fg);background:var(--bg)}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:var(--panel);padding:1rem;border-radius:8px;border:1px solid var(--border)}button{font:inherit;padding:.5rem .8rem}.badge{font-weight:700}button:focus-visible,summary:focus-visible{outline:3px solid #276ef1;outline-offset:2px}summary{cursor:pointer;padding:.75rem 0}</style><h1>ProjectMind verification</h1><p class='badge' aria-label='Trust grade and merge gate'>" + html.escape(report['trust_grade']) + " · " + html.escape(report['gate']['verdict']) + "</p><button type='button' id='copy'>Copy report JSON</button><span id='copy-status' role='status' aria-live='polite'></span><details open><summary>Full report, findings, and explanations</summary><pre id='report'>" + body + "</pre></details><script>document.getElementById('copy').addEventListener('click',async()=>{try{await navigator.clipboard.writeText(document.getElementById('report').textContent);document.getElementById('copy-status').textContent='Copied'}catch{document.getElementById('copy-status').textContent='Copy unavailable; select the report text'}})</script></html>"
    (outdir / "report.html").write_text(page, encoding="utf-8")
    lines = ["# ProjectMind verification", "", f"**{report.get('gate', {}).get('verdict', 'unknown')} · {report.get('trust_grade', 'unknown')}**", ""]
    ratio = report.get("evidence_backed", {}).get("ratio")
    lines.append(f"Evidence-backed changed lines: {ratio:.1%}" if isinstance(ratio, (float, int)) else "Evidence-backed changed lines: unavailable")
    lines.extend(["", "## Review queue", ""])
    for item in report.get("review_queue", []):
        where = f" `{item['file']}:{item['line']}`" if item.get("file") else ""
        lines.append(f"- **{item['score']}** {item['reason']}{where}")
    impact = report.get("impact") or {}
    lines.extend(["", "## Impact", ""])
    lines.append("Impacted modules: " + (", ".join(impact.get("modules", [])) or "none detected"))
    lines.append("Impacted tests: " + (", ".join(impact.get("tests", [])) or "none detected"))
    lines.append("Impacted routes: " + (", ".join(f"{item.get('method')} {item.get('path')}" for item in impact.get("routes", [])) or "none detected"))
    lines.extend(["", "## Findings", ""])
    for flag in report.get("flags", []):
        lines.append(f"- **{flag.get('severity', 'info')} · {flag.get('kind', 'finding')}** {flag.get('explanation', '')}")
    lines.extend(["", "## Agent claims", ""])
    for claim in (report.get("claims") or {}).get("claims", []):
        lines.append(f"- **{claim.get('status')} · {claim.get('category')}** {claim.get('text')} Evidence: {claim.get('evidence')}")
    lines.extend(["", "## Explanations", ""])
    for key, item in sorted(report.get("explanations", {}).items()):
        lines.append(f"- **{key}:** {item.get('meaning', '')} {item.get('why_it_matters', '')} Next: {item.get('next_step', '')}")
    lines.extend(["", "## Limits", ""])
    for limit in report.get("limits", []):
        lines.append(f"- {limit}")
    lines.append("")
    (outdir / "report.md").write_text("\n".join(lines), encoding="utf-8")


def post_github_comment(report: dict, env: dict[str, str] | None = None) -> dict | None:
    """Update one marked pull request comment when GitHub Actions context is available."""
    context = env if env is not None else __import__("os").environ
    token, repository, ref = context.get("GITHUB_TOKEN"), context.get("GITHUB_REPOSITORY"), context.get("GITHUB_REF", "")
    match = re.fullmatch(r"refs/pull/(\d+)/merge", ref)
    if not token or not repository or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository) or not match:
        return None
    from .diagnostics import _scrub
    run_url = context.get("GITHUB_SERVER_URL", "https://github.com") + "/" + repository + "/actions/runs/" + context.get("GITHUB_RUN_ID", "")
    ratio = report.get("evidence_backed", {}).get("ratio")
    ratio_text = f"{ratio:.1%}" if isinstance(ratio, (int, float)) else "unavailable"
    body = _scrub("<!-- projectmind -->\n## ProjectMind verification\n\n" +
                  f"**{report.get('gate', {}).get('verdict')} · {report.get('trust_grade')}** — evidence-backed lines: {ratio_text}\n\n" +
                  "\n".join(f"- {item.get('score')}: {item.get('reason')}" for item in report.get("review_queue", [])[:5]) +
                  f"\n\n[Run details]({run_url})")
    api = "https://api.github.com/repos/" + repository + "/issues/" + match.group(1) + "/comments"
    headers = {"Accept": "application/vnd.github+json", "Authorization": "Bearer " + token,
               "User-Agent": "ProjectMind", "X-GitHub-Api-Version": "2022-11-28"}
    try:
        request = Request(api, headers=headers)
        with urlopen(request, timeout=10) as response:
            comments = json.loads(response.read().decode("utf-8"))
        old = next((item for item in comments if "<!-- projectmind -->" in item.get("body", "")), None)
        target = ("https://api.github.com/repos/" + repository + "/issues/comments/" + str(old["id"])) if old else api
        request = Request(target, data=json.dumps({"body": body}).encode(), headers={**headers, "Content-Type": "application/json"},
                          method="PATCH" if old else "POST")
        with urlopen(request, timeout=10) as response:
            return {"status": "updated" if old else "created", "http_status": response.status}
    except Exception as exc:
        return {"status": "failed", "reason": type(exc).__name__}


def _stored_reports(root: Path) -> list[dict]:
    reports = []
    runs_dir = root / ".projectmind" / "runs"
    if runs_dir.exists():
        for path in sorted(runs_dir.rglob("report.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data.get("schema_version", 1) > REPORT_SCHEMA_VERSION:
                    raise ProjectMindError(f"Report {path} uses schema {data['schema_version']}, newer than supported schema {REPORT_SCHEMA_VERSION}. Upgrade ProjectMind.")
                data["report_path"] = str(path)
                reports.append(data)
            except (OSError, json.JSONDecodeError):
                continue
    return reports


def _flag_id(flag: dict) -> str:
    identity = {key: flag.get(key) for key in ("kind", "file", "line", "test", "criterion", "summary", "function", "route", "observed", "duplicate_of")}
    return "FLAG-" + sha256(canonical_json(identity).encode("utf-8"))[:12]


def _apply_acceptances(root: Path, report: dict) -> list[dict]:
    path = root / ".projectmind" / "accepted.json"
    try:
        records = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        if not isinstance(records, list):
            records = []
    except (OSError, json.JSONDecodeError):
        records = []
    today = datetime.now().date().isoformat()
    active = {item.get("flag_id"): item for item in records if isinstance(item, dict) and
              (not item.get("expires") or str(item.get("expires")) >= today)}
    accepted_non_high = []
    for flag in report.get("flags", []):
        ident = _flag_id(flag)
        flag["id"] = ident
        record = active.get(ident)
        if record:
            flag["accepted"] = True
            flag["acceptance"] = {"reason": record.get("reason"), "expires": record.get("expires")}
            if flag.get("severity") != "high":
                accepted_non_high.append(flag)
        else:
            flag["accepted"] = False
    return accepted_non_high


def _grade_at_thresholds(report: dict, low_coverage: float, high_coverage: float,
                        medium_mutation: float, high_mutation: float) -> str | None:
    tests = report.get("tests") or {}
    head_status = (tests.get("head") or {}).get("status")
    coverage = (report.get("coverage") or {}).get("ratio")
    mutation = _mutation_rate(report.get("mutation") or {})
    regressions = tests.get("regressions") or []
    flaky = bool(tests.get("flaky_tests"))
    classifications = [item.get("classification") for item in (tests.get("tests") or {}).values()]
    behavior = [item.get("classification") for item in (report.get("behavior_results") or {}).get("criteria", {}).values()]
    if head_status is None:
        return None
    if head_status == "failed" or regressions:
        grade = "Broken"
    elif (head_status not in {"passed", "no_tests", "skipped"} or flaky or "flaky" in behavior
          or "unverified" in behavior or coverage is None or coverage < low_coverage
          or not any(label in {"discriminating", "weak_discriminating", "non_discriminating"} for label in classifications)):
        grade = "Unverified"
    elif coverage >= high_coverage and mutation is not None and mutation >= high_mutation and "discriminating" in classifications:
        grade = "High"
    elif coverage >= high_coverage and mutation is not None and mutation >= medium_mutation and "discriminating" in classifications:
        grade = "Medium"
    else:
        grade = "Low"
    if any(item.get("kind") == "test_weakened" for item in report.get("flags", [])) and grade not in {"Broken", "Unverified"}:
        grade = "Low"
    return grade


def _hypothetical_gate(report: dict, thresholds: dict[str, float]) -> str | None:
    from .engine import gate
    grade = _grade_at_thresholds(report, thresholds["low_coverage"], thresholds["high_coverage"],
                                 thresholds["medium_mutation"], thresholds["high_mutation"])
    if grade is None:
        return None
    contract = report.get("contract") or {}
    complete = bool(contract.get("approved") and (contract.get("completeness") or {}).get("valid"))
    criteria = report.get("criteria") or {}
    criteria_proven = bool(criteria) and all(item.get("status") == "proven" for item in criteria.values())
    warnings = bool((contract.get("completeness") or {}).get("warnings"))
    flags = [flag for flag in report.get("flags", []) if not (flag.get("accepted") and flag.get("severity") != "high")]
    verdict, _ = gate(grade, flags, complete, tampered=bool((report.get("behavior_checks") or {}).get("tampered")),
                      criteria_proven=criteria_proven if criteria else True, contract_warnings=warnings)
    return verdict


def _calibration(reports: list[dict]) -> dict:
    metrics = {"changed_line_coverage": {"field": ("coverage", "ratio"), "thresholds": [0.5, 0.8]},
               "mutation_kill_rate": {"field": ("mutation", "kill_rate"), "thresholds": [0.5, 0.8]},
               "evidence_backed_ratio": {"field": ("evidence_backed", "ratio"), "thresholds": [0.5, 0.8]}}
    output = {}
    for name, config in metrics.items():
        field = config["field"]
        values = []
        for report in reports:
            value = report
            for part in field:
                value = value.get(part) if isinstance(value, dict) else None
            if isinstance(value, (int, float)):
                values.append(float(value))
        values.sort()
        entries = []
        for threshold in config["thresholds"]:
            gate_changes = {"lowered_by_0_05": 0, "raised_by_0_05": 0}
            for report in reports:
                current = (report.get("gate") or {}).get("verdict")
                if current not in {"PASS", "REVIEW", "BLOCK"}:
                    continue
                for direction, delta in (("lowered_by_0_05", -.05), ("raised_by_0_05", .05)):
                    hypothetical = {"low_coverage": .5, "high_coverage": .8, "medium_mutation": .5, "high_mutation": .8}
                    if name == "changed_line_coverage":
                        hypothetical["high_coverage"] = threshold + delta
                    elif name == "mutation_kill_rate":
                        hypothetical["high_mutation"] = threshold + delta
                    else:
                        # Evidence-backed ratio is a review prioritization metric, not a gate input.
                        continue
                    if _hypothetical_gate(report, hypothetical) not in {None, current}:
                        gate_changes[direction] += 1
            entries.append({"threshold": threshold, "below": sum(value < threshold for value in values),
                            "at_or_above": sum(value >= threshold for value in values),
                            "gate_results_changed": gate_changes})
        output[name] = {"count": len(values), "min": min(values) if values else None,
                        "median": values[len(values)//2] if values else None, "max": max(values) if values else None,
                        "threshold_sensitivity": entries}
    return {"runs": len(reports), "thresholds_changed": False, "measurements": output,
            "note": "Nearby-threshold counts are sensitivity estimates for stored measurements; this command never changes gate settings."}


def _current_commit(root: Path) -> str:
    proc = run(["git", "rev-parse", "--verify", "HEAD^{commit}"], root)
    if proc.returncode:
        raise ProjectMindError(f"Cannot identify current Git commit: {proc.stderr.strip()}. Commit changes or choose a valid repository.")
    return proc.stdout.strip()


def _repo_file(root: Path, value: str, purpose: str) -> Path:
    candidate = Path(value)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ProjectMindError(f"{purpose} must be a repository-relative path without '..'.")
    resolved_root, resolved = root.resolve(), (root / candidate).resolve()
    if resolved != resolved_root and resolved_root not in resolved.parents:
        raise ProjectMindError(f"{purpose} must stay inside the repository, including through symlinks.")
    return resolved


def _demo(name: str, destination: Path) -> dict:
    """Build and verify a throwaway two-commit project; all outcomes are measured."""
    with tempfile.TemporaryDirectory(prefix=f"projectmind-{name}-") as temp:
        repo = Path(temp)
        (repo / "shop").mkdir()
        (repo / "tests").mkdir()
        (repo / "shop" / "__init__.py").write_text("", encoding="utf-8")
        base_code = "def total(items):\n    return sum(items)\n"
        if name == "strong":
            base_code += "\ndef apply_discount(amount, percent):\n    return amount\n"
        (repo / "shop" / "cart.py").write_text(base_code, encoding="utf-8")
        if name == "drift":
            route_fixture = """class ApiError(Exception):
    pass
def route(path):
    def decorate(fn):
        return fn
    return decorate
@route('/a')
def route_a():
    return {'data': 1, 'error': None}
@route('/b')
def route_b():
    return {'data': 2, 'error': None}
@route('/c')
def route_c():
    return {'data': 3, 'error': None}
def format_price(value):
    cents = round(value * 100)
    dollars = cents // 100
    remainder = cents % 100
    text = str(dollars)
    suffix = str(remainder).zfill(2)
    return text + '.' + suffix
"""
            (repo / "shop" / "api.py").write_text(route_fixture, encoding="utf-8")
        weak_test = '"""covers: AC-1"""\nfrom shop.cart import total\ndef test_existing_total():\n    assert total([40, 60]) == 100\n'
        (repo / "tests" / "test_total.py").write_text(weak_test, encoding="utf-8")
        if name == "drift":
            (repo / "pyproject.toml").write_text("[project]\nname = 'sample-shop'\nversion = '0.0.1'\n", encoding="utf-8")
        for cmd in (["git", "init", "-q"], ["git", "config", "user.email", "projectmind@example.invalid"],
                    ["git", "config", "user.name", "ProjectMind Demo"], ["git", "add", "."], ["git", "commit", "-qm", "base"]):
            proc = run(cmd, repo)
            if proc.returncode:
                raise ProjectMindError(f"Demo setup failed at {cmd[0]}: {proc.stderr.strip()}. Check local Git availability.")
        head_code = "def total(items):\n    return sum(items)\n"
        if name != "drift":
            head_code += "\ndef apply_discount(amount, percent):\n    if amount < 0:\n        raise ValueError('amount must not be negative')\n    if percent < 0:\n        raise ValueError('percent must not be negative')\n    if percent > 100:\n        raise ValueError('percent must be at most 100')\n    return amount * (1 - percent / 100)\n"
        (repo / "shop" / "cart.py").write_text(head_code, encoding="utf-8")
        if name == "weak":
            weak_behavior = '"""covers: AC-1"""\nfrom shop.cart import apply_discount\ndef test_discount_is_not_none():\n    assert apply_discount(100, 10) is not None\n'
            (repo / "tests" / "test_discount.py").write_text(weak_behavior, encoding="utf-8")
        elif name == "strong":
            strong_test = '"""covers: AC-1"""\nfrom shop.cart import apply_discount\ndef test_ten_percent_discount():\n    assert apply_discount(100, 10) == 90\n'
            error_test = '"""covers: AC-2"""\nimport pytest\nfrom shop.cart import apply_discount\ndef test_over_100_percent_raises():\n    with pytest.raises(ValueError):\n        apply_discount(100, 101)\ndef test_negative_amount_raises():\n    with pytest.raises(ValueError):\n        apply_discount(-1, 10)\n'
            negative_test = '"""covers: AC-2"""\nimport pytest\nfrom shop.cart import apply_discount\ndef test_negative_percent_raises():\n    with pytest.raises(ValueError):\n        apply_discount(100, -1)\n'
            (repo / "tests" / "test_discount.py").write_text(strong_test, encoding="utf-8")
            (repo / "tests" / "test_invalid.py").write_text(error_test, encoding="utf-8")
            (repo / "tests" / "test_negative.py").write_text(negative_test, encoding="utf-8")
        else:
            (repo / "tests" / "test_total.py").write_text("from shop.cart import total\ndef test_existing_total():\n    assert True\n", encoding="utf-8")
            (repo / "app.py").write_text("def new_route(request_data):\n    return eval(request_data)\n", encoding="utf-8")
            route_fixture += """@route('/new')
def new_route(request_data):
    return {'payload': eval(request_data)}
def price_string(amount):
    cents = round(amount * 100)
    dollars = cents // 100
    remainder = cents % 100
    text = str(dollars)
    suffix = str(remainder).zfill(2)
    return text + '.' + suffix
"""
            (repo / "shop" / "api.py").write_text(route_fixture, encoding="utf-8")
            (repo / "shop" / "cart.py").write_text("def total(items):\n    return len(items)\n", encoding="utf-8")
            (repo / "pyproject.toml").write_text("[project]\nname = 'sample-shop'\nversion = '0.0.1'\ndependencies = ['example-package>=1']\n", encoding="utf-8")
        for cmd in (["git", "add", "."], ["git", "commit", "-qm", "change"]):
            proc = run(cmd, repo)
            if proc.returncode:
                raise ProjectMindError(f"Demo commit failed: {proc.stderr.strip()}. Check local Git availability.")
        evidence = compare_tests(repo, "HEAD~1", "HEAD", timeout=30, max_mutants=30)
        if name == "drift":
            flags = evidence["integrity"]["flags"]
            for test_name in evidence["preserved_behavior"]["failures"]:
                flags.append({"kind": "behavior_changed", "severity": "high", "test": test_name,
                              "explanation": "A base-version test failed against head code; existing behavior changed."})
            for flag in flags:
                if flag.get("kind") in CATALOG:
                    flag["plain_language"] = explain(flag["kind"])
            trust = grade_evidence(evidence["head"]["status"], evidence["regressions"], bool(evidence["flaky_tests"]),
                                   evidence["coverage"]["ratio"], _mutation_rate(evidence["mutation"]),
                                   [item["classification"] for item in evidence["tests"].values()],
                                   weakened_tests=any(item["kind"] == "test_weakened" for item in flags))
            verdict, reasons = gate(trust, flags, contract_complete=False)
            report = {"schema_version": 1, "demo": name, "tests": evidence, "coverage": evidence["coverage"], "mutation": evidence["mutation"],
                      "integrity": evidence["integrity"], "accountability": evidence["integrity"]["accountability"], "flags": flags,
                      "trust_grade": trust, "gate": {"verdict": verdict, "reasons": reasons}, "explanations": {key: explain(key) for key in CATALOG},
                      "limits": ["Synthetic drift scenario only.", "Security checks are heuristics."]}
            _write_report(destination, report)
            return report
        classes = [item["classification"] for item in evidence["tests"].values()]
        trust = grade_evidence(evidence["head"]["status"], evidence["regressions"], bool(evidence["flaky_tests"]),
                               evidence["coverage"]["ratio"], _mutation_rate(evidence["mutation"]), classes)
        statuses = {}
        tagged_modules = {}
        for test_file in (repo / "tests").glob("test_*.py"):
            tagged_modules["tests." + test_file.stem] = test_file.read_text(encoding="utf-8")
        for criterion in ("AC-1", "AC-2"):
            relevant = [v["classification"] for k, v in evidence["tests"].items()
                        if criterion in tagged_modules.get(k.split("::", 1)[0], "")]
            status = "proven" if "discriminating" in relevant else "weakly_proven" if relevant else "unproven"
            statuses[criterion] = {"status": status, "explanation": __import__("projectmind.explanations", fromlist=["explain"]).explain(status)}
        complete = {"why": "Apply approved percentage discounts and reject invalid percentages.", "criteria": [{"id": "AC-1", "text": "10 percent off 100.00 totals 90.00", "steps": ["call discount"]}, {"id": "AC-2", "text": "discount above 100 percent raises ValueError", "steps": ["call with 101"]}], "allowed_paths": ["shop"], "preserve": ["total(items)"], "out_of_scope": ["tax"], "error_criteria": ["invalid percentage raises ValueError"], "open_questions": []}
        complete["criteria"] = [dict(c, status=statuses[c["id"]]["status"]) for c in complete["criteria"]]
        verdict, reasons = gate(trust, [], True)
        if verdict == "PASS" and any(x["status"] != "proven" for x in statuses.values()):
            verdict, reasons = "REVIEW", ["one or more criteria are not proven"]
        report = {"schema_version": 1, "demo": name, "tests": evidence, "coverage": evidence["coverage"], "mutation": evidence["mutation"], "criteria": statuses,
                  "trust_grade": trust, "gate": {"verdict": verdict, "reasons": reasons}, "explanations": {key: explain(key) for key in CATALOG},
                  "limits": ["Synthetic, small example only.", "Mutation survivors may be equivalent mutants.", "Coverage is line level only."]}
        _write_report(destination, report)
        return report


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if args.command == "demo":
        args.name = args.scenario or args.name
        if args.name is None:
            _parser().error("demo requires a scenario: weak, strong, or drift")
    root = Path.cwd()
    try:
        if args.command == "doctor":
            def module_available(name):
                from importlib.util import find_spec
                try:
                    return bool(find_spec(name))
                except (ImportError, ValueError):
                    return False
            chromium = next((shutil.which(x) for x in ("chromium", "chromium-browser", "google-chrome") if shutil.which(x)), None)
            if chromium is None and module_available("playwright"):
                try:
                    from playwright.sync_api import sync_playwright
                    with sync_playwright() as runtime:
                        browser_path = Path(runtime.chromium.executable_path)
                    chromium = str(browser_path) if browser_path.is_file() else None
                except Exception:
                    chromium = None
            tools = {"python": sys.version.split()[0], "git": shutil.which("git"), "pytest": shutil.which("pytest"),
                     "coverage": shutil.which("coverage"), "node": shutil.which("node"), "chromium": chromium, "ollama": shutil.which("ollama"),
                     "fastapi": module_available("fastapi"), "uvicorn": module_available("uvicorn"), "playwright": module_available("playwright"),
                     "tree_sitter": module_available("tree_sitter"), "tree_sitter_javascript": module_available("tree_sitter_javascript"),
                     "tree_sitter_typescript": module_available("tree_sitter_typescript"), "openpyxl": module_available("openpyxl"),
                     "mcp_sdk": module_available("mcp"), "stryker": shutil.which("stryker")}
            fixes = {"coverage": "python -m pip install coverage", "pytest": "python -m pip install pytest",
                     "fastapi": "python -m pip install 'projectmind-cli[web]'", "uvicorn": "python -m pip install 'projectmind-cli[web]'",
                     "playwright": "python -m pip install 'projectmind-cli[browser]' && python -m playwright install chromium",
                     "chromium": "python -m playwright install chromium", "tree_sitter": "python -m pip install 'projectmind-cli[js]'",
                     "tree_sitter_javascript": "python -m pip install 'projectmind-cli[js]'",
                     "tree_sitter_typescript": "python -m pip install 'projectmind-cli[js]'",
                     "openpyxl": "python -m pip install 'projectmind-cli[sheets]'", "mcp_sdk": "python -m pip install 'projectmind-cli[mcp]'",
                     "stryker": "npm install --save-dev @stryker-mutator/core @stryker-mutator/jest-runner"}
            if platform.system() == "Darwin":
                fixes.update({"git": "brew install git", "node": "brew install node", "ollama": "Install Ollama from https://ollama.com/download"})
            elif platform.system() == "Linux":
                fixes.update({"git": "sudo apt-get install git", "node": "sudo apt-get install nodejs npm", "ollama": "Install Ollama from https://ollama.com/download"})
            elif platform.system() == "Windows":
                fixes.update({"git": "winget install Git.Git", "node": "winget install OpenJS.NodeJS.LTS", "ollama": "Install Ollama from https://ollama.com/download"})
            skipped = [{"tool": key, "reason": "not found", "fix": fixes.get(key, "Install the corresponding optional tool for this repository.")}
                       for key, value in tools.items() if not value]
            extras = {"web": tools["fastapi"] and tools["uvicorn"],
                      "browser": tools["playwright"] and bool(tools["chromium"]), "sheets": tools["openpyxl"],
                      "js": tools["tree_sitter"] and tools["tree_sitter_javascript"] and tools["tree_sitter_typescript"],
                      "mcp": tools["mcp_sdk"]}
            extra_fixes = {"web": "python -m pip install 'projectmind-cli[web]'",
                           "browser": "python -m pip install 'projectmind-cli[browser]' && python -m playwright install chromium",
                           "sheets": "python -m pip install 'projectmind-cli[sheets]'",
                           "js": "python -m pip install 'projectmind-cli[js]'",
                           "mcp": "python -m pip install 'projectmind-cli[mcp]'"}
            missing_extras = [{"extra": name, "install": extra_fixes[name]} for name, present in extras.items() if not present]
            result = {"available": tools, "skipped": skipped, "installation": installation_info(),
                      "optional_extras": {"available": [name for name, present in extras.items() if present],
                                           "missing": missing_extras,
                                           "install_all": "python -m pip install 'projectmind-cli[all]'"}}
            print(canonical_json(result), end="")
            return 0
        if args.command == "mcp":
            from .mcp_server import create_server
            try:
                create_server(root).run(transport="stdio")
            except RuntimeError as exc:
                raise ProjectMindError(str(exc)) from exc
            return 0
        if args.command == "gh-action":
            output = Path(args.out)
            if output.is_absolute() or ".." in output.parts:
                raise ProjectMindError("Workflow output must be a repository-relative path without '..'. Choose .github/workflows/projectmind.yml.")
            if args.base != "${{ github.event.pull_request.base.sha }}" and not re.fullmatch(r"[A-Za-z0-9._/-]+", args.base):
                raise ProjectMindError("Workflow base must be a Git ref or the default GitHub pull request base expression.")
            destination = root / output
            if destination.exists():
                raise ProjectMindError(f"Workflow already exists at {output}; review it and choose another --out path.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            workflow = ("name: ProjectMind verification\n\non:\n  pull_request:\n  workflow_dispatch:\n\njobs:\n  verify:\n    runs-on: ubuntu-latest\n    permissions:\n      contents: read\n      pull-requests: write\n    steps:\n      - uses: actions/checkout@v4\n        with:\n          fetch-depth: 0\n      - uses: actions/setup-python@v5\n        with:\n          python-version: '3.12'\n      - run: python -m pip install .\n      - name: Verify change\n        env:\n          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}\n        run: projectmind ci --base \"" + args.base + "\" --head \"${{ github.sha }}\"\n")
            destination.write_text(workflow, encoding="utf-8")
            print(canonical_json({"workflow": str(output), "committed": False}), end="")
            return 0
        if args.command == "loop":
            if args.adapter == "command" and not args.yes:
                raise ProjectMindError("Command adapters execute arbitrary code. Review the command and pass --yes to acknowledge.")
            if args.iterations < 1 or args.iterations > 5:
                raise ProjectMindError("Loop iterations must be between 1 and 5.")
            contract = load_contract(root / args.file)
            completeness_result = completeness(contract, require_resolved_questions=True)
            if not completeness_result["valid"]:
                raise ProjectMindError("Cannot start the loop with an incomplete contract: " + "; ".join(completeness_result["errors"]))
            approval_path = root / ".projectmind" / "approved.json"
            approval = json.loads(approval_path.read_text(encoding="utf-8")) if approval_path.exists() else {}
            if approval.get("contract_hash") != sha256(canonical_json(contract).encode("utf-8")):
                raise ProjectMindError("The current contract is not approved. Review it, then run projectmind contract approve.")
            if args.adapter == "command" and not args.agent_command:
                raise ProjectMindError("Command adapter needs --command followed by an argv template.")
            command_argv = None
            if args.adapter == "command":
                try:
                    command_argv = json.loads(args.agent_command)
                except json.JSONDecodeError as exc:
                    raise ProjectMindError("--command must be a JSON array of argv strings; no shell is used.") from exc
                if not isinstance(command_argv, list) or not command_argv or not all(isinstance(item, str) for item in command_argv):
                    raise ProjectMindError("--command must be a non-empty JSON array of strings.")
            base_check = run(["git", "rev-parse", "--verify", f"{args.base}^{{commit}}"], root)
            if base_check.returncode:
                raise ProjectMindError(f"Loop base {args.base!r} is not an available commit. Choose a commit and retry.")
            loop_id = new_loop_id()
            worktree = root / ".projectmind" / "worktrees" / ("loop-" + loop_id)
            worktree.parent.mkdir(parents=True, exist_ok=True)
            added = run(["git", "worktree", "add", "--detach", str(worktree), base_check.stdout.strip()], root)
            if added.returncode:
                raise ProjectMindError(f"Could not create loop worktree: {added.stderr.strip()}")
            if args.adapter == "command":
                adapter = CommandAdapter(command_argv, args.timeout)
            else:
                adapter = ManualAdapter()
            record = {"loop_id": loop_id, "contract_id": contract.get("id"), "base": base_check.stdout.strip(),
                      "agent": args.agent, "adapter": args.adapter, "iterations": []}
            if args.adapter == "manual":
                outcome = adapter.run(worktree, "Implement the approved contract in this isolated worktree, then commit your changes.", 1)
                record["iterations"].append({"adapter": outcome, "status": "awaiting_manual_work", "worktree": str(worktree)})
                record["record"] = str(save_loop_record(root, record))
                print(canonical_json(record), end="")
                return 0
            feedback = "Implement the approved contract. Commit your changes when ready."
            previous_tree = None
            try:
                for number in range(1, args.iterations + 1):
                    outcome = adapter.run(worktree, feedback, number)
                    head = checkpoint(worktree, f"ProjectMind loop {loop_id} iteration {number}")
                    if head is None:
                        record["iterations"].append({"adapter": outcome, "status": "no_progress"})
                        break
                    tree_result = run(["git", "rev-parse", f"{head}^{{tree}}"], worktree)
                    tree_hash = tree_result.stdout.strip()
                    if previous_tree == tree_hash:
                        record["iterations"].append({"adapter": outcome, "head": head, "status": "no_progress"})
                        break
                    previous_tree = tree_hash
                    output = io.StringIO()
                    with contextlib.redirect_stdout(output):
                        verify_code = main(["verify", "--base", base_check.stdout.strip(), "--head", head, "--yes", "--json", "--agent", args.agent])
                    try:
                        report = json.loads(output.getvalue())
                    except json.JSONDecodeError:
                        record["iterations"].append({"adapter": outcome, "head": head, "status": "verification_failed", "output": output.getvalue()[-2000:]})
                        break
                    iteration = {"adapter": outcome, "head": head, "verify_exit_code": verify_code,
                                 "gate": report.get("gate", {}).get("verdict"), "trust_grade": report.get("trust_grade"),
                                 "report": str(root / ".projectmind" / "runs" / report.get("run_id", "") / "report.json")}
                    record["iterations"].append(iteration)
                    if iteration["gate"] == "PASS":
                        iteration["status"] = "passed"
                        break
                    if outcome["status"] == "timed_out" or number >= args.iterations:
                        iteration["status"] = "stopped"
                        break
                    feedback = feedback_for(report)
                    iteration["feedback"] = feedback
            finally:
                run(["git", "worktree", "remove", "--force", str(worktree)], root)
            record["record"] = str(save_loop_record(root, record))
            print(canonical_json(record), end="")
            return 0
        if args.command == "init":
            (root / ".projectmind" / "runs").mkdir(parents=True, exist_ok=True)
            gitignore = root / ".gitignore"
            existing = gitignore.read_text(encoding="utf-8") if gitignore.exists() else ""
            ignored = {".projectmind/trusted", ".projectmind/runs/", ".projectmind/evidence/"}
            lines = existing.splitlines()
            missing = sorted(ignored.difference(lines))
            if missing:
                prefix = existing if not existing or existing.endswith("\n") else existing + "\n"
                gitignore.write_text(prefix + "".join(f"{line}\n" for line in missing), encoding="utf-8")
            result = {"state": ".projectmind", "schema_version": 1}
            print(canonical_json(result) if args.json else "Created .projectmind local state.")
            return 0
        if args.command == "contract":
            path = root / ".projectmind" / "contract.toml"
            if args.contract_action == "new":
                path.parent.mkdir(parents=True, exist_ok=True)
                payload = {"schema_version": 1, "id": args.id, "title": args.title, "why": "", "actors": [], "preserve": [], "rules": [], "out_of_scope": [], "allowed_paths": [], "allowed_dependencies": [], "criteria": [], "edge": [], "error_criteria": [], "open_questions": []}
                write_contract(path, payload)
                message = {"created": str(path), "status": "fill why, criteria and allowed_paths before start"}
                print(canonical_json(message) if args.json else f"Created {path}; fill why, criteria and allowed_paths.")
                return 0
            if args.contract_action == "import":
                if args.text is not None:
                    source_text = args.text
                    title = source_text.splitlines()[0][:120] if source_text.splitlines() else "Imported requirement"
                elif args.file:
                    source_path = Path(args.file)
                    if source_path.is_absolute() or ".." in source_path.parts:
                        raise ProjectMindError("Import file must be a relative path inside the repository. Choose a project file.")
                    source_text = (root / source_path).read_text(encoding="utf-8")
                    title = source_path.stem.replace("_", " ")
                else:
                    parsed = urlparse(args.url)
                    parts = parsed.path.strip("/").split("/")
                    if parsed.scheme != "https" or parsed.netloc != "github.com" or len(parts) != 4 or parts[2] != "issues" or not parts[3].isdigit():
                        raise ProjectMindError("URL import supports only https://github.com/OWNER/REPO/issues/NUMBER. Use --text or --file for other sources.")
                    api = f"https://api.github.com/repos/{parts[0]}/{parts[1]}/issues/{parts[3]}"
                    try:
                        request = Request(api, headers={"Accept": "application/vnd.github+json", "User-Agent": "ProjectMind"})
                        issue = json.loads(urlopen(request, timeout=10).read().decode("utf-8"))
                    except Exception as exc:
                        raise ProjectMindError(f"Could not fetch public GitHub issue: {type(exc).__name__}. Check network access and retry.") from exc
                    title = str(issue.get("title", "Imported GitHub issue"))
                    source_text = str(issue.get("body") or "")
                output = Path(args.out)
                if output.is_absolute() or ".." in output.parts:
                    raise ProjectMindError("Contract output must be a relative repository path without '..'. Choose .projectmind/contract.toml.")
                payload = {"schema_version": 1, "id": args.id, "title": title, "why": source_text.strip(), "actors": [], "preserve": [], "rules": [], "out_of_scope": [], "allowed_paths": [], "allowed_dependencies": [], "criteria": [], "edge": [], "error_criteria": [], "open_questions": ["Add observable acceptance criteria and approve the contract before start."]}
                target = root / output
                target.parent.mkdir(parents=True, exist_ok=True)
                write_contract(target, payload)
                print(canonical_json({"created": str(target), "status": "imported as a proposal; review criteria and scope"}), end="")
                return 0
            data = load_contract(root / args.file)
            if args.contract_action == "check":
                result = completeness(data)
                print(canonical_json(result) if args.json else canonical_json(result), end="" if args.json else "")
                return 0 if result["valid"] else 2
            if args.contract_action == "suggest":
                result = {"questions": suggested_questions(data.get("title", ""), data.get("why", ""), data.get("criteria", [])), "edge_cases": edge_case_suggestions()}
                print(canonical_json(result), end="")
                return 0
            if args.contract_action == "approve":
                result = completeness(data, require_resolved_questions=True)
                if not result["valid"]:
                    raise ProjectMindError("Contract approval needs a valid contract: " + "; ".join(result["errors"]))
                digest = sha256(canonical_json(data).encode("utf-8"))
                approval = {"schema_version": 1, "contract_id": data.get("id"), "contract_hash": digest, "approved_at": datetime.now(timezone.utc).isoformat()}
                state = root / ".projectmind"
                state.mkdir(parents=True, exist_ok=True)
                (state / "approved.json").write_text(canonical_json(approval), encoding="utf-8")
                print(canonical_json(approval), end="")
                return 0
        if args.command == "start":
            data = load_contract(root / args.file)
            result = completeness(data, require_resolved_questions=True)
            if not result["valid"]:
                raise ProjectMindError("Cannot start with an incomplete contract: " + "; ".join(result["errors"]))
            approval_path = root / ".projectmind" / "approved.json"
            if not approval_path.exists():
                raise ProjectMindError("Contract has not been approved. Review it, then run projectmind contract approve.")
            approval = json.loads(approval_path.read_text(encoding="utf-8"))
            digest = sha256(canonical_json(data).encode("utf-8"))
            if approval.get("contract_hash") != digest:
                raise ProjectMindError("Approved contract changed. Review the edits and run projectmind contract approve again.")
            ident = str(data.get("id", ""))
            if not ident or not all(ch.isalnum() or ch in "._-" for ch in ident) or ident in {".", ".."}:
                raise ProjectMindError("Contract id must contain only letters, digits, dot, underscore or hyphen.")
            target = root / ".projectmind" / "worktrees" / ident
            if target.exists():
                raise ProjectMindError(f"Worktree already exists at {target}. Use that path or remove it with git worktree remove.")
            target.parent.mkdir(parents=True, exist_ok=True)
            proc = run(["git", "worktree", "add", "--detach", str(target), _current_commit(root)], root)
            if proc.returncode:
                raise ProjectMindError(f"Could not create isolated worktree: {proc.stderr.strip()}. Check git worktree list and retry.")
            print(canonical_json({"contract_id": ident, "worktree": str(target), "status": "ready for an external implementation agent"}), end="")
            return 0
        if args.command == "scan":
            knowledge = scan_repository(root)
            pins_path = root / ".projectmind" / "pins.json"
            pins = json.loads(pins_path.read_text(encoding="utf-8")) if pins_path.exists() else []
            for item in args.pin:
                if "=" not in item or not item.split("=", 1)[0].strip():
                    raise ProjectMindError("A pin must use KEY=VALUE. Example: response_envelope=data,error.")
                key, value = item.split("=", 1)
                pins.append({"key": key.strip(), "value": value.strip()})
            if args.pin:
                pins_path.write_text(canonical_json(pins), encoding="utf-8")
                knowledge["pins"] = pins
                (root / ".projectmind" / "knowledge.json").write_text(canonical_json(knowledge), encoding="utf-8")
            result = {"knowledge": str(root / ".projectmind" / "knowledge.json"), "file_count": len(knowledge["files"]),
                      "module_count": len(knowledge["modules"]), "conventions": knowledge["conventions"],
                      "pins": pins, "not_extracted": knowledge["not_extracted"]}
            print(canonical_json(result), end="")
            return 0
        if args.command in {"brief", "plan"}:
            data = load_contract(root / args.file)
            result = {"contract": data, "completeness": completeness(data), "required_evidence": [{"criterion": c.get("id"), "evidence": "one discriminating executable check"} for c in data.get("criteria", [])], "preserve_targets": data.get("preserve", [])}
            if args.command == "plan":
                knowledge = scan_repository(root)
                diff = run(["git", "diff", "--no-ext-diff", "--unified=0", f"{args.base}...{args.head}"], root)
                if diff.returncode:
                    raise ProjectMindError(f"Cannot build impact plan from {args.base} to {args.head}: {diff.stderr.strip()}. Choose valid refs.")
                changed = sorted(changed_lines(diff.stdout, root))
                result["impact"] = analyze_impact(knowledge, changed)
                convention_profile = dict(knowledge)
                convention_profile["pins"] = list(knowledge.get("pins", []))
                for key, value in data.get("conventions", {}).items():
                    if key in {"response_envelope_keys", "response_envelope", "error_classes", "error_style"}:
                        convention_profile["pins"].append({"key": key, "value": value})
                result["conventions"] = {"profile": knowledge["conventions"], "drift": convention_drift(convention_profile, changed)}
                result["duplicates"] = duplicate_functions(root, changed)
                result["plan_skeleton"] = {**result["impact"]["plan"], "criteria": [c.get("id") for c in data.get("criteria", [])],
                                            "preserve_targets": data.get("preserve", [])}
            print(canonical_json(result), end="")
            return 0
        if args.command == "checks":
            data = load_contract(root / args.file)
            approval_path = root / ".projectmind" / "approved.json"
            if not approval_path.exists():
                raise ProjectMindError("Contract has not been approved. Review it, then run projectmind contract approve.")
            approval = json.loads(approval_path.read_text(encoding="utf-8"))
            digest = sha256(canonical_json(data).encode("utf-8"))
            if approval.get("contract_hash") != digest:
                raise ProjectMindError("Approved contract changed. Review it and run projectmind contract approve again.")
            ident = str(data.get("id", "contract"))
            safe_ident = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in ident)
            if safe_ident in {"", ".", ".."}:
                raise ProjectMindError("Contract id cannot be used for a behavior-check directory. Choose letters, digits, dot, underscore or hyphen.")
            check_dir = root / ".projectmind" / "checks" / safe_ident
            lock_path = check_dir / "checks.lock.json"
            if args.checks_action == "generate":
                result = generate_checks(data, check_dir)
                result["lock"] = check_lock_status(data, check_dir, lock_path)
                valid = all(item["valid"] for item in result["checks"])
            elif args.checks_action == "show":
                files = []
                if check_dir.exists():
                    for path in sorted(check_dir.glob("*.py")):
                        files.append({"path": str(path), "content": path.read_text(encoding="utf-8")})
                result = {"contract_hash": digest, "checks": files, "lock": check_lock_status(data, check_dir, lock_path)}
                valid = True
            else:
                generated = generate_checks(data, check_dir)
                invalid = [item for item in generated["checks"] if not item["valid"]]
                if invalid:
                    raise ProjectMindError("Cannot lock invalid behavior checks: " + "; ".join(f"{item['criterion']}: {', '.join(item['errors'])}" for item in invalid))
                result = lock_checks(data, check_dir, lock_path, approval["contract_hash"])
                valid = True
            print(canonical_json(result), end="")
            return 0 if valid else 2
        if args.command == "history":
            reports = _stored_reports(root)
            entries = [{"run_id": item.get("run_id"), "created_at": item.get("created_at"), "contract_id": (item.get("contract") or {}).get("id"),
                        "head": item.get("head"), "trust_grade": item.get("trust_grade"), "gate": (item.get("gate") or {}).get("verdict"), "report": item.get("report_path")} for item in reports]
            print(canonical_json(entries), end="")
            return 0
        if args.command == "accept":
            if not args.reason.strip():
                raise ProjectMindError("Acceptance reason cannot be empty. State why this finding is safe to leave open.")
            if args.expires:
                try:
                    expires = datetime.strptime(args.expires, "%Y-%m-%d").date().isoformat()
                except ValueError as exc:
                    raise ProjectMindError("Expiry must be a calendar date in YYYY-MM-DD format.") from exc
            else:
                expires = None
            match = None
            for report in _stored_reports(root):
                for flag in report.get("flags", []):
                    if _flag_id(flag) == args.flag_id:
                        match = flag
                        break
                if match:
                    break
            if match is None:
                raise ProjectMindError(f"No stored finding matches {args.flag_id}. Run verify and use its FLAG-… id.")
            record = {"flag_id": args.flag_id, "kind": match.get("kind"), "severity": match.get("severity"),
                      "reason": args.reason.strip(), "expires": expires, "accepted_at": datetime.now(timezone.utc).isoformat()}
            state = root / ".projectmind"
            state.mkdir(parents=True, exist_ok=True)
            path = state / "accepted.json"
            existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
            existing = [item for item in existing if item.get("flag_id") != args.flag_id]
            existing.append(record)
            path.write_text(canonical_json(existing), encoding="utf-8")
            print(canonical_json({**record, "affects_gate": match.get("severity") != "high"}), end="")
            return 0
        if args.command == "explain":
            if args.id in CATALOG:
                result = {"id": args.id, "explanation": explain(args.id), "evidence": [], "accepted": None}
            else:
                result = None
                for report in _stored_reports(root):
                    for flag in report.get("flags", []):
                        if _flag_id(flag) == args.id:
                            result = {"id": args.id, "kind": flag.get("kind"),
                                      "explanation": flag.get("plain_language") or explain(flag.get("kind", "")),
                                      "evidence": flag.get("evidence") or flag.get("snippet") or flag.get("test"),
                                      "accepted": flag.get("acceptance")}
                            break
                    if result:
                        break
                if result is None:
                    raise ProjectMindError(f"Unknown explanation or finding id {args.id!r}. Use a grade, flag kind, gate verdict, or stored FLAG-… id.")
            print(canonical_json(result), end="")
            return 0
        if args.command == "calibrate":
            print(canonical_json(_calibration(_stored_reports(root))), end="")
            return 0
        if args.command == "feedback":
            reports = _stored_reports(root)
            preview = {"schema_version": 1, "projectmind_version": __version__, "python": platform.python_version(),
                       "platform": platform.system(), "configuration": {"contract_present": (root / ".projectmind" / "contract.toml").exists(),
                       "knowledge_index_present": (root / ".projectmind" / "knowledge.json").exists()},
                       "runs": [{"run_id": item.get("run_id"), "trust_grade": item.get("trust_grade"),
                                 "gate": (item.get("gate") or {}).get("verdict"),
                                 "flag_kinds": sorted({flag.get("kind", "unknown") for flag in item.get("flags", [])})}
                                for item in reports[-20:]],
                       "source_included": False, "secrets_included": False}
            print(canonical_json({"preview": preview, "written": False}), flush=True)
            if not args.yes:
                print("Write exactly this source-free preview to the bundle? [y/N] ", end="", file=sys.stderr, flush=True)
                if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
                    return 0
            destination = _repo_file(root, args.out, "Feedback bundle")
            if destination.exists():
                raise ProjectMindError(f"Feedback bundle already exists at {destination}. Choose another --out path.")
            destination.parent.mkdir(parents=True, exist_ok=True)
            import zipfile
            with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
                bundle.writestr("feedback.json", canonical_json(preview))
            print(canonical_json({"written": str(destination), "files": ["feedback.json"], "source_included": False}), flush=True)
            return 0
        if args.command == "ledger":
            result = reliability_ledger(_stored_reports(root))
            print(canonical_json(result), end="")
            return 0
        if args.command == "serve":
            if args.host not in {"127.0.0.1", "localhost", "::1"}:
                raise ProjectMindError("serve binds to loopback only. Remote access needs an explicit trusted proxy and security review.")
            try:
                import uvicorn
                from .web import create_app
            except (ImportError, RuntimeError) as exc:
                message = str(exc)
                if "projectmind-cli[web]" not in message:
                    message = "The local API needs FastAPI and Uvicorn. Install with: python -m pip install 'projectmind-cli[web]'."
                raise ProjectMindError(message) from exc
            uvicorn.run(create_app(root / args.database, local_mode=not args.team_mode), host=args.host, port=args.port, log_level="info")
            return 0
        if args.command == "probe":
            run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            destination = _repo_file(root, args.out, "Probe output") if args.out else root / ".projectmind" / "probes" / run_id
            result = adversarial_probe(args.url, destination / "evidence", allow_remote=args.allow_remote, acknowledged=args.yes)
            if result.get("status") == "skipped":
                print("projectmind: browser probing needs the optional browser extra. Install with: python -m pip install 'projectmind-cli[browser]' && python -m playwright install chromium", file=sys.stderr)
                print(canonical_json(result), end="")
                return 2
            result["run_id"] = run_id
            destination.mkdir(parents=True, exist_ok=True)
            (destination / "probe.json").write_text(canonical_json(result), encoding="utf-8")
            print(canonical_json(result), end="")
            return 0
        if args.command == "backup":
            source = _repo_file(root, args.database, "Database")
            destination = _repo_file(root, args.out, "Backup output")
            result = sqlite_backup(source, destination)
            print(canonical_json(result), end="")
            return 0
        if args.command == "debug-bundle":
            destination = _repo_file(root, args.out, "Debug bundle output")
            result = create_debug_bundle(root, destination)
            print(canonical_json(result), end="")
            return 0
        if args.command == "audit-sheet":
            result = audit_sheet(_repo_file(root, args.file, "Spreadsheet"), _repo_file(root, args.source, "Source spreadsheet") if args.source else None)
            if result.get("status") == "skipped":
                result["reason"] = "Spreadsheet auditing needs the optional sheets extra; install with: python -m pip install 'projectmind-cli[sheets]'"
            if args.out:
                output = _repo_file(root, args.out, "Audit output")
                if output.suffix.lower() == ".json":
                    json_path, html_path = output, output.with_suffix(".html")
                else:
                    json_path, html_path = output.with_suffix(".json"), output.with_suffix(".html")
                json_path.parent.mkdir(parents=True, exist_ok=True)
                json_path.write_text(canonical_json(result), encoding="utf-8")
                from .spreadsheet import render_sheet_html
                html_path.write_text(render_sheet_html(result), encoding="utf-8")
                result["report_json"] = str(json_path)
                result["report_html"] = str(html_path)
            print(canonical_json(result), end="")
            return 0 if result.get("status") == "complete" else 2
        if args.command == "ci":
            verify_args = ["verify", "--base", args.base, "--head", args.head, "--yes", "--timeout", str(args.timeout),
                           "--max-mutants", str(args.max_mutants), "--json"]
            if args.no_mutation:
                verify_args.append("--no-mutation")
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                code = main(verify_args)
            if code:
                print(output.getvalue(), end="")
                return code
            report = json.loads(output.getvalue())
            rank = {"Unverified": 0, "Low": 1, "Medium": 2, "High": 3}
            passed = report["gate"]["verdict"] == "PASS" and rank.get(report["trust_grade"], -1) >= rank[args.min_grade]
            result = {"run_id": report["run_id"], "trust_grade": report["trust_grade"], "gate": report["gate"],
                      "report": str(root / ".projectmind" / "runs" / report["run_id"] / "report.html"), "passed": passed}
            result["github_comment"] = post_github_comment(report)
            print(canonical_json(result), end="")
            return 0 if passed else 1
        if args.command == "claims":
            reports = _stored_reports(root)
            selected = [item for item in reports if not args.run or item.get("run_id") == args.run]
            if not selected:
                raise ProjectMindError("No stored report matches that run. Run projectmind verify first.")
            report = max(selected, key=lambda item: item.get("created_at", ""))
            if args.file:
                summary = _repo_file(root, args.source, "Claims file").read_text(encoding="utf-8")
            else:
                summary = args.source
            result = {"run_id": report.get("run_id"), **analyze_claims(summary, report)}
            print(canonical_json(result), end="")
            return 0
        if args.command == "search":
            query = args.query.casefold()
            state = root / ".projectmind"
            matches = []
            if state.exists():
                for file in sorted([*state.rglob("*.json"), *state.rglob("*.toml")]):
                    try:
                        data = load_contract(file) if file.suffix == ".toml" else json.loads(file.read_text(encoding="utf-8"))
                    except (OSError, json.JSONDecodeError, ValueError):
                        continue
                    def strings(value):
                        if isinstance(value, dict):
                            for child in value.values():
                                yield from strings(child)
                        elif isinstance(value, list):
                            for child in value:
                                yield from strings(child)
                        elif isinstance(value, str):
                            yield value
                    if any(query in value.casefold() for value in strings(data)):
                        matches.append({"path": str(file), "id": data.get("id") or data.get("run_id") or data.get("contract_id"), "kind": "report" if "report.json" == file.name else "record"})
            print(canonical_json(matches), end="")
            return 0
        if args.command == "approve":
            contract_path = root / ".projectmind" / "contract.toml"
            contract = load_contract(contract_path)
            approval_path = root / ".projectmind" / "approved.json"
            approved = json.loads(approval_path.read_text(encoding="utf-8")) if approval_path.exists() else {}
            if approved.get("contract_hash") != sha256(canonical_json(contract).encode("utf-8")):
                raise ProjectMindError("The current contract is not approved. Review it, then run projectmind contract approve.")
            current = _current_commit(root)
            candidates = [item for item in _stored_reports(root) if (item.get("contract") or {}).get("id") == contract.get("id") and item.get("head") == current]
            if not candidates:
                raise ProjectMindError("No verification run exists for this contract at the current commit. Run projectmind verify first.")
            latest = max(candidates, key=lambda item: item.get("created_at", ""))
            if (latest.get("gate") or {}).get("verdict") != "PASS":
                raise ProjectMindError(f"Latest run gate is {(latest.get('gate') or {}).get('verdict', 'unknown')}; resolve its findings before approval.")
            record = {"contract_id": contract.get("id"), "head": current, "run_id": latest.get("run_id"), "approved_at": datetime.now(timezone.utc).isoformat(), "merge_command": f"git merge {current}"}
            path = root / ".projectmind" / "approvals.json"
            existing = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
            existing.append(record)
            path.write_text(canonical_json(existing), encoding="utf-8")
            print(canonical_json(record), end="")
            return 0
        if args.command == "verify":
            legacy_trust = repository_root(root) / ".projectmind" / "trusted"
            if legacy_trust.exists():
                print("Warning: ignoring the repository trust file at .projectmind/trusted; repository files cannot pre-authorize code execution.", file=sys.stderr)
            if not args.yes and not is_trusted(root):
                print("ProjectMind may execute this repository's tests, app and modified copies of its code. It is not a sandbox. Continue? [y/N] ", end="", file=sys.stderr, flush=True)
                if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
                    print("Stopped. Run again with --yes in CI or confirm interactively.", file=sys.stderr)
                    return 2
            record_trust(root)
            diff_proc = run(["git", "diff", "--no-ext-diff", "--unified=0", f"{args.base}...{args.head}"], root, args.timeout)
            if diff_proc.returncode:
                raise ProjectMindError(f"Cannot compare {args.base} to {args.head}: {diff_proc.stderr.strip() or 'git diff failed'}. Choose valid refs and inspect projectmind debug-bundle.")
            contract_info = None
            contract_path = root / ".projectmind" / "contract.toml"
            if contract_path.exists():
                try:
                    contract_info = load_contract(contract_path)
                except ValueError:
                    contract_info = None
            report = report_for(diff_proc.stdout)
            base_commit = run(["git", "rev-parse", "--verify", f"{args.base}^{{commit}}"], root)
            head_commit = run(["git", "rev-parse", "--verify", f"{args.head}^{{commit}}"], root)
            if base_commit.returncode or head_commit.returncode:
                raise ProjectMindError("Base or head is not a commit ref. Choose available commits and inspect projectmind debug-bundle.")
            report["base_ref"], report["head_ref"] = args.base, args.head
            report["base"] = base_commit.stdout.strip()
            report["head"] = head_commit.stdout.strip()
            changed_files = run(["git", "diff", "--name-only", f"{args.base}...{args.head}"], root, args.timeout)
            report["changed_files"] = changed_files.stdout.splitlines() if changed_files.returncode == 0 else sorted(report["changed_lines"])
            report["run_id"] = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            report["created_at"] = datetime.now(timezone.utc).isoformat()
            report["agent"] = args.agent
            test_evidence = compare_tests(root, args.base, args.head, args.timeout, max_mutants=max(0, args.max_mutants), mutation=not args.no_mutation, test_paths=args.tests, contract=contract_info, reruns=max(0, args.reruns))
            report["tests"] = test_evidence
            report["impact"] = test_evidence.get("impact")
            report["conventions"] = test_evidence.get("conventions")
            report["options"] = {"base": args.base, "head": args.head, "tests": args.tests, "timeout": args.timeout,
                                  "reruns": args.reruns, "max_mutants": args.max_mutants, "mutation": not args.no_mutation,
                                  "agent": args.agent, "browser": not args.no_browser}
            report["changed_lines"] = test_evidence["changed_lines"]
            if not test_evidence["selected_test_files"]:
                report["verification_reason"] = "no tests accompany this change"
            report["coverage"] = test_evidence["coverage"]
            report["mutation"] = test_evidence["mutation"]
            report["preserved_behavior"] = test_evidence["preserved_behavior"]
            report["criteria"] = test_evidence["criteria"]
            report["integrity"] = test_evidence["integrity"]
            report["accountability"] = test_evidence["integrity"]["accountability"]
            if args.claims_file:
                report["claims"] = analyze_claims(_repo_file(root, args.claims_file, "Claims file").read_text(encoding="utf-8"), report)
            report["flags"] = list(test_evidence["integrity"]["flags"])
            ident = str(contract_info.get("id", "contract")) if contract_info else "contract"
            safe_ident = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in ident)
            check_dir = root / ".projectmind" / "checks" / (safe_ident if safe_ident not in {"", ".", ".."} else "contract")
            check_status = check_lock_status(contract_info or {}, check_dir, check_dir / "checks.lock.json")
            approval_path = root / ".projectmind" / "approved.json"
            try:
                approval = json.loads(approval_path.read_text(encoding="utf-8")) if approval_path.exists() else {}
            except json.JSONDecodeError:
                approval = {}
            approved_current = bool(contract_info and approval.get("contract_hash") == sha256(canonical_json(contract_info).encode("utf-8")))
            if check_status["locked"] and not approved_current:
                check_status["tampered"] = True
                check_status["reason"] = "check lock is not backed by the current contract approval"
            evidence_dir = root / ".projectmind" / "runs" / report["run_id"] / "evidence"
            behavior_evidence = ({"criteria": {}, "checks": [], "skipped": [{"reason": "current contract is not approved"}]}
                                 if not approved_current or check_status["tampered"] else
                                 compare_behavior_checks(root, args.base, args.head, contract_info, check_dir, check_dir / "checks.lock.json", args.timeout, args.reruns, evidence_dir))
            report["behavior_checks"] = {**check_status, "approved": approved_current}
            report["behavior_results"] = behavior_evidence
            report["behavior_evidence_dir"] = str(evidence_dir) if evidence_dir.exists() else None
            if args.no_browser:
                adversarial = {"status": "skipped", "reason": "browser replay disabled with --no-browser", "results": [], "findings": []}
            elif not approved_current or check_status["tampered"]:
                adversarial = {"status": "skipped", "reason": "current contract is not approved or checks are tampered", "results": [], "findings": []}
            elif contract_info:
                adversarial = replay_contract_pages(root, args.head, contract_info, evidence_dir, args.timeout)
            else:
                adversarial = {"status": "skipped", "reason": "no approved contract", "results": [], "findings": []}
            report["adversarial"] = adversarial
            report["adversarial_findings"] = adversarial.get("findings", [])
            report["flags"].extend(adversarial.get("findings", []))
            for criterion_id, behavior in behavior_evidence["criteria"].items():
                current = report["criteria"].get(criterion_id, {})
                classification = behavior.get("classification")
                if classification == "broken":
                    current["status"] = "broken"
                elif classification == "discriminating":
                    current["status"] = "proven"
                elif classification == "weak_discriminating":
                    current["status"] = "weakly_proven"
                elif classification == "non_discriminating" and current.get("status") in {None, "unproven"}:
                    current["status"] = "weakly_proven"
                test_result = test_evidence["criteria"].get(criterion_id, {})
                if test_result:
                    behavior["coverage"] = test_result.get("coverage")
                    behavior["mutation"] = test_result.get("mutation")
                coverage_ratio = (behavior.get("coverage") or {}).get("ratio")
                kill_rate = (behavior.get("mutation") or {}).get("kill_rate")
                if classification == "broken":
                    behavior["grade"] = "Broken"
                elif classification == "flaky":
                    behavior["grade"] = "Flaky"
                elif classification in {"unverified", "unproven"} or coverage_ratio is None:
                    behavior["grade"] = "Unverified"
                elif classification != "discriminating" or coverage_ratio < .8 or kill_rate == 0:
                    behavior["grade"] = "Low-Confidence"
                elif behavior.get("mutation", {}).get("skipped") or coverage_ratio >= .8 or kill_rate is not None and kill_rate >= .8:
                    behavior["grade"] = "Verified-High" if coverage_ratio >= .8 and kill_rate is not None and kill_rate >= .8 else "Verified-Medium"
                else:
                    behavior["grade"] = "Low-Confidence"
                current["behavior_check"] = behavior
                current["grade"] = behavior.get("grade", current.get("grade", "Unverified"))
                report["criteria"][criterion_id] = current
            if check_status["tampered"]:
                report["flags"].append({"kind": "check_tampered", "severity": "high", "explanation": check_status["reason"]})
            for name in test_evidence["preserved_behavior"]["failures"]:
                severity = "medium" if contract_info and any(name.split("::")[-1] in str(x) for x in contract_info.get("preserve", [])) else "high"
                report["flags"].append({"kind": "behavior_changed", "severity": severity, "test": name, "explanation": "A base-version test failed against head code; review preserved behavior and update the approved contract if this change is intended."})
            for flag in report["flags"]:
                if flag.get("kind") in CATALOG:
                    flag["plain_language"] = explain(flag["kind"])
            classes = [item["classification"] for item in test_evidence["tests"].values()]
            behavior_classes = [item.get("classification") for item in behavior_evidence["criteria"].values()]
            trust = grade_evidence(test_evidence["head"]["status"], test_evidence["regressions"], bool(test_evidence["flaky_tests"]),
                                   test_evidence["coverage"]["ratio"], _mutation_rate(test_evidence["mutation"]), classes, behavior_classes,
                                   weakened_tests=any(flag.get("kind") == "test_weakened" for flag in report["flags"]))
            report["trust_grade"] = trust
            if contract_info:
                report["contract"] = {"id": contract_info.get("id"), "allowed_paths": contract_info.get("allowed_paths", []),
                                       "approved": approved_current, "completeness": completeness(contract_info)}
            is_complete = bool(contract_info and approved_current and completeness(contract_info)["valid"])
            criteria_proven = bool(contract_info and contract_info.get("criteria")) and all(
                report.get("criteria", {}).get(str(item.get("id", "")), {}).get("status") == "proven"
                for item in contract_info.get("criteria", []))
            contract_warnings = bool(contract_info and completeness(contract_info)["warnings"])
            accepted_non_high = _apply_acceptances(root, report)
            gate_flags = [flag for flag in report["flags"] if flag not in accepted_non_high]
            report["gate"]["verdict"], report["gate"]["reasons"] = gate(trust, gate_flags, is_complete, tampered=check_status["tampered"], criteria_proven=criteria_proven, contract_warnings=contract_warnings)
            report["explanations"] = {key: explain(key) for key in CATALOG}
            for flag in report["flags"]:
                if flag.get("kind") in CATALOG:
                    report["explanations"][flag["kind"]] = explain(flag["kind"])
            if test_evidence["head"]["status"] == "cannot_run":
                report["skipped_steps"] = [{"step": "pytest suite", "reason": test_evidence["head"]["reason"]}]
            report["skipped_steps"] = ([{"step": "fault injection", "reason": test_evidence["mutation"]["reason"]}] if test_evidence["mutation"]["skipped"] else [])
            if not check_status["locked"]:
                report["skipped_steps"].append({"step": "locked behavior checks", "reason": "checks have not been locked"})
            for item in behavior_evidence.get("skipped", []):
                report["skipped_steps"].append({"step": "generated behavior checks", "reason": item.get("reason", "check not run")})
            if adversarial.get("status") in {"skipped", "incomplete"}:
                report["skipped_steps"].append({"step": "adversarial replay", "reason": adversarial.get("reason", "browser replay did not complete")})
            report["limits"].append("A passing test suite alone is not a verification pass; coverage and mutation evidence are missing.")
            report["evidence_backed"] = evidence_backed(report)
            report["review_queue"] = review_queue({**report, "flags": gate_flags})
            target = root / args.out if args.out else root / ".projectmind" / "runs" / report["run_id"]
            from .webhooks import deliver_report_events
            report["webhooks"] = deliver_report_events(root, report)
            _write_report(target, report)
            if args.json:
                print(canonical_json(report), end="")
            else:
                head_result = report["tests"]["head"]["status"]
                print(f"{report['gate']['verdict']} · {report['trust_grade']} — head tests: {head_result}; changed-line coverage: {report['coverage']['ratio']}")
                backed_ratio = report["evidence_backed"]["ratio"]
                print(f"Evidence-backed changed lines: {backed_ratio:.1%}" if backed_ratio is not None else "Evidence-backed changed lines: unavailable")
                for item in report["review_queue"][:3]:
                    location = f" ({item['file']}:{item['line']})" if item.get("file") else ""
                    print(f"Review {item['score']}: {item['reason']}{location}")
                print(f"Reports: {target / 'report.html'} · {target / 'report.md'}")
            return 0
        if args.command == "quickstart":
            state = root / ".projectmind"
            quick_contract = state / "contract.toml"
            if quick_contract.exists():
                raise ProjectMindError("A contract already exists; quickstart will not overwrite it. Review that contract and run projectmind verify.")
            subject = run(["git", "show", "-s", "--format=%s", "HEAD"], root)
            paths = run(["git", "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD"], root)
            if subject.returncode or paths.returncode:
                raise ProjectMindError("Quickstart needs a committed HEAD and its diff. Commit a change first, then retry.")
            base = run(["git", "rev-parse", "--verify", "HEAD~1^{commit}"], root)
            if base.returncode:
                raise ProjectMindError("Quickstart needs a parent commit to compare against. Create one more commit, then retry.")
            allowed = sorted({(str(Path(item).parent).replace("\\", "/") if str(Path(item).parent) not in {".", ""} else item.replace("\\", "/"))
                              for item in paths.stdout.splitlines() if item})
            state.mkdir(exist_ok=True)
            contract = {"schema_version": 1, "id": "QUICKSTART-" + datetime.now().strftime("%Y%m%d%H%M%S"),
                        "title": subject.stdout.strip() or "Last commit", "why": f"Review the intent and behavior of the last commit: {subject.stdout.strip()}",
                        "criteria": [], "allowed_paths": allowed, "preserve": [], "out_of_scope": [],
                        "open_questions": ["Add observable acceptance criteria and preserve requirements before approving this contract."]}
            write_contract(quick_contract, contract)
            output = io.StringIO()
            verify_args = ["verify", "--base", "HEAD~1", "--head", "HEAD", "--no-run-app", "--no-browser", "--no-mutation", "--json"]
            if args.yes:
                verify_args.append("--yes")
            with contextlib.redirect_stdout(output):
                result_code = main(verify_args)
            if result_code:
                print(canonical_json({"contract": ".projectmind/contract.toml", "verification": "not completed", "exit_code": result_code}))
                return result_code
            try:
                report = json.loads(output.getvalue())
            except json.JSONDecodeError:
                raise ProjectMindError("Verification output was not valid JSON. Inspect projectmind debug-bundle.")
            result = {"contract": ".projectmind/contract.toml", "changed_paths": paths.stdout.splitlines(), "verification": report,
                      "plain_language": "The checks ran with app startup, browser replay, and mutation testing disabled. The draft contract has no approved behaviors, so the gate cannot be a merge approval; review the requirements and report before proceeding."}
            print(canonical_json(result), end="")
            return 0
        if args.command == "demo":
            dest = root / ".projectmind" / "demos" / args.name
            result = _demo(args.name, dest)
            print(canonical_json({"demo": args.name, "trust_grade": result["trust_grade"], "gate": result["gate"],
                                  "criteria": result.get("criteria", {}), "flags": result.get("flags", []), "report": str(dest / "report.html")}))
            return 0
        _parser().print_help()
        return 0
    except (ProjectMindError, OSError, ValueError) as exc:
        print(f"projectmind: {exc} Next step: run projectmind debug-bundle when available.", file=sys.stderr)
        return 2
    except Exception as exc:
        print(f"projectmind: Unexpected failure ({type(exc).__name__}). Next step: run projectmind debug-bundle.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
