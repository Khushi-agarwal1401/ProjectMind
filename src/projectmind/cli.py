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
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.parse import urlparse
from pathlib import Path

from . import __version__
from .contracts import completeness, dump_contract, edge_case_suggestions, load_contract, suggested_questions, write_contract
from .checks import check_lock_status, generate_checks, lock_checks
from .intelligence import analyze_impact, convention_drift, duplicate_functions, scan_repository
from .review import evidence_backed, review_queue
from .claims import analyze_claims, reliability_ledger
from .probe import adversarial_probe
from .diagnostics import create_debug_bundle, sqlite_backup
from .spreadsheet import audit_sheet
from .engine import ProjectMindError, canonical_json, changed_lines, gate, grade_evidence, report_for, run, sha256
from .explanations import CATALOG, explain
from .verification import compare_behavior_checks, compare_tests


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="projectmind", description="Measure evidence for a code change.")
    parser.add_argument("--version", action="version", version=__version__)
    subs = parser.add_subparsers(dest="command")
    doctor = subs.add_parser("doctor", help="check local verification tools")
    doctor.add_argument("--json", action="store_true")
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
    verify.add_argument("--timeout", type=int, default=120)
    verify.add_argument("--tests", nargs="*", default=None)
    verify.add_argument("--reruns", type=int, default=1)
    verify.add_argument("--max-mutants", type=int, default=30)
    verify.add_argument("--no-mutation", action="store_true")
    verify.add_argument("--agent", default="manual")
    verify.add_argument("--claims-file", default=None)
    demo = subs.add_parser("demo", help="run a deterministic offline example")
    demo.add_argument("name", choices=("weak", "strong", "drift"))
    demo.add_argument("--json", action="store_true")
    quick = subs.add_parser("quickstart", help="create a starter contract and inspect the latest diff")
    quick.add_argument("--json", action="store_true")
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
    serve = subs.add_parser("serve", help="start the local ProjectMind web API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    serve.add_argument("--database", default=".projectmind/projectmind.sqlite3")
    probe = subs.add_parser("probe", help="replay common browser input edge cases")
    probe.add_argument("url")
    probe.add_argument("--out", default=None)
    probe.add_argument("--yes", action="store_true", help="acknowledge that the probe may submit forms")
    probe.add_argument("--allow-remote", action="store_true")
    debug = subs.add_parser("debug-bundle", help="write an opt-in, redacted, source-free diagnostic bundle")
    debug.add_argument("--out", default=".projectmind/debug-bundle.zip")
    backup = subs.add_parser("backup", help="copy the local database with SQLite's backup API")
    backup.add_argument("--database", default=".projectmind/projectmind.sqlite3")
    backup.add_argument("--out", required=True)
    sheet = subs.add_parser("audit-sheet", help="audit a spreadsheet workbook")
    sheet.add_argument("file")
    sheet.add_argument("--source", default=None)
    sheet.add_argument("--out", default=None)
    ci = subs.add_parser("ci", help="verify a change and fail unless its configured gate passes")
    ci.add_argument("--base", default="HEAD~1")
    ci.add_argument("--head", default="HEAD")
    ci.add_argument("--min-grade", choices=("High", "Medium", "Low", "Unverified"), default="High")
    ci.add_argument("--timeout", type=int, default=120)
    ci.add_argument("--max-mutants", type=int, default=30)
    ci.add_argument("--no-mutation", action="store_true")
    return parser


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


def _stored_reports(root: Path) -> list[dict]:
    reports = []
    runs_dir = root / ".projectmind" / "runs"
    if runs_dir.exists():
        for path in sorted(runs_dir.rglob("report.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                data["report_path"] = str(path)
                reports.append(data)
            except (OSError, json.JSONDecodeError):
                continue
    return reports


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
                                   evidence["coverage"]["ratio"], evidence["mutation"]["kill_rate"],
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
                               evidence["coverage"]["ratio"], evidence["mutation"]["kill_rate"], classes)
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
    root = Path.cwd()
    try:
        if args.command == "doctor":
            def module_available(name):
                from importlib.util import find_spec
                try:
                    return bool(find_spec(name))
                except (ImportError, ValueError):
                    return False
            tools = {"python": sys.version.split()[0], "git": shutil.which("git"), "pytest": shutil.which("pytest"),
                     "coverage": shutil.which("coverage"), "node": shutil.which("node"), "chromium": next((shutil.which(x) for x in ("chromium", "chromium-browser", "google-chrome") if shutil.which(x)), None), "ollama": shutil.which("ollama"),
                     "fastapi": module_available("fastapi"), "playwright": module_available("playwright"),
                     "tree_sitter": module_available("tree_sitter"), "openpyxl": module_available("openpyxl"),
                     "mcp_sdk": module_available("mcp"), "stryker": shutil.which("stryker")}
            result = {"available": tools, "skipped": [f"{k}: unavailable; install {k} to enable related checks" for k, v in tools.items() if not v]}
            print(canonical_json(result), end="")
            return 0
        if args.command == "init":
            (root / ".projectmind" / "runs").mkdir(parents=True, exist_ok=True)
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
            except ImportError as exc:
                raise ProjectMindError("The local API needs FastAPI and Uvicorn. Install projectmind[web] and retry.") from exc
            uvicorn.run(create_app(root / args.database), host=args.host, port=args.port, log_level="info")
            return 0
        if args.command == "probe":
            run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
            destination = _repo_file(root, args.out, "Probe output") if args.out else root / ".projectmind" / "probes" / run_id
            result = adversarial_probe(args.url, destination / "evidence", allow_remote=args.allow_remote, acknowledged=args.yes)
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
            try:
                result = audit_sheet(_repo_file(root, args.file, "Spreadsheet"), _repo_file(root, args.source, "Source spreadsheet") if args.source else None)
            except NotImplementedError as exc:
                print(f"projectmind: {exc}", file=sys.stderr)
                return 2
            print(canonical_json(result), end="")
            return 0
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
            trusted = root / ".projectmind" / "trusted"
            if not args.yes and not trusted.exists():
                print("ProjectMind may execute this repository's tests, app and modified copies of its code. It is not a sandbox. Continue? [y/N] ", end="", file=sys.stderr, flush=True)
                if sys.stdin.readline().strip().lower() not in {"y", "yes"}:
                    print("Stopped. Run again with --yes in CI or confirm interactively.", file=sys.stderr)
                    return 2
            trusted.parent.mkdir(parents=True, exist_ok=True)
            trusted.write_text("acknowledged\n", encoding="utf-8")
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
                                  "agent": args.agent}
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
                                   test_evidence["coverage"]["ratio"], test_evidence["mutation"]["kill_rate"], classes, behavior_classes,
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
            report["gate"]["verdict"], report["gate"]["reasons"] = gate(trust, report["flags"], is_complete, tampered=check_status["tampered"], criteria_proven=criteria_proven, contract_warnings=contract_warnings)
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
            report["limits"].append("A passing test suite alone is not a verification pass; coverage and mutation evidence are missing.")
            report["evidence_backed"] = evidence_backed(report)
            report["review_queue"] = review_queue(report)
            target = root / args.out if args.out else root / ".projectmind" / "runs" / report["run_id"]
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
            (root / ".projectmind").mkdir(exist_ok=True)
            contract = {"schema_version": 1, "id": "CHG-001", "why": "Describe why this change is needed.", "criteria": [], "allowed_paths": [], "preserve": [], "out_of_scope": [], "open_questions": ["Replace this starter contract before verification."]}
            quick_contract = root / ".projectmind" / "contract.toml"
            write_contract(quick_contract, contract)
            print(canonical_json({"created": ".projectmind/contract.toml", "status": "starter only; criteria and allowed paths must be filled in"}))
            return 0
        if args.command == "demo":
            dest = root / ".projectmind" / "demos" / args.name
            result = _demo(args.name, dest)
            print(canonical_json({"demo": args.name, "trust_grade": result["trust_grade"], "gate": result["gate"],
                                  "criteria": result.get("criteria", {}), "flags": result.get("flags", []), "report": str(dest / "report.html")}))
            return 0
        _parser().print_help()
        return 0
    except (ProjectMindError, OSError) as exc:
        print(f"projectmind: {exc} Next step: run projectmind debug-bundle when available.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
