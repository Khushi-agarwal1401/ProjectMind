"""Command line entry point."""
from __future__ import annotations

import argparse
import html
import json
import shutil
import sys
from pathlib import Path

from . import __version__
from .contracts import completeness, edge_case_suggestions, load_contract, suggested_questions
from .engine import ProjectMindError, canonical_json, gate, report_for, run
from .verification import compare_tests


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
    check.add_argument("--file", default=".projectmind/contract.json")
    check.add_argument("--json", action="store_true")
    suggest = csub.add_parser("suggest")
    suggest.add_argument("--file", default=".projectmind/contract.json")
    suggest.add_argument("--json", action="store_true")
    for name in ("brief", "plan"):
        command = subs.add_parser(name)
        command.add_argument("--file", default=".projectmind/contract.json")
        command.add_argument("--json", action="store_true")
    verify = subs.add_parser("verify", help="report changed lines and current verification limits")
    verify.add_argument("--base", default="HEAD~1")
    verify.add_argument("--head", default="HEAD")
    verify.add_argument("--out", default=".projectmind/runs/latest")
    verify.add_argument("--json", action="store_true")
    verify.add_argument("--yes", action="store_true", help="acknowledge repository code execution")
    verify.add_argument("--no-run-app", action="store_true")
    verify.add_argument("--timeout", type=int, default=120)
    verify.add_argument("--max-mutants", type=int, default=30)
    verify.add_argument("--no-mutation", action="store_true")
    demo = subs.add_parser("demo", help="run a deterministic offline example")
    demo.add_argument("name", choices=("weak", "strong"))
    demo.add_argument("--json", action="store_true")
    quick = subs.add_parser("quickstart", help="create a starter contract and inspect the latest diff")
    quick.add_argument("--json", action="store_true")
    return parser


