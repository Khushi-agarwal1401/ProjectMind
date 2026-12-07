"""Isolated base/head test execution; absent measurements remain explicitly unknown."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Any

from .engine import ProjectMindError, run


def _snapshot(repo: Path, ref: str, target: Path) -> None:
    try:
        archive = subprocess.run(["git", "archive", "--format=tar", ref], cwd=repo, capture_output=True, timeout=120, check=False)
    except subprocess.TimeoutExpired as exc:
        raise ProjectMindError(f"Creating the {ref} snapshot timed out; inspect projectmind debug-bundle.") from exc
    if archive.returncode:
        message = archive.stderr.decode("utf-8", errors="replace").strip()
        raise ProjectMindError(f"Cannot create isolated snapshot of {ref}: {message}. Choose an available commit ref.")
    with tarfile.open(fileobj=__import__("io").BytesIO(archive.stdout), mode="r:") as bundle:
        for member in bundle.getmembers():
            name = PurePosixPath(member.name)
            if name.is_absolute() or ".." in name.parts:
                raise ProjectMindError(f"Unsafe path in archived tree: {member.name}; inspect the commit contents.")
            destination = target.joinpath(*name.parts)
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                destination.parent.mkdir(parents=True, exist_ok=True)
                stream = bundle.extractfile(member)
                if stream is not None:
                    destination.write_bytes(stream.read())
                if member.mode & 0o111:
                    destination.chmod(destination.stat().st_mode | 0o111)


def _copy_changed_tests(repo: Path, head_tree: Path, base_tree: Path, base: str, head: str) -> None:
    changed = run(["git", "diff", "--name-only", "--diff-filter=AM", f"{base}...{head}", "--", "tests"], repo)
    if changed.returncode:
        return
    for item in changed.stdout.splitlines():
        source = head_tree / item
        target = base_tree / item
        if source.is_file():
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, target)


def _pytest(snapshot: Path, timeout: int) -> dict[str, Any]:
    if not (snapshot / "tests").exists():
        return {"status": "skipped", "reason": "repository has no tests directory", "cases": {}}
    junit = snapshot / ".projectmind-junit.xml"
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8", "PYTHONPATH": str(snapshot / "src") + os.pathsep + str(snapshot)}
    executable = shutil.which("pytest")
    command = ([executable, "-q", f"--junitxml={junit}", "tests"] if executable else [sys.executable, "-m", "pytest", "-q", f"--junitxml={junit}", "tests"])
    try:
        proc = subprocess.run(command, cwd=snapshot, env=env, text=True, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {"status": "timed_out", "reason": f"pytest exceeded {timeout}s", "cases": {}}
    if "No module named pytest" in proc.stderr:
        return {"status": "cannot_run", "reason": "pytest is not installed in the available Python environment; install pytest and retry", "cases": {}, "output": proc.stderr[-2000:]}
    cases: dict[str, str] = {}
    if junit.exists():
        try:
            root = ET.parse(junit).getroot()
            for case in root.iter("testcase"):
                key = f"{case.get('classname', '')}::{case.get('name', '')}"
                cases[key] = "failed" if list(case) else "passed"
        except ET.ParseError:
            pass
    status = "passed" if proc.returncode == 0 else ("no_tests" if proc.returncode == 5 else "failed")
    return {"status": status, "exit_code": proc.returncode, "cases": cases, "output": (proc.stdout + proc.stderr)[-8000:]}


def compare_tests(repo: Path, base: str, head: str, timeout: int = 120) -> dict[str, Any]:
    """Run base and head test trees in temporary, read-only-to-audit-repo copies."""
    with tempfile.TemporaryDirectory(prefix="projectmind-") as temp:
        root = Path(temp)
        before, after = root / "base", root / "head"
        before.mkdir()
        after.mkdir()
        _snapshot(repo, base, before)
        _snapshot(repo, head, after)
        _copy_changed_tests(repo, after, before, base, head)
        base_run = _pytest(before, timeout)
        head_run = _pytest(after, timeout)
        before_cases, after_cases = base_run.get("cases", {}), head_run.get("cases", {})
        classifications = {}
        for name in sorted(set(before_cases) | set(after_cases)):
            old, new = before_cases.get(name, "absent"), after_cases.get(name, "absent")
            if old == "passed" and new == "passed":
                label = "non_discriminating"
            elif old in {"failed", "absent"} and new == "passed":
                label = "discriminating" if old == "failed" else "weak_discriminating"
            elif new == "failed":
                label = "failing_after"
            else:
                label = "unclassified"
            classifications[name] = {"before": old, "after": new, "classification": label}
        regressions = sorted(name for name, values in classifications.items() if values["before"] == "passed" and values["after"] != "passed")
        return {"base": base_run, "head": head_run, "tests": classifications, "regressions": regressions}
