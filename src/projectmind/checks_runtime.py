"""Small runtime for generated ProjectMind behavior checks."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import unittest
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import ProxyHandler, Request, build_opener, urlopen

from .engine import clean_subprocess_env


def _allowed_environment(names: list[str]) -> dict[str, str]:
    if not all(isinstance(name, str) and name.isidentifier() for name in names):
        raise AssertionError("contract app.env must contain environment variable names")
    return {name: os.environ[name] for name in names if name in os.environ}


def execute_steps(steps: list[dict], base_url: str = "", allowed_env: list[str] | None = None) -> None:
    """Run supported API and CLI steps. Browser actions are skipped without Playwright."""
    base_url = os.environ.get("PROJECTMIND_BASE_URL", base_url)
    env = clean_subprocess_env(_allowed_environment(allowed_env or []), include_python_defaults=False)
    last = None
    for step in steps:
        command, args = step["command"], [str(v) for v in step.get("args", [])]
        if command in {"goto", "click", "fill", "press", "select", "expect_text", "expect_visible", "expect_hidden", "expect_url", "expect_count", "reload", "back"}:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError:
                raise unittest.SkipTest("skipped: browser checks require Playwright and Chromium; install with: python -m pip install 'projectmind-cli[browser]' && python -m playwright install chromium")
            _execute_browser(steps, base_url, env, sync_playwright)
            return
        if command == "run":
            last = subprocess.run(shlex.split(shlex.join(args)), env=env, capture_output=True, text=True, timeout=60, check=False)
        elif command == "request":
            method, path, *body = args
            url = path if path.startswith(("http://", "https://")) else base_url.rstrip("/") + "/" + path.lstrip("/")
            headers = {}
            if body and body[0].lower() == "json":
                payload = " ".join(body[1:])
                json.loads(payload)
                data = payload.encode()
                headers["Content-Type"] = "application/json"
            else:
                data = " ".join(body).encode() if body else None
            try:
                request = Request(url, data=data, method=method.upper(), headers=headers)
                opener = build_opener(ProxyHandler({})) if urlparse(url).hostname in {"localhost", "127.0.0.1", "::1"} else None
                stream = opener.open(request, timeout=30) if opener is not None else urlopen(request, timeout=30)
                with stream as response:
                    last = {"status": response.status, "headers": dict(response.headers.items()), "body": response.read().decode("utf-8", "replace")}
            except Exception as exc:
                if getattr(exc, "code", None) is None:
                    raise
                last = {"status": exc.code, "headers": dict(exc.headers.items()), "body": exc.read().decode("utf-8", "replace")}
        elif command == "expect_exit":
            assert last is not None and hasattr(last, "returncode"), "expect_exit must follow run"
            assert last.returncode == int(args[0]), f"expected exit {args[0]}, got {last.returncode}"
        elif command == "expect_stdout_contains":
            assert last is not None and hasattr(last, "stdout"), "stdout assertion must follow run"
            assert args[0] in last.stdout, f"stdout did not contain {args[0]!r}"
        elif command == "expect_status":
            assert isinstance(last, dict) and last.get("status") == int(args[0]), f"expected HTTP status {args[0]}"
        elif command == "expect_header":
            assert isinstance(last, dict) and args[0].lower() in {k.lower(): v for k, v in last["headers"].items()}, f"missing header {args[0]}"
            actual = next(v for k, v in last["headers"].items() if k.lower() == args[0].lower())
            assert args[1] in actual, f"header {args[0]} did not contain {args[1]!r}"
        elif command == "expect_json":
            assert isinstance(last, dict), "JSON assertion must follow request"
            value = json.loads(last["body"])
            cursor = value
            for part in args[0].split("."):
                cursor = cursor[int(part)] if isinstance(cursor, list) else cursor[part]
            assert str(cursor) == args[1], f"JSON {args[0]} expected {args[1]!r}, got {cursor!r}"


def _execute_browser(steps, base_url, env, sync_playwright):
    def locator_for(page, selector):
        if selector.startswith("role="):
            role, _, name = selector[5:].partition("[")
            label = name.removeprefix("name=").rstrip("]\"")
            return page.get_by_role(role, name=label.strip("\"'")) if label else page.get_by_role(role)
        if selector.startswith("label="):
            return page.get_by_label(selector[6:])
        if selector.startswith("text="):
            return page.get_by_text(selector[5:], exact=True)
        if selector.startswith("testid="):
            return page.get_by_test_id(selector[7:])
        if selector.startswith("css="):
            return page.locator(selector[4:])
        return page.locator(selector)

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        context = browser.new_context(record_video_dir=None)
        page = context.new_page()
        evidence_root = os.environ.get("PROJECTMIND_EVIDENCE_DIR")
        phase = os.environ.get("PROJECTMIND_EVIDENCE_PHASE", "run")
        artifact_dir = Path(evidence_root) / phase if evidence_root else None
        if artifact_dir:
            artifact_dir.mkdir(parents=True, exist_ok=True)
        network, console_errors, page_errors = [], [], []
        page.on("request", lambda request: network.append({"event": "request", "method": request.method, "url": request.url}))
        page.on("response", lambda response: network.append({"event": "response", "status": response.status, "url": response.url}))
        page.on("requestfailed", lambda request: network.append({"event": "requestfailed", "url": request.url, "failure": request.failure}))
        page.on("console", lambda message: console_errors.append(message.text) if message.type == "error" else None)
        page.on("pageerror", lambda error: page_errors.append(str(error)))
        trace_path = artifact_dir / "trace.zip" if artifact_dir else None
        if artifact_dir:
            context.tracing.start(screenshots=True, snapshots=True, sources=False)
        coverage_session = None
        try:
            coverage_session = context.new_cdp_session(page)
            coverage_session.send("Profiler.enable")
            coverage_session.send("Profiler.startPreciseCoverage", {"callCount": False, "detailed": True})
        except Exception:
            coverage_session = None
        try:
            for index, step in enumerate(steps):
                command, args = step["command"], [str(v) for v in step.get("args", [])]
                if index == 0 and artifact_dir:
                    page.screenshot(path=str(artifact_dir / "before.png"), full_page=True)
                if command == "goto": page.goto(args[0] if args[0].startswith(("http://", "https://")) else base_url.rstrip("/") + "/" + args[0].lstrip("/"))
                elif command == "click": locator_for(page, args[0]).click()
                elif command == "fill": locator_for(page, args[0]).fill(args[1])
                elif command == "press": locator_for(page, args[0]).press(args[1])
                elif command == "select": locator_for(page, args[0]).select_option(args[1])
                elif command == "expect_text": assert args[0] in page.locator("body").inner_text()
                elif command == "expect_visible": assert locator_for(page, args[0]).is_visible()
                elif command == "expect_hidden": assert not locator_for(page, args[0]).is_visible()
                elif command == "expect_url": assert args[0] in page.url
                elif command == "expect_count": assert locator_for(page, args[0]).count() == int(args[1])
                elif command == "reload": page.reload()
                elif command == "back": page.go_back()
            if artifact_dir:
                page.screenshot(path=str(artifact_dir / "after.png"), full_page=True)
                from .diagnostics import _scrub
                (artifact_dir / "dom.txt").write_text(_scrub(page.locator("html").evaluate("element => element.outerHTML")), encoding="utf-8")
        finally:
            v8_coverage = None
            if coverage_session is not None:
                try:
                    v8_coverage = coverage_session.send("Profiler.takePreciseCoverage")
                    coverage_session.send("Profiler.stopPreciseCoverage")
                    coverage_session.detach()
                except Exception:
                    v8_coverage = None
            if artifact_dir:
                from .diagnostics import _scrub
                context.tracing.stop(path=str(trace_path))
                if trace_path and trace_path.is_file():
                    import zipfile
                    scrubbed = trace_path.with_suffix(".scrubbed.zip")
                    with zipfile.ZipFile(trace_path) as original, zipfile.ZipFile(scrubbed, "w", zipfile.ZIP_DEFLATED) as safe:
                        for info in original.infolist():
                            content = original.read(info.filename)
                            if info.filename.endswith((".json", ".html", ".txt")):
                                content = _scrub(content.decode("utf-8", "replace")).encode("utf-8")
                            safe.writestr(info, content)
                    scrubbed.replace(trace_path)
                artifacts = {"network": network, "console_errors": console_errors, "page_errors": page_errors,
                             "url": page.url if not page.is_closed() else "",
                             "v8_coverage": "collected" if v8_coverage is not None else "unavailable"}
                (artifact_dir / "network.json").write_text(_scrub(json.dumps(artifacts, sort_keys=True, indent=2)), encoding="utf-8")
                if v8_coverage is not None:
                    (artifact_dir / "v8-coverage.json").write_text(_scrub(json.dumps(v8_coverage, sort_keys=True)), encoding="utf-8")
            context.close()
            browser.close()
