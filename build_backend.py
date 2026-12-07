"""Tiny offline PEP 517 backend for this dependency-free pure Python package."""
from __future__ import annotations

import base64
import csv
import hashlib
import io
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile

NAME = "projectmind"
VERSION = "0.1.0"
DIST = f"{NAME}-{VERSION}.dist-info"


def get_requires_for_build_wheel(config_settings=None):
    return []


def prepare_metadata_for_build_wheel(metadata_directory, config_settings=None):
    target = Path(metadata_directory) / DIST
    target.mkdir(parents=True, exist_ok=True)
    (target / "METADATA").write_text(f"Metadata-Version: 2.1\nName: {NAME}\nVersion: {VERSION}\nRequires-Python: >=3.11\nProvides-Extra: web\nProvides-Extra: spreadsheet\nProvides-Extra: mcp\nRequires-Dist: fastapi==0.142.2; extra == 'web'\nRequires-Dist: uvicorn==0.54.0; extra == 'web'\nRequires-Dist: openpyxl==3.1.5; extra == 'spreadsheet'\nRequires-Dist: mcp>=1.0,<2; extra == 'mcp'\n\n", encoding="utf-8")
    (target / "WHEEL").write_text("Wheel-Version: 1.0\nGenerator: projectmind-offline-backend\nRoot-Is-Purelib: true\nTag: py3-none-any\n", encoding="utf-8")
    return DIST


def build_wheel(wheel_directory, config_settings=None, metadata_directory=None):
    filename = f"{NAME}-{VERSION}-py3-none-any.whl"
    entries = {}
    for path in sorted(Path("src/projectmind").rglob("*")):
        if path.is_file() and (path.suffix in {".py", ".sql", ".css"}):
            entries[f"projectmind/{path.relative_to('src/projectmind').as_posix()}"] = path.read_bytes()
    entries[f"{DIST}/METADATA"] = f"Metadata-Version: 2.1\nName: {NAME}\nVersion: {VERSION}\nRequires-Python: >=3.11\nProvides-Extra: web\nProvides-Extra: spreadsheet\nProvides-Extra: mcp\nRequires-Dist: fastapi==0.142.2; extra == 'web'\nRequires-Dist: uvicorn==0.54.0; extra == 'web'\nRequires-Dist: openpyxl==3.1.5; extra == 'spreadsheet'\nRequires-Dist: mcp>=1.0,<2; extra == 'mcp'\n\n".encode()
    entries[f"{DIST}/WHEEL"] = b"Wheel-Version: 1.0\nGenerator: projectmind-offline-backend\nRoot-Is-Purelib: true\nTag: py3-none-any\n"
    entries[f"{DIST}/entry_points.txt"] = b"[console_scripts]\nprojectmind = projectmind.cli:main\n"
    record = io.StringIO(newline="")
    writer = csv.writer(record)
    for name, data in entries.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        writer.writerow((name, f"sha256={digest}", len(data)))
    writer.writerow((f"{DIST}/RECORD", "", ""))
    entries[f"{DIST}/RECORD"] = record.getvalue().encode()
    with ZipFile(Path(wheel_directory) / filename, "w", ZIP_DEFLATED) as wheel:
        for name, data in entries.items():
            wheel.writestr(name, data)
    return filename
