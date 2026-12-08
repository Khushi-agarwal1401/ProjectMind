"""Read-only stdio MCP tools for ProjectMind local records."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable

from .contracts import load_contract


def _reports(root: Path) -> list[dict]:
    output = []
    runs = root / ".projectmind" / "runs"
    if runs.exists():
        for path in sorted(runs.glob("*/report.json")):
            try:
                output.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, json.JSONDecodeError):
                continue
    return sorted(output, key=lambda report: (report.get("created_at", ""), report.get("run_id", "")))


def read_tools(root: Path) -> dict[str, Callable]:
    """Return pure read-only handlers; useful for MCP and offline tests."""
    project = root.resolve()

    def get_contract() -> dict:
        path = project / ".projectmind" / "contract.toml"
        return load_contract(path) if path.is_file() else {"status": "missing", "path": ".projectmind/contract.toml"}

    def list_runs(limit: int = 50) -> list[dict]:
        count = max(0, min(200, int(limit)))
        reports = _reports(project)
        selected = reports[-count:] if count else []
        return [{"run_id": item.get("run_id"), "created_at": item.get("created_at"), "head": item.get("head"),
                 "trust_grade": item.get("trust_grade"), "gate": (item.get("gate") or {}).get("verdict")}
                for item in selected]

    def get_verification_status() -> dict:
        items = _reports(project)
        if not items:
            return {"status": "missing", "reason": "No stored verification runs."}
        latest = items[-1]
        return {"run_id": latest.get("run_id"), "trust_grade": latest.get("trust_grade"),
                "gate": latest.get("gate"), "criteria": latest.get("criteria", {})}

    def get_failure_details(run_id: str) -> dict:
        for item in _reports(project):
            if item.get("run_id") == run_id:
                return {"run_id": run_id, "flags": item.get("flags", []),
                        "regressions": (item.get("tests") or {}).get("regressions", []),
                        "criteria": item.get("criteria", {}), "review_queue": item.get("review_queue", []),
                        "evidence": item.get("behavior_evidence_dir")}
        return {"status": "missing", "reason": f"No report for run {run_id}."}

    return {"get_contract": get_contract, "get_verification_status": get_verification_status,
            "get_failure_details": get_failure_details, "list_runs": list_runs}


def create_server(root: Path):
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as exc:
        raise RuntimeError("MCP server needs the official Python MCP SDK; install with: python -m pip install 'projectmind-cli[mcp]'.") from exc
    server = FastMCP("ProjectMind")
    for name, handler in read_tools(root).items():
        server.tool(name=name, description=f"Read-only ProjectMind {name.replace('_', ' ')}")(handler)
    return server
