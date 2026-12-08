"""Per-user acknowledgement for executing code from a repository."""
from __future__ import annotations

import hashlib
import json
import os
import platform
import subprocess
from pathlib import Path


def _config_dir() -> Path:
    override = os.environ.get("PROJECTMIND_CONFIG_DIR")
    if override:
        return Path(override).expanduser().resolve()
    system = platform.system()
    if system == "Darwin":
        return Path.home() / "Library" / "Application Support" / "ProjectMind"
    if system == "Windows":
        return Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming")) / "ProjectMind"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "projectmind"


def repository_root(root: Path) -> Path:
    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], cwd=root,
        capture_output=True, text=True, check=False,
    )
    if result.returncode or not result.stdout.strip():
        raise ValueError("Cannot establish repository trust identity: run inside a committed Git repository.")
    return Path(result.stdout.strip()).resolve()


def repository_identity(root: Path) -> tuple[str, str]:
    root = repository_root(root)
    absolute = str(root)
    result = subprocess.run(
        ["git", "rev-list", "--max-parents=0", "HEAD"], cwd=root,
        capture_output=True, text=True, check=False,
    )
    commits = sorted(line.strip() for line in result.stdout.splitlines() if line.strip())
    if result.returncode or not commits:
        raise ValueError("Cannot establish repository trust identity: commit the repository first.")
    return absolute, commits[0]


def trust_file(root: Path) -> Path:
    absolute, first_commit = repository_identity(root)
    identity = hashlib.sha256(f"{absolute}\0{first_commit}".encode("utf-8")).hexdigest()
    return _config_dir() / "trust" / f"{identity}.json"


def is_trusted(root: Path) -> bool:
    absolute, first_commit = repository_identity(root)
    try:
        record = json.loads(trust_file(root).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return False
    return record == {"repository": absolute, "first_commit": first_commit, "acknowledged": True}


def record_trust(root: Path) -> Path:
    absolute, first_commit = repository_identity(root)
    destination = trust_file(root)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(
        json.dumps({"repository": absolute, "first_commit": first_commit, "acknowledged": True}, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return destination
