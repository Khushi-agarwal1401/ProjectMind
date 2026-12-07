"""Spreadsheet auditing interface; implementation awaits the optional openpyxl dependency."""
from pathlib import Path
from typing import Any


def audit_sheet(path: Path, source: Path | None = None) -> dict[str, Any]:
    raise NotImplementedError("DESIGNED ONLY: spreadsheet auditing needs openpyxl. Install the optional spreadsheet dependency when package access is available.")
