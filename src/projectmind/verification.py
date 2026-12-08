"""Isolated base/head test execution; absent measurements remain explicitly unknown."""
from __future__ import annotations

import os
import json
import hashlib
import re
import signal
import socket
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
from pathlib import Path, PurePosixPath
from typing import Any
from urllib.parse import urljoin, urlparse
from urllib.request import ProxyHandler, build_opener

from .engine import ProjectMindError, changed_lines, clean_subprocess_env, mutation_candidates, run
from .integrity import analyze_integrity, test_weakening
from .checks import generate_checks, validate_steps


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


def _reserve_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _start_app(snapshot: Path, app: dict[str, Any], timeout: int) -> tuple[subprocess.Popen | None, str | None, str | None]:
    base_url = app.get("base_url")
    command = app.get("start")
    ready_path = app.get("ready_path")
    if not isinstance(base_url, str) or not isinstance(command, list) or not command or not all(isinstance(x, str) for x in command):
        return None, None, "app.start must be an argv list and app.base_url a URL"
    if not isinstance(ready_path, str) or not ready_path:
        return None, None, "app.ready_path is required to confirm startup"
    parsed = urlparse(base_url.replace("{port}", "8000"))
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        return None, None, "app.base_url must use localhost for isolated verification"
    dynamic = "{port}" in base_url or any("{port}" in arg for arg in command)
    try:
        port = _reserve_port() if dynamic else parsed.port
    except OSError as exc:
        return None, None, f"app cannot start: local port allocation failed ({type(exc).__name__})"
    if port is None:
        return None, None, "app.base_url needs an explicit port or a {port} placeholder"
    url = base_url.replace("{port}", str(port))
    argv = [arg.replace("{port}", str(port)) for arg in command]
    allowed = app.get("env", [])
    if not isinstance(allowed, list) or not all(isinstance(name, str) and name.isidentifier() for name in allowed):
        return None, None, "app.env must contain environment variable names"
    extra_env = {"PORT": str(port)}
    extra_env.update({name: os.environ[name] for name in allowed if name in os.environ})
    env = clean_subprocess_env(extra_env)
    try:
        process = subprocess.Popen(argv, cwd=snapshot, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL, start_new_session=(os.name == "posix"))
    except OSError as exc:
        return None, None, f"app failed to start: {type(exc).__name__}"
    ready_url = urljoin(url.rstrip("/") + "/", ready_path.lstrip("/"))
    opener = build_opener(ProxyHandler({}))
    deadline = time.monotonic() + max(1, min(timeout, 60))
    while time.monotonic() < deadline:
        if process.poll() is not None:
            _stop_app(process)
            return None, None, f"app exited before readiness with code {process.returncode}"
        try:
            request_timeout = min(2.0, max(0.5, deadline - time.monotonic()))
            with opener.open(ready_url, timeout=request_timeout) as response:
                if 200 <= response.status < 300:
                    return process, url, None
        except Exception:
            pass
        time.sleep(0.1)
    _stop_app(process)
    return None, None, f"app did not become ready within {min(timeout, 60)} seconds"


