"""Small runtime for generated ProjectMind behavior checks."""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import unittest
from urllib.request import Request, urlopen


def _allowed_environment(names: list[str]) -> dict[str, str]:
    if not all(isinstance(name, str) and name.isidentifier() for name in names):
        raise AssertionError("contract app.env must contain environment variable names")
    return {name: os.environ[name] for name in names if name in os.environ}


def execute_steps(steps: list[dict], base_url: str = "", allowed_env: list[str] | None = None) -> None:
    """Run supported API and CLI steps. Browser actions are skipped without Playwright."""
    base_url = os.environ.get("PROJECTMIND_BASE_URL", base_url)
    env = {"PATH": os.environ.get("PATH", ""), **_allowed_environment(allowed_env or [])}
    last = None
    for step in steps:
        command, args = step["command"], [str(v) for v in step.get("args", [])]
        if command in {"goto", "click", "fill", "press", "select", "expect_text", "expect_visible", "expect_hidden", "expect_url", "expect_count", "reload", "back"}:
            try:
                from playwright.sync_api import sync_playwright
            except ImportError:
                raise unittest.SkipTest("skipped: browser checks require Playwright and a Chromium installation")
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
                with urlopen(Request(url, data=data, method=method.upper(), headers=headers), timeout=30) as response:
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
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page()
        for step in steps:
            command, args = step["command"], [str(v) for v in step.get("args", [])]
            if command == "goto": page.goto(args[0] if args[0].startswith(("http://", "https://")) else base_url.rstrip("/") + "/" + args[0].lstrip("/"))
            elif command == "click": page.get_by_text(args[0], exact=True).click()
            elif command == "fill": page.get_by_label(args[0]).fill(args[1])
            elif command == "press": page.get_by_label(args[0]).press(args[1])
            elif command == "select": page.get_by_label(args[0]).select_option(args[1])
            elif command == "expect_text": assert args[0] in page.locator("body").inner_text()
            elif command == "expect_visible": assert page.get_by_text(args[0], exact=True).is_visible()
            elif command == "expect_hidden": assert not page.get_by_text(args[0], exact=True).is_visible()
            elif command == "expect_url": assert args[0] in page.url
            elif command == "expect_count": assert page.get_by_text(args[0], exact=True).count() == int(args[1])
            elif command == "reload": page.reload()
            elif command == "back": page.go_back()
        browser.close()
