"""Command line entry point."""
from __future__ import annotations

import argparse
import html
import json
import shutil
import sys
from pathlib import Path

from . import __version__
from .engine import ProjectMindError, canonical_json, report_for, run


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="projectmind", description="Measure evidence for a code change.")
    parser.add_argument("--version", action="version", version=__version__)
    subs = parser.add_subparsers(dest="command")
    subs.add_parser("doctor", help="check local verification tools")
    init = subs.add_parser("init", help="create local ProjectMind state")
    init.add_argument("--json", action="store_true")
    verify = subs.add_parser("verify", help="report changed lines and current verification limits")
    verify.add_argument("--base", default="HEAD~1")
    verify.add_argument("--head", default="HEAD")
    verify.add_argument("--out", default=".projectmind/runs/latest")
    verify.add_argument("--json", action="store_true")
    verify.add_argument("--yes", action="store_true", help="acknowledge repository code execution")
    verify.add_argument("--no-run-app", action="store_true")
    verify.add_argument("--timeout", type=int, default=120)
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
            print(canonical_json(result))
            return 0
        if args.command == "init":
            (root / ".projectmind" / "runs").mkdir(parents=True, exist_ok=True)
            result = {"state": ".projectmind", "schema_version": 1}
            print(canonical_json(result) if args.json else "Created .projectmind local state.")
            return 0
        if args.command == "verify":
            if not args.yes:
                print("ProjectMind may execute this repository's tests, app and modified copies of its code. It is not a sandbox. Pass --yes to acknowledge this risk.", file=sys.stderr)
                return 2
            diff_proc = run(["git", "diff", "--no-ext-diff", "--unified=0", f"{args.base}...{args.head}"], root, args.timeout)
            if diff_proc.returncode:
                raise ProjectMindError(f"Cannot compare {args.base} to {args.head}: {diff_proc.stderr.strip() or 'git diff failed'}. Choose valid refs and inspect projectmind debug-bundle.")
            report = report_for(diff_proc.stdout)
            report["base"] = args.base
            report["head"] = args.head
            report["skipped_steps"] = [{"step": "tests, coverage, mutation and app checks", "reason": "not yet implemented in this build tier"}]
            report["limits"].append("This build does not execute tests; no verification pass is claimed.")
            target = root / args.out
            _write_report(target, report)
            if args.json:
                print(canonical_json(report), end="")
            else:
                print(f"{report['gate']['verdict']} · {report['trust_grade']} — no tests were run")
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