def _stop_app(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        if os.name == "posix":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
        process.wait(timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        try:
            if os.name == "posix":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except OSError:
            pass
        try:
            process.wait(timeout=2)
        except subprocess.TimeoutExpired:
            pass


def compare_behavior_checks(repo: Path, base: str, head: str, contract: dict[str, Any], check_dir: Path,
                           lock_path: Path, timeout: int = 30, reruns: int = 1, evidence_dir: Path | None = None) -> dict[str, Any]:
    """Execute locked CLI behavior checks in isolated snapshots; app-bound DSL stays explicitly skipped."""
    from .checks import check_lock_status

    lock = check_lock_status(contract, check_dir, lock_path)
    if not lock["locked"] or lock["tampered"]:
        reason = lock["reason"] or "behavior checks have not been locked"
        return {"criteria": {}, "checks": [], "skipped": [{"reason": reason}]}
    criteria: dict[str, Any] = {}
    check_files = {path.stem: path for path in check_dir.glob("*.py")}
    with tempfile.TemporaryDirectory(prefix="projectmind-behavior-") as temp:
        temp_root = Path(temp)
        before, after = temp_root / "base", temp_root / "head"
        before.mkdir(); after.mkdir()
        _snapshot(repo, base, before)
        _snapshot(repo, head, after)
        package_root = str(Path(__file__).resolve().parent.parent)
        for item in contract.get("criteria", []):
            ident = str(item.get("id", ""))
            steps = validate_steps(item.get("steps", [])) if item.get("steps") else {"valid": False, "steps": [], "errors": ["criterion has no executable steps"]}
            if not steps["valid"]:
                criteria[ident] = {"before": "not_run", "after": "not_run", "classification": "unproven", "reason": "; ".join(steps["errors"])}
                continue
            commands = [step["command"] for step in steps["steps"]]
            browser_steps = bool(set(commands) & {"goto", "click", "fill", "press", "select", "expect_text", "expect_visible", "expect_hidden", "expect_url", "expect_count", "reload", "back"})
            needs_app = "request" in commands or browser_steps
            if browser_steps:
                try:
                    import importlib.util
                    browser_available = bool(importlib.util.find_spec("playwright"))
                except (ImportError, ValueError):
                    browser_available = False
                if not browser_available:
                    criteria[ident] = {"before": "not_run", "after": "skipped", "classification": "unverified", "reason": "skipped: browser not available (Playwright is not installed)"}
                    continue
            app = contract.get("app") or {}
            if needs_app and (not app.get("start") or not app.get("base_url") or not app.get("ready_path")):
                criteria[ident] = {"before": "not_run", "after": "not_run", "classification": "unverified", "reason": "app.start, app.base_url and app.ready_path are required for base/head behavior checks"}
                continue
            safe_ident = re.sub(r"[^A-Za-z0-9_-]", "_", ident)
            check_file = check_files.get(safe_ident)
            if check_file is None:
                criteria[ident] = {"before": "not_run", "after": "not_run", "classification": "unproven", "reason": "locked generated check file is missing"}
                continue
            destinations = []
            for snapshot in (before, after):
                target = snapshot / "projectmind_behavior_check.py"
                target.write_bytes(check_file.read_bytes())
                destinations.append((snapshot, target))
            def invoke(snapshot: Path, target: Path, launch_app: bool, phase: str) -> dict[str, str]:
                process, resolved_url, start_error = (None, app.get("base_url"), None)
                if launch_app:
                    process, resolved_url, start_error = _start_app(snapshot, app, timeout)
                    if start_error:
                        return {"status": "cannot_run", "stdout": "", "stderr": start_error}
                extra_env = {"PYTHONPATH": package_root + os.pathsep + str(snapshot)}
                if isinstance(resolved_url, str):
                    extra_env["PROJECTMIND_BASE_URL"] = resolved_url
                if evidence_dir is not None:
                    extra_env["PROJECTMIND_EVIDENCE_DIR"] = str(evidence_dir / safe_ident)
                    extra_env["PROJECTMIND_EVIDENCE_PHASE"] = phase
                for name in app.get("env", []) if isinstance(app.get("env", []), list) else []:
                    if isinstance(name, str) and name.isidentifier() and name in os.environ:
                        extra_env[name] = os.environ[name]
                env = clean_subprocess_env(extra_env)
                try:
                    proc = subprocess.run([sys.executable, str(target)], cwd=snapshot, env=env, capture_output=True, text=True,
                                           timeout=timeout, check=False)
                except subprocess.TimeoutExpired:
                    return {"status": "timed_out", "stdout": "", "stderr": "behavior check timed out"}
                finally:
                    if process is not None:
                        _stop_app(process)
                if "skipped: browser not available" in proc.stderr:
                    status = "skipped"
                else:
                    status = "passed" if proc.returncode == 0 else "failed"
                from .diagnostics import _scrub
                return {"status": status, "stdout": _scrub(proc.stdout[-4000:]), "stderr": _scrub(proc.stderr[-4000:])}
            old_runs = [invoke(*destinations[0], needs_app, f"base-{index + 1}") for index in range(max(1, min(3, reruns + 1)))]
            old_result = old_runs[0]
            old_status = old_result["status"]
            head_runs = [invoke(*destinations[1], needs_app, f"head-{index + 1}") for index in range(max(1, min(3, reruns + 1)))]
            head_statuses = [result["status"] for result in head_runs]
            if "skipped" in head_statuses:
                classification = "unverified"
                new_status = "skipped"
                reason = "skipped: browser not available"
            elif "cannot_run" in head_statuses:
                classification = "unverified"
                new_status = "cannot_run"
                reason = next((result["stderr"] for result in head_runs if result["status"] == "cannot_run"), "app cannot run")
            elif len(set(head_statuses)) > 1 or len({result["status"] for result in old_runs}) > 1:
                classification = "flaky"
                new_status = head_statuses[0]
                reason = "head check produced inconsistent results across reruns"
            else:
                new_status = head_statuses[0]
                reason = None
                classification = ("broken" if new_status == "failed" else
                                  "unverified" if new_status == "timed_out" or old_status == "timed_out" else
                                  "discriminating" if old_status == "failed" and new_status == "passed" else
                                  "non_discriminating" if old_status == "passed" and new_status == "passed" else "unverified")
            artifact_paths = []
            if evidence_dir is not None:
                artifact_paths = [path.relative_to(evidence_dir).as_posix() for path in sorted((evidence_dir / safe_ident).rglob("*")) if path.is_file()]
            criteria[ident] = {"before": old_status, "after": new_status, "before_reruns": old_runs,
                               "before_output": {"stdout": old_result["stdout"], "stderr": old_result["stderr"]},
                               "reruns": head_runs,
                               "classification": classification, "reason": reason, "evidence": artifact_paths}
    return {"criteria": criteria, "checks": sorted(check_files), "skipped": []}


def replay_contract_pages(repo: Path, head: str, contract: dict[str, Any], evidence_dir: Path, timeout: int = 30) -> dict[str, Any]:
    """Replay declared browser pages twice on an isolated head snapshot."""
    from .checks import normalize_step
    found_pages = set()
    for item in contract.get("criteria", []):
        for step in item.get("steps", []):
            try:
                command, args = normalize_step(step)
            except ValueError:
                continue
            if command == "goto" and args:
                found_pages.add(args[0])
    pages = sorted(found_pages)
    if not pages:
        return {"status": "skipped", "reason": "no browser page steps in approved criteria", "results": [], "findings": []}
    try:
        import importlib.util
        available = bool(importlib.util.find_spec("playwright"))
    except (ImportError, ValueError):
        available = False
    if not available:
        return {"status": "skipped", "reason": "skipped: browser not available (Playwright is not installed)", "results": [], "findings": []}
    app = contract.get("app") or {}
    if not app.get("start") or not app.get("base_url") or not app.get("ready_path"):
        return {"status": "skipped", "reason": "browser pages need app.start, app.base_url and app.ready_path", "results": [], "findings": []}
    results, findings = [], []
    with tempfile.TemporaryDirectory(prefix="projectmind-adversarial-") as temp:
        snapshot = Path(temp) / "head"
        snapshot.mkdir()
        _snapshot(repo, head, snapshot)
        process, base_url, error = _start_app(snapshot, app, timeout)
        if error:
            return {"status": "incomplete", "reason": error, "results": [], "findings": []}
        try:
            from .probe import adversarial_probe
            from urllib.parse import urljoin
            for page in pages:
                resolved = page if page.startswith(("http://", "https://")) else urljoin(base_url.rstrip("/") + "/", page.lstrip("/"))
                from urllib.parse import urlparse
                if urlparse(resolved).hostname not in {"localhost", "127.0.0.1", "::1"}:
                    results.append({"url": resolved, "status": "skipped", "reason": "remote adversarial replay is disabled by default", "findings": []})
                    continue
                safe = hashlib.sha256(resolved.encode()).hexdigest()[:12]
                try:
                    result = adversarial_probe(resolved, evidence_dir / "adversarial" / safe, acknowledged=True,
                                               timeout_ms=max(1000, min(timeout * 1000, 30000)))
                except ValueError as exc:
                    result = {"status": "skipped", "reason": str(exc), "findings": [], "evidence": []}
                results.append({"url": resolved, **result})
                findings.extend(result.get("findings", []))
        finally:
            if process is not None:
                _stop_app(process)
    return {"status": "complete" if all(item.get("status") == "complete" for item in results) else "incomplete",
            "results": results, "findings": findings}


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


def _pytest(snapshot: Path, timeout: int, trace: bool = True, target: str | list[str] | None = None) -> dict[str, Any]:
    if not (snapshot / "tests").exists():
        return {"status": "skipped", "reason": "repository has no tests directory", "cases": {}}
    targets = [target] if isinstance(target, str) else list(target or ["tests"])
    target_label = "-".join(Path(item).stem for item in targets) if target is not None else "all"
    junit = snapshot / (".projectmind-junit.xml" if target is None else ".projectmind-junit-" + target_label + ".xml")
    trace_dir = snapshot.parent / f".trace-{snapshot.name}-{target_label}"
    coverage_path = trace_dir / "coverage.json"
    if trace:
        trace_dir.mkdir(parents=True, exist_ok=True)
        plugin = '''import json, os, sys, pytest\nroot=os.path.realpath(os.environ["PROJECTMIND_TRACE_ROOT"])\noutput=os.environ["PROJECTMIND_TRACE_FILE"]\nhits={}\ndef trace(frame,event,arg):\n    path=os.path.realpath(frame.f_code.co_filename)\n    if path == root or path.startswith(root + os.sep):\n        if event == "line": hits.setdefault(path, set()).add(frame.f_lineno)\n        return trace\n    return None\ndef tracing_hook():\n    previous=sys.gettrace()\n    sys.settrace(trace)\n    try: yield\n    finally: sys.settrace(previous)\npytest_collection=pytest.hookimpl(hookwrapper=True,tryfirst=True)(tracing_hook)\npytest_runtest_setup=pytest.hookimpl(hookwrapper=True,tryfirst=True)(tracing_hook)\npytest_runtest_call=pytest.hookimpl(hookwrapper=True,tryfirst=True)(tracing_hook)\npytest_runtest_teardown=pytest.hookimpl(hookwrapper=True,tryfirst=True)(tracing_hook)\ndef pytest_sessionfinish(session,exitstatus):\n    with open(output,"w",encoding="utf-8") as f: json.dump({k:sorted(v) for k,v in hits.items()},f)\n'''
        (trace_dir / "pm_trace_plugin.py").write_text(plugin, encoding="utf-8")
    path_prefix = (str(trace_dir) + os.pathsep) if trace else ""
    extra_env: dict[str, str] = {"PYTHONPATH": path_prefix + str(snapshot / "src") + os.pathsep + str(snapshot)}
    if trace:
        extra_env.update({"PROJECTMIND_TRACE_ROOT": str(snapshot), "PROJECTMIND_TRACE_FILE": str(coverage_path), "PYTEST_PLUGINS": "pm_trace_plugin"})
    env = clean_subprocess_env(extra_env)
    executable = shutil.which("pytest")
    command = ([executable, "-q", f"--junitxml={junit}", *targets] if executable else [sys.executable, "-m", "pytest", "-q", f"--junitxml={junit}", *targets])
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
    summaries = [line.strip() for line in (proc.stdout + proc.stderr).splitlines() if re.search(r"\b(?:passed|failed|errors?|skipped|xfailed|xpassed)\b", line, re.I)]
    return {"status": status, "exit_code": proc.returncode, "cases": cases, "coverage": coverage,
            "summary": summaries[-1] if summaries else ("no tests ran" if status == "no_tests" else "pytest completed without a parseable summary")}


def compare_tests(repo: Path, base: str, head: str, timeout: int = 120, max_mutants: int = 30, mutation: bool = True, test_paths: list[str] | None = None, contract: dict[str, Any] | None = None, reruns: int = 1) -> dict[str, Any]:
    """Run base and head test trees in temporary, read-only-to-audit-repo copies."""
    with tempfile.TemporaryDirectory(prefix="projectmind-") as temp:
        root = Path(temp)
        before, after = root / "base", root / "head"
        before.mkdir()
        after.mkdir()
        _snapshot(repo, base, before)
        _snapshot(repo, head, after)
        base_run = _pytest(before, timeout, trace=False)
        head_run = _pytest(after, timeout, trace=False)
        diff = run(["git", "diff", "--no-ext-diff", "--unified=0", f"{base}...{head}"], repo)
        changed = changed_lines(diff.stdout, after) if diff.returncode == 0 else {}
        changed_tests_result = run(["git", "diff", "--name-only", "--diff-filter=AMDT", f"{base}...{head}", "--", "tests"], repo)
        test_changes = changed_tests_result.stdout.splitlines() if changed_tests_result.returncode == 0 else []
        changed_files_result = run(["git", "diff", "--name-only", f"{base}...{head}"], repo)
        changed_files = changed_files_result.stdout.splitlines() if changed_files_result.returncode == 0 else sorted(changed)
        selected = [name for name in test_changes if name.endswith(".py") and (after / name).is_file()]
        for item in test_paths or []:
            candidate = Path(item)
            if candidate.is_absolute() or ".." in candidate.parts or not (after / candidate).is_file():
                raise ProjectMindError(f"Invalid selected test path {item!r}: use a file inside the head snapshot.")
            if item not in selected:
                selected.append(item)
        selected.sort()
        selected_base = root / "base-selected"
        shutil.copytree(before, selected_base)
        _copy_changed_tests(repo, after, selected_base, base, head)
        all_changed = {(str(repo / name), line) for name, lines in changed.items() for line in lines}
        hits = set()
        selected_before: dict[str, str] = {}
        selected_after: dict[str, str] = {}
        selected_coverage: dict[str, set[int]] = {}
        coverage_by_test: dict[str, list[dict[str, Any]]] = {}
        flaky: set[str] = set()
        for filename in selected:
            old_run = _pytest(selected_base, timeout, trace=False, target=filename)
            new_run = _pytest(after, timeout, trace=True, target=filename)
            selected_before.update(old_run.get("cases", {}))
            selected_after.update(new_run.get("cases", {}))
            for path, lines in new_run.get("coverage", {}).items():
                selected_coverage.setdefault(path, set()).update(lines)
                try:
                    relative = Path(os.path.realpath(path)).relative_to(Path(os.path.realpath(after)))
                except ValueError:
                    continue
                coverage_by_test.setdefault(filename, []).append({"file": relative.as_posix(), "lines": sorted(lines)})
            repeated = [_pytest(after, timeout, trace=False, target=filename) for _ in range(max(0, reruns))]
            for name, first in new_run.get("cases", {}).items():
                if any(result.get("cases", {}).get(name, "absent") != first for result in repeated):
                    flaky.add(name)
            if old_run["status"] == "failed" and not old_run.get("cases"):
                selected_before[f"::{Path(filename).with_suffix('').as_posix().replace('/', '.')}"] = "collection_error"
        real_after = Path(os.path.realpath(after))
        for path, lines in selected_coverage.items():
            try:
                relative = Path(os.path.realpath(path)).relative_to(real_after)
            except ValueError:
                continue
            hits.update((str(repo / relative), line) for line in lines)
        covered = all_changed & hits
        coverage = {"changed": len(all_changed), "covered": len(covered), "ratio": (len(covered) / len(all_changed) if all_changed and selected else None),
                    "uncovered": [{"file": str(Path(name)), "line": line} for name, lines in changed.items() for line in sorted(lines) if (str(repo / name), line) not in hits]}
        classifications = {}
        for name in sorted(set(selected_before) | set(selected_after)):
            old, new = selected_before.get(name, "absent"), selected_after.get(name, "absent")
            if name in flaky:
                label = "flaky"
            elif old == "passed" and new == "passed":
                label = "non_discriminating"
            elif old in {"failed", "collection_error"} and new == "passed":
                label = "weak_discriminating" if old == "collection_error" else "discriminating"
            elif old == "absent" and new == "passed":
                label = "weak_discriminating"
            elif new in {"failed", "collection_error"}:
                label = "failing_after" if reruns > 0 else "unclassified"
            else:
                label = "unclassified"
            classifications[name] = {"before": old, "after": new, "classification": label}
            if name in flaky:
                classifications[name]["rerun_status"] = "inconsistent"
        before_cases, after_cases = base_run.get("cases", {}), head_run.get("cases", {})
        regressions = sorted(name for name, old in before_cases.items() if old == "passed" and after_cases.get(name) != "passed")
        criteria_results = {}
        tags_by_module: dict[str, set[str]] = {}
        if contract:
            for filename in selected:
                try:
                    tags_by_module[".".join(Path(filename).with_suffix("").parts)] = set(re.findall(r"covers\s*:\s*([A-Za-z0-9_-]+)", (after / filename).read_text(encoding="utf-8")))
                except (OSError, UnicodeDecodeError):
                    pass
            for criterion in contract.get("criteria", []):
                ident = str(criterion.get("id", ""))
                covering = [name for name in classifications if ident in tags_by_module.get(name.split("::", 1)[0], set())]
                statuses = [classifications[name]["classification"] for name in covering]
                status = ("broken" if "failing_after" in statuses else "proven" if "discriminating" in statuses
                          else "weakly_proven" if any(label in {"weak_discriminating", "non_discriminating"} for label in statuses)
                          else "unproven")
                criteria_results[ident] = {"status": status, "covering_tests": covering}
        candidates = []
        if mutation and selected and head_run.get("status") == "passed":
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
        if mutation and selected and head_run.get("status") == "passed":
            for filename, source, candidate in candidates:
                mutated = source[:candidate["start"]] + candidate["mutated"] + source[candidate["end"]:]
                with tempfile.TemporaryDirectory(prefix="projectmind-mutant-") as mutant_temp:
                    mutant_root = Path(mutant_temp) / "head"
                    shutil.copytree(after, mutant_root, ignore=shutil.ignore_patterns(".projectmind-junit.xml", "__pycache__", ".pytest_cache"))
                    target = mutant_root / filename
                    target.write_text(mutated, encoding="utf-8")
                    result = _pytest(mutant_root, min(timeout, 30), trace=False, target=selected)
                mutants.append({"file": filename, "line": candidate["line"], "operator": candidate["operator"],
                                "status": "killed" if result["status"] != "passed" else "survived",
                                "classification": "possibly equivalent" if result["status"] == "passed" else None})
        killed = sum(1 for item in mutants if item["status"] == "killed")
        skip_reason = None
        if not mutation:
            skip_reason = "mutation was disabled with --no-mutation"
        elif not selected:
            skip_reason = "no changed or explicitly selected tests accompany this diff"
        elif head_run.get("status") != "passed":
            skip_reason = "head tests did not pass, so mutants were not run"
        elif not mutants:
            skip_reason = "no eligible mutants on changed Python source lines"
        mutation_result = {"considered": len(mutants), "killed": killed, "survivors": [item for item in mutants if item["status"] == "survived"],
                           "kill_rate": killed / len(mutants) if mutants else None, "skipped": bool(skip_reason), "reason": skip_reason, "results": mutants}
        from .js_adapters import run_stryker
        javascript_files = [name for name in changed_files if Path(name).suffix.lower() in {".js", ".jsx", ".ts", ".tsx"}]
        if javascript_files and selected and mutation:
            mutation_result["javascript"] = run_stryker(after, javascript_files, timeout)
        elif javascript_files:
            mutation_result["javascript"] = {"status": "skipped", "score": None,
                                               "reason": "no selected tests accompany this change" if not selected else "mutation disabled with --no-mutation"}
        for ident, criterion_result in criteria_results.items():
            names = criterion_result["covering_tests"]
            reached: set[tuple[str, int]] = set()
            for filename in selected:
                if not any(test.startswith("tests." + Path(filename).with_suffix("").as_posix().replace("/", ".") + "::") for test in names):
                    continue
                for entry in coverage_by_test.get(filename, []):
                    reached.update((entry["file"], line) for line in entry["lines"])
            executed_files = {name for name, _ in reached}
            changed_set = {(name, line) for name, lines in changed.items() if name in executed_files for line in lines}
            covered_changed = changed_set & reached
            considered = [item for item in mutants if (item["file"], item["line"]) in covered_changed]
            killed_for_criterion = sum(item["status"] == "killed" for item in considered)
            criterion_result["coverage"] = {"changed": len(changed_set), "covered": len(covered_changed),
                                             "ratio": len(covered_changed) / len(changed_set) if changed_set else None,
                                             "uncovered": [{"file": name, "line": line} for name, line in sorted(changed_set - reached)]}
            criterion_result["mutation"] = {"considered": len(considered), "killed": killed_for_criterion,
                                             "kill_rate": killed_for_criterion / len(considered) if considered else None,
                                             "survivors": [item for item in considered if item["status"] == "survived"]}
            classes_for_criterion = [classifications[name]["classification"] for name in names]
            if "flaky" in classes_for_criterion:
                criterion_result["grade"] = "Flaky"
            elif criterion_result["status"] == "broken":
                criterion_result["grade"] = "Broken"
            elif not names or criterion_result["coverage"]["ratio"] is None:
                criterion_result["grade"] = "Unverified"
            elif "discriminating" not in classes_for_criterion or criterion_result["coverage"]["ratio"] < .8 or considered and killed_for_criterion == 0:
                criterion_result["grade"] = "Low-Confidence"
            elif criterion_result["coverage"]["ratio"] >= .8 and (mutation_result["skipped"] or criterion_result["mutation"]["kill_rate"] is not None and criterion_result["mutation"]["kill_rate"] >= .8):
                criterion_result["grade"] = "Verified-High"
            else:
                criterion_result["grade"] = "Verified-Medium"
        preserved_root = root / "head-preserved"
        shutil.copytree(after, preserved_root, ignore=shutil.ignore_patterns(".projectmind-junit*.xml", "__pycache__", ".pytest_cache"))
        base_tests = before / "tests"
        if base_tests.exists():
            shutil.rmtree(preserved_root / "tests", ignore_errors=True)
            shutil.copytree(base_tests, preserved_root / "tests")
        preserved_run = _pytest(preserved_root, timeout, trace=False)
        base_cases = base_run.get("cases", {})
        behavior_changed = sorted(name for name, result in preserved_run.get("cases", {}).items()
                                  if result == "failed" and base_cases.get(name) == "passed")
        integrity = analyze_integrity(repo, after, diff.stdout, contract, base_tree=before, selected_tests=selected) if diff.returncode == 0 else {"flags": [], "accountability": {"ratio": None, "unaccounted_lines": []}}
        if diff.returncode == 0:
            from .intelligence import convention_drift, duplicate_functions, scan_repository
            base_knowledge = scan_repository(before, before / ".projectmind" / "knowledge.json")
            head_knowledge = scan_repository(after, after / ".projectmind" / "knowledge.json")
            profile = dict(head_knowledge)
            profile["conventions"] = base_knowledge.get("conventions", {})
            profile["pins"] = list(profile.get("pins", []))
            for key, value in (contract or {}).get("conventions", {}).items():
                if key in {"response_envelope_keys", "response_envelope", "error_classes", "error_style"}:
                    profile["pins"].append({"key": key, "value": value})
            drift_flags = convention_drift(profile, changed_files)
            duplicate_result = duplicate_functions(after, set(changed_files))
            integrity["flags"].extend(drift_flags)
            integrity["flags"].extend(duplicate_result.get("findings", []))
            if duplicate_result.get("capped"):
                integrity.setdefault("notes", []).append(f"duplicate analysis capped at {duplicate_result['limit']} functions")
        if contract:
            known_ids = {str(item.get("id", "")) for item in contract.get("criteria", [])}
            for module, identifiers in tags_by_module.items():
                for ident in sorted(identifiers - known_ids):
                    integrity["flags"].append({"id": f"unknown-criterion:{module}:{ident}", "kind": "unknown_criterion_tag", "severity": "medium", "criterion": ident,
                                               "explanation": "A selected test references a criterion id that is absent from the approved contract."})
        weakening = test_weakening(before, after, test_changes)
        integrity["flags"].extend(weakening)
        if diff.returncode == 0:
            from .intelligence import analyze_impact
            impact = analyze_impact(head_knowledge, changed_files)
            conventions = {"profile": base_knowledge.get("conventions", {}), "drift": drift_flags}
        else:
            impact, conventions = None, None
        return {"base": base_run, "head": head_run, "changed_lines": {name: sorted(lines) for name, lines in sorted(changed.items())},
                "preserved_behavior": {"status": preserved_run["status"], "failures": behavior_changed},
                "selected_test_files": selected, "tests": classifications, "regressions": regressions, "coverage": coverage,
                "coverage_by_test": coverage_by_test, "mutation": mutation_result, "integrity": integrity, "criteria": criteria_results, "flaky_tests": sorted(flaky),
                "impact": impact, "conventions": conventions}
