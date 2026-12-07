"""Generic, provider-neutral adapters and bounded verification feedback loop."""
from __future__ import annotations

import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Protocol

from .engine import canonical_json


class AgentAdapter(Protocol):
    def run(self, worktree: Path, feedback: str, iteration: int) -> dict: ...


class ManualAdapter:
    def run(self, worktree: Path, feedback: str, iteration: int) -> dict:
        print(f"Manual implementation worktree: {worktree}\nIteration: {iteration}\nInstructions: {feedback or 'Implement the approved contract, then return to ProjectMind.'}")
        return {"status": "awaiting_manual_work", "returncode": None}


class CommandAdapter:
    def __init__(self, argv: list[str], timeout: int = 1800):
        if not argv or not all(isinstance(value, str) and value for value in argv):
            raise ValueError("command adapter needs a non-empty argv list")
        self.argv = argv
        self.timeout = max(1, timeout)

    def run(self, worktree: Path, feedback: str, iteration: int) -> dict:
        values = {"worktree": str(worktree), "feedback": feedback, "iteration": str(iteration)}
        argv = [next_part for part in self.argv for next_part in [part.replace("{worktree}", values["worktree"])
                .replace("{feedback}", values["feedback"]).replace("{iteration}", values["iteration"])]]
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
        try:
            result = subprocess.run(argv, cwd=worktree, env=env, capture_output=True, text=True,
                                    timeout=self.timeout, check=False)
        except subprocess.TimeoutExpired:
            return {"status": "timed_out", "returncode": None, "stdout": "", "stderr": f"adapter exceeded {self.timeout}s"}
        from .diagnostics import _scrub
        return {"status": "completed" if result.returncode == 0 else "failed", "returncode": result.returncode,
                "stdout": _scrub(result.stdout[-4000:]), "stderr": _scrub(result.stderr[-4000:])}


def feedback_for(report: dict) -> str:
    lines = ["ProjectMind verification did not pass. Fix the measured findings, then commit the changes."]
    for ident, item in sorted(report.get("criteria", {}).items()):
        if item.get("status") != "proven":
            lines.append(f"Criterion {ident}: status={item.get('status', 'unproven')}; grade={item.get('grade', 'Unverified')}.")
    for test in report.get("tests", {}).get("regressions", []):
        lines.append(f"Regression: {test}")
    for flag in report.get("flags", []):
        where = f" ({flag.get('file')}:{flag.get('line')})" if flag.get("file") else ""
        lines.append(f"Finding {flag.get('kind')} [{flag.get('severity')}]{where}: {flag.get('explanation', '')}")
    for item in report.get("review_queue", [])[:10]:
        lines.append(f"Review item score {item.get('score')}: {item.get('reason')}")
    paths = report.get("behavior_evidence_dir")
    if paths:
        lines.append(f"Evidence directory: {paths}")
    return "\n".join(lines)


def checkpoint(worktree: Path, message: str) -> str | None:
    status = subprocess.run(["git", "status", "--porcelain"], cwd=worktree, capture_output=True, text=True, check=False)
    if status.returncode or not status.stdout.strip():
        return None
    add = subprocess.run(["git", "add", "-A"], cwd=worktree, capture_output=True, text=True, check=False)
    if add.returncode:
        raise RuntimeError(f"Could not stage adapter changes: {add.stderr.strip()}")
    commit = subprocess.run(["git", "-c", "user.name=ProjectMind Loop", "-c", "user.email=projectmind@localhost",
                             "commit", "-m", message], cwd=worktree, capture_output=True, text=True, check=False)
    if commit.returncode:
        raise RuntimeError(f"Could not checkpoint adapter changes: {commit.stderr.strip()}")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=worktree, capture_output=True, text=True, check=True)
    return head.stdout.strip()


def save_loop_record(root: Path, record: dict) -> Path:
    target = root / ".projectmind" / "loops" / f"{record['loop_id']}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(canonical_json(record), encoding="utf-8")
    return target


def new_loop_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