def _write_report(outdir: Path, report: dict) -> None:
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "report.json").write_text(canonical_json(report), encoding="utf-8")
    body = html.escape(canonical_json(report))
    page = "<!doctype html><html lang='en'><meta charset='utf-8'><meta name='viewport' content='width=device-width'><title>ProjectMind report</title><style>body{font:16px system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#20242b;background:#fff}pre{white-space:pre-wrap;overflow-wrap:anywhere;background:#f2f4f7;padding:1rem;border-radius:8px}.badge{font-weight:700}</style><h1>ProjectMind verification</h1><p class='badge'>" + html.escape(report['trust_grade']) + " · " + html.escape(report['gate']['verdict']) + "</p><pre>" + body + "</pre></html>"
    (outdir / "report.html").write_text(page, encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    root = Path.cwd()
    try:
        if args.command == "doctor":
            tools = {"python": sys.version.split()[0], "git": shutil.which("git"), "pytest": shutil.which("pytest"),
                     "coverage": shutil.which("coverage"), "node": shutil.which("node"), "chromium": next((shutil.which(x) for x in ("chromium", "chromium-browser", "google-chrome") if shutil.which(x)), None), "ollama": shutil.which("ollama")}
            result = {"available": tools, "skipped": [f"{k}: unavailable; install {k} to enable related checks" for k, v in tools.items() if not v]}
            print(canonical_json(result), end="")
            return 0
        if args.command == "init":
            (root / ".projectmind" / "runs").mkdir(parents=True, exist_ok=True)
            result = {"state": ".projectmind", "schema_version": 1}
            print(canonical_json(result) if args.json else "Created .projectmind local state.")
            return 0
        if args.command == "contract":
            path = root / ".projectmind" / "contract.json"
            if args.contract_action == "new":
                path.parent.mkdir(parents=True, exist_ok=True)
                payload = {"schema_version": 1, "id": args.id, "title": args.title, "why": "", "actors": [], "preserve": [], "rules": [], "out_of_scope": [], "allowed_paths": [], "allowed_dependencies": [], "criteria": [], "edge": [], "error_criteria": [], "open_questions": []}
                path.write_text(canonical_json(payload), encoding="utf-8")
                message = {"created": str(path), "status": "fill why, criteria and allowed_paths before start"}
                print(canonical_json(message) if args.json else f"Created {path}; fill why, criteria and allowed_paths.")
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
        if args.command in {"brief", "plan"}:
            data = load_contract(root / args.file)
            result = {"contract": data, "completeness": completeness(data), "required_evidence": [{"criterion": c.get("id"), "evidence": "one discriminating executable check"} for c in data.get("criteria", [])], "preserve_targets": data.get("preserve", [])}
            print(canonical_json(result), end="")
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
            report = report_for(diff_proc.stdout)
            report["base"] = args.base
            report["head"] = args.head
            test_evidence = compare_tests(root, args.base, args.head, args.timeout, max_mutants=max(0, args.max_mutants), mutation=not args.no_mutation)
            report["tests"] = test_evidence
            report["coverage"] = test_evidence["coverage"]
            report["mutation"] = test_evidence["mutation"]
            classes = [item["classification"] for item in test_evidence["tests"].values()]
            has_discriminating = "discriminating" in classes
            has_any_discriminating = has_discriminating or "weak_discriminating" in classes
            ratio = test_evidence["coverage"]["ratio"]
            kill_rate = test_evidence["mutation"]["kill_rate"]
            if test_evidence["regressions"] or test_evidence["head"]["status"] == "failed":
                trust = "Broken"
            elif test_evidence["head"]["status"] != "passed" or ratio is None or ratio < .5 or not has_any_discriminating:
                trust = "Unverified"
            elif ratio >= .8 and kill_rate is not None and kill_rate >= .8 and has_discriminating:
                trust = "High"
            elif ratio >= .8 and (kill_rate is None or kill_rate >= .5):
                trust = "Medium"
            elif ratio < .8 or (kill_rate is not None and kill_rate < .5):
                trust = "Low"
            else:
                trust = "Medium"
            report["trust_grade"] = trust
            contract_info = None
            contract_path = root / ".projectmind" / "contract.json"
            if contract_path.exists():
                try:
                    contract_info = load_contract(contract_path)
                    report["contract"] = {"id": contract_info.get("id"), "completeness": completeness(contract_info)}
                except ValueError as exc:
                    report["contract"] = {"completeness": {"valid": False, "errors": [str(exc)], "warnings": []}}
            is_complete = bool(contract_info and completeness(contract_info)["valid"])
            report["gate"]["verdict"], report["gate"]["reasons"] = gate(trust, report["flags"], is_complete, tampered=False)
            from .explanations import explain
            report["explanations"][trust] = explain(trust)
            report["explanations"][report["gate"]["verdict"]] = explain(report["gate"]["verdict"])
            if test_evidence["head"]["status"] == "cannot_run":
                report["skipped_steps"] = [{"step": "pytest suite", "reason": test_evidence["head"]["reason"]}]
            report["skipped_steps"] = ([{"step": "fault injection", "reason": test_evidence["mutation"]["reason"]}] if test_evidence["mutation"]["skipped"] else []) + [
                {"step": "behavior checks and browser evidence", "reason": "behavior-check runner is not implemented"},
            ]
            report["limits"].append("A passing test suite alone is not a verification pass; coverage and mutation evidence are missing.")
            target = root / args.out
            _write_report(target, report)
            if args.json:
                print(canonical_json(report), end="")
            else:
                head_result = report["tests"]["head"]["status"]
                print(f"{report['gate']['verdict']} · {report['trust_grade']} — head tests: {head_result}; changed-line coverage: {report['coverage']['ratio']}")
                print(f"Report: {target / 'report.html'}")
            return 0
        if args.command == "quickstart":
            (root / ".projectmind").mkdir(exist_ok=True)
            contract = {"schema_version": 1, "id": "CHG-001", "why": "Describe why this change is needed.", "criteria": [], "allowed_paths": [], "preserve": [], "out_of_scope": [], "open_questions": ["Replace this starter contract before verification."]}
            (root / ".projectmind" / "contract.json").write_text(canonical_json(contract), encoding="utf-8")
            print(canonical_json({"created": ".projectmind/contract.json", "status": "starter only; criteria and allowed paths must be filled in"}))
            return 0
        if args.command == "demo":
            print(canonical_json({"demo": args.name, "status": "DESIGNED ONLY", "reason": "Tier 1 demo scenarios are not implemented; no grade is fabricated."}))
            return 2
        _parser().print_help()
        return 0
    except (ProjectMindError, OSError) as exc:
        print(f"projectmind: {exc} Next step: run projectmind debug-bundle when available.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
