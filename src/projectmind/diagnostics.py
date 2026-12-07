"""Safe SQLite backups and opt-in, source-free diagnostic bundles."""
from __future__ import annotations

import re
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

from .engine import canonical_json

SECRET = re.compile(r"(?i)(\b(?:api[_-]?key|access[_-]?token|password|secret|authorization)\b\s*[:=]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;]+)")
BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/=-]+")


def sqlite_backup(source: Path, destination: Path) -> dict[str, str]:
    if not source.is_file():
        raise FileNotFoundError(f"Database not found: {source}")
    if destination.exists():
        raise FileExistsError(f"Backup destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with closing(sqlite3.connect(source)) as src, closing(sqlite3.connect(destination)) as dst:
            src.backup(dst)
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    return {"source": str(source), "backup": str(destination), "method": "sqlite-backup-api"}


def _scrub(text: str) -> str:
    text = SECRET.sub(r"\1[REDACTED]", text)
    return BEARER.sub("Bearer [REDACTED]", text)


def create_debug_bundle(root: Path, destination: Path) -> dict[str, object]:
    state = root / ".projectmind"
    if not state.is_dir():
        raise FileNotFoundError("No .projectmind state exists; run projectmind init first.")
    if destination.exists():
        raise FileExistsError(f"Bundle destination already exists: {destination}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    included: list[str] = []
    with zipfile.ZipFile(destination, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        for relative in (Path("contract.toml"), Path("knowledge.json"), Path("approved.json")):
            path = state / relative
            if path.is_file():
                try:
                    content = _scrub(path.read_text(encoding="utf-8"))
                except UnicodeDecodeError:
                    continue
                bundle.writestr(f".projectmind/{relative.as_posix()}", content)
                included.append(relative.as_posix())
        runs = state / "runs"
        if runs.is_dir():
            for path in sorted(runs.rglob("report.json")):
                try:
                    content = _scrub(path.read_text(encoding="utf-8"))
                except (OSError, UnicodeDecodeError):
                    continue
                relative = path.relative_to(state).as_posix()
                bundle.writestr(f".projectmind/{relative}", content)
                included.append(relative)
        bundle.writestr("diagnostic.json", canonical_json({"note": "Repository source, databases, tokens and browser evidence are excluded.",
                                                           "secret_patterns_scrubbed": ["credential-like key/value pairs", "Bearer tokens"]}))
    return {"bundle": str(destination), "files": sorted(included), "source_included": False, "secrets_scrubbed": True}
