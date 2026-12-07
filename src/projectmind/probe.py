"""Best-effort, repeatable local browser probes for common input edge cases."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlparse
from typing import Any


PAYLOADS = ("", "x" * 4096, "漢字🙂", "<img src=x onerror=alert(1)>")


def adversarial_probe(url: str, evidence_dir: Path, *, allow_remote: bool = False, acknowledged: bool = False, timeout_ms: int = 15000) -> dict[str, Any]:
    """Probe form controls twice; only identical error signatures become findings."""
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("probe URL must be an absolute HTTP or HTTPS URL")
    if not allow_remote and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("remote probes are disabled by default; use --allow-remote after reviewing possible side effects")
    if not acknowledged:
        raise ValueError("browser probes can submit forms and repeat actions; pass --yes after reviewing the target")
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"status": "skipped", "reason": "skipped: browser not available (Playwright is not installed)", "findings": [], "evidence": []}

    evidence_dir.mkdir(parents=True, exist_ok=True)
    from .diagnostics import _scrub
    runs = []
    for replay in range(2):
        errors: list[str] = []
        failed_requests: list[str] = []
        server_errors: list[dict[str, Any]] = []
        trace_path = evidence_dir / f"replay-{replay + 1}.zip"
        with sync_playwright() as playwright:
            try:
                browser = playwright.chromium.launch(headless=True)
            except Exception as exc:
                return {"status": "skipped", "reason": f"skipped: browser not available ({type(exc).__name__})", "findings": [], "evidence": []}
            context = browser.new_context()
            page = context.new_page()
            page.set_default_timeout(timeout_ms)
            page.on("pageerror", lambda error: errors.append(_scrub(str(error)[:300])))
            page.on("console", lambda message: errors.append(_scrub(message.text[:300])) if message.type == "error" else None)
            page.on("requestfailed", lambda request: failed_requests.append(_scrub(request.url[:300])))
            page.on("response", lambda response: server_errors.append({"url": _scrub(response.url[:300]), "status": response.status}) if response.status >= 500 else None)
            context.tracing.start(screenshots=True, snapshots=True, sources=False)
            try:
                response = page.goto(url, wait_until="domcontentloaded", timeout=timeout_ms)
                evidence_dir.joinpath(f"replay-{replay + 1}-before.png").write_bytes(page.screenshot(full_page=True))
                dom_path = evidence_dir / f"replay-{replay + 1}.html"
                dom_path.write_text(_scrub(page.content()), encoding="utf-8")
                try:
                    evidence_dir.joinpath(f"replay-{replay + 1}-accessibility.txt").write_text(_scrub(page.locator("body").aria_snapshot()), encoding="utf-8")
                except Exception:
                    evidence_dir.joinpath(f"replay-{replay + 1}-accessibility.txt").write_text("Accessibility snapshot unavailable in this Playwright version.\n", encoding="utf-8")
                controls = page.locator("input:not([type=hidden]),textarea,select,[role=textbox],[role=combobox],[role=spinbutton],[contenteditable=true]").all()
                steps = []
                for index, control in enumerate(controls[:20]):
                    kind = control.get_attribute("type") or control.evaluate("el => el.tagName.toLowerCase()")
                    if kind in {"submit", "button", "checkbox", "radio", "file", "password"}:
                        continue
                    if kind in {"number", "range"}:
                        minimum = control.get_attribute("min") or "-1"
                        maximum = control.get_attribute("max") or "1"
                        values = ("", minimum, maximum, "999999999999999999999")
                    elif kind == "select":
                        values = tuple(option.get_attribute("value") or "" for option in control.locator("option").all()[:3])
                    else:
                        values = PAYLOADS
                    for value in values:
                        try:
                            if kind == "select":
                                control.select_option(value)
                            else:
                                control.fill(value)
                            steps.append({"control": index, "kind": kind, "value_length": len(value), "value_class": "empty" if not value else "unicode_or_markup" if value in PAYLOADS[2:] else "boundary_or_long"})
                        except Exception as exc:
                            errors.append(f"control {index} input failed: {type(exc).__name__}")
                submit = page.locator("button[type=submit],input[type=submit]").first
                if submit.count():
                    try:
                        submit.click(timeout=min(timeout_ms, 3000))
                        steps.append({"action": "submit"})
                        submit.click(timeout=min(timeout_ms, 3000))
                        steps.append({"action": "double_submit"})
                    except Exception as exc:
                        errors.append(f"submit failed: {type(exc).__name__}")
                page.reload(wait_until="domcontentloaded", timeout=timeout_ms)
                steps.append({"action": "reload"})
                page.go_back(wait_until="domcontentloaded", timeout=timeout_ms)
                steps.append({"action": "back"})
                evidence_dir.joinpath(f"replay-{replay + 1}-after.png").write_bytes(page.screenshot(full_page=True))
                runs.append({"status": response.status if response else None, "errors": sorted(set(errors)),
                             "failed_requests": sorted(set(failed_requests)), "server_errors": server_errors, "steps": steps})
            except Exception as exc:
                runs.append({"status": "incomplete", "errors": sorted(set(errors + [f"navigation or replay failed: {type(exc).__name__}"])),
                             "failed_requests": sorted(set(failed_requests)), "server_errors": server_errors, "steps": []})
            finally:
                context.tracing.stop(path=str(trace_path))
                import zipfile
                scrubbed_trace = trace_path.with_suffix(".scrubbed.zip")
                with zipfile.ZipFile(trace_path) as original, zipfile.ZipFile(scrubbed_trace, "w", zipfile.ZIP_DEFLATED) as safe:
                    for info in original.infolist():
                        content = original.read(info.filename)
                        if info.filename.endswith((".json", ".html", ".txt")):
                            content = _scrub(content.decode("utf-8", "replace")).encode("utf-8")
                        safe.writestr(info, content)
                scrubbed_trace.replace(trace_path)
                context.close()
                browser.close()
    signatures = []
    for key in ("errors", "failed_requests", "server_errors"):
        signature = (runs[0].get("status"), tuple(json.dumps(item, sort_keys=True) for item in runs[0].get("steps", [])),
                     tuple(sorted(json.dumps(item, sort_keys=True) for item in runs[0].get(key, []))))
        signatures.append((key, signature))
    second = {key: (runs[1].get("status"), tuple(json.dumps(item, sort_keys=True) for item in runs[1].get("steps", [])),
                    tuple(sorted(json.dumps(item, sort_keys=True) for item in runs[1].get(key, [])))) for key, _ in signatures}
    findings = [{"kind": "adversarial_replay", "severity": "medium", "summary": f"Repeated {key} reproduced identically on both replays.",
                 "evidence": [f"replay-{index + 1}.zip" for index in range(2)], "reproduction_steps": runs[0]["steps"],
                 "replay_command": f"projectmind probe {url!r} --yes --out {str(evidence_dir.parent)!r}"}
                for key, signature in signatures if all(run.get("status") != "incomplete" for run in runs) and signature and signature == second.get(key)]
    return {"status": "complete" if all(run.get("status") != "incomplete" for run in runs) else "incomplete",
            "replays": runs, "findings": findings,
            "evidence": sorted(path.name for path in evidence_dir.iterdir()),
            "limits": ["Only the first 20 visible form controls were probed.", "Screenshots may show information displayed by the page even though text artifacts are scrubbed."]}
