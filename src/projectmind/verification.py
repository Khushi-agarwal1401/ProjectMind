"""Isolated base/head test execution; absent measurements remain explicitly unknown."""
from __future__ import annotations

import os
import json
import shutil
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Any

from .engine import ProjectMindError, changed_lines, mutation_candidates, run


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


def _pytest(snapshot: Path, timeout: int, trace: bool = True) -> dict[str, Any]:
    if not (snapshot / "tests").exists():
        return {"status": "skipped", "reason": "repository has no tests directory", "cases": {}}
    junit = snapshot / ".projectmind-junit.xml"
    trace_dir = snapshot.parent / f".trace-{snapshot.name}"
    coverage_path = trace_dir / "coverage.json"
    if trace:
        trace_dir.mkdir(parents=True, exist_ok=True)
        sitecustomize = '''import atexit, json, os, sys\nroot=os.path.realpath(os.environ.get("PROJECTMIND_TRACE_ROOT", ""))\noutput=os.environ.get("PROJECTMIND_TRACE_FILE")\nhits={}\ndef trace(frame,event,arg):\n    path=frame.f_code.co_filename\n    if path == root or path.startswith(root + os.sep):\n        if event == "line": hits.setdefault(os.path.realpath(path), set()).add(frame.f_lineno)\n        return trace\n    return None\ndef save():\n    if output:\n        with open(output,"w",encoding="utf-8") as f: json.dump({k:sorted(v) for k,v in hits.items()},f)\nsys.settrace(trace)\natexit.register(save)\n'''
        (trace_dir / "sitecustomize.py").write_text(sitecustomize, encoding="utf-8")
    path_prefix = (str(trace_dir) + os.pathsep) if trace else ""
    env = {"PATH": os.environ.get("PATH", ""), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8",
           "PYTHONPATH": path_prefix + str(snapshot / "src") + os.pathsep + str(snapshot)}
    if trace:
        env.update({"PROJECTMIND_TRACE_ROOT": str(snapshot), "PROJECTMIND_TRACE_FILE": str(coverage_path)})
    executable = shutil.which("pytest")
    command = ([executable, "-q", f"--junitxml={junit}", "tests"] if executable else [sys.executable, "-m", "pytest", "-q", f"--junitxml={junit}", "tests"])
    try:
        proc = subprocess.run(command, cwd=snapshot, env=env, text=True, capture_output=True, timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        return {"status": "timed_out", "reason": f"pytest exceeded {timeout}s", "cases": {}}
    if "No module named pytest" in proc.stderr:
        return {"status": "cannot_run", "reason": "pytest is not installed in the available Python environment; install pytest and retry", "cases": {}, "output": proc.stderr[-2000:]}
    cases: dict[str, str] = {}
    coverage = {}
    if coverage_path.exists():
        try:
            coverage = json.loads(coverage_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            coverage = {}
    if junit.exists():
        try:
            root = ET.parse(junit).getroot()
            for case in root.iter("testcase"):
                key = f"{case.get('classname', '')}::{case.get('name', '')}"
                cases[key] = "failed" if list(case) else "passed"
        except ET.ParseError:
            pass
    status = "passed" if proc.returncode == 0 else ("no_tests" if proc.returncode == 5 else "failed")
    return {"status": status, "exit_code": proc.returncode, "cases": cases, "coverage": coverage, "output": (proc.stdout + proc.stderr)[-8000:]}


def compare_tests(repo: Path, base: str, head: str, timeout: int = 120, max_mutants: int = 30, mutation: bool = True) -> dict[str, Any]:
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
        diff = run(["git", "diff", "--no-ext-diff", "--unified=0", f"{base}...{head}"], repo)
        changed = changed_lines(diff.stdout) if diff.returncode == 0 else {}
        all_changed = {(str(repo / name), line) for name, lines in changed.items() for line in lines}
        hits = set()
        for path, lines in head_run.get("coverage", {}).items():
            try:
                relative = Path(path).relative_to(after)
            except ValueError:
                continue
            hits.update((str(repo / relative), line) for line in lines)
        covered = all_changed & hits
        coverage = {"changed": len(all_changed), "covered": len(covered), "ratio": (len(covered) / len(all_changed) if all_changed else None),
                    "uncovered": [{"file": str(Path(name)), "line": line} for name, lines in changed.items() for line in sorted(lines) if (str(repo / name), line) not in hits]}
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
        candidates = []
        if mutation and head_run.get("status") == "passed":
            for name, lines in changed.items():
                if not name.endswith(".py") or name.startswith("tests/"):
                    continue
                source_path = after / name
                try:
                    source = source_path.read_text(encoding="utf-8")
                except (OSError, UnicodeDecodeError):
                    continue
                candidates.extend((name, source, item) for item in mutation_candidates(source, lines, limit=max_mutants))
        candidates.sort(key=lambda row: (row[0], row[2]["line"], row[2]["operator"], row[2]["source"]))
        if len(candidates) > max_mutants:
            import random
            indexes = set(random.Random(1337).sample(range(len(candidates)), max_mutants))
            candidates = [row for index, row in enumerate(candidates) if index in indexes]
        mutants = []
        if mutation and head_run.get("status") == "passed":
            for filename, source, candidate in candidates:
                mutated = source.replace(candidate["source"], candidate["mutated"], 1)
                if mutated == source:
                    continue
                with tempfile.TemporaryDirectory(prefix="projectmind-mutant-") as mutant_temp:
                    mutant_root = Path(mutant_temp) / "head"
                    shutil.copytree(after, mutant_root, ignore=shutil.ignore_patterns(".projectmind-junit.xml", "__pycache__", ".pytest_cache"))
                    target = mutant_root / filename
                    target.write_text(mutated, encoding="utf-8")
                    result = _pytest(mutant_root, min(timeout, 30), trace=False)
                mutants.append({"file": filename, "line": candidate["line"], "operator": candidate["operator"],
                                "status": "killed" if result["status"] != "passed" else "survived",
                                "classification": "possibly equivalent" if result["status"] == "passed" else None})
        killed = sum(1 for item in mutants if item["status"] == "killed")
        skip_reason = None
        if not mutation:
            skip_reason = "mutation was disabled with --no-mutation"
        elif head_run.get("status") != "passed":
            skip_reason = "head tests did not pass, so mutants were not run"
        elif not mutants:
            skip_reason = "no eligible mutants on changed Python source lines"
        mutation_result = {"considered": len(mutants), "killed": killed, "survivors": [item for item in mutants if item["status"] == "survived"],
                           "kill_rate": killed / len(mutants) if mutants else None, "skipped": bool(skip_reason), "reason": skip_reason, "results": mutants}
        return {"base": base_run, "head": head_run, "tests": classifications, "regressions": regressions, "coverage": coverage, "mutation": mutation_result}
