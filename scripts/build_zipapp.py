#!/usr/bin/env python3
"""Build a deterministic, dependency-free zipapp from a built wheel."""

from __future__ import annotations

import argparse
import os
import tempfile
import zipapp
from pathlib import Path, PurePosixPath
from zipfile import ZipFile

FIXED_TIME = 315532800  # 1980-01-01 UTC, the earliest ZIP timestamp.
ENTRY_POINT = "from projectmind.cli import main\nraise SystemExit(main())\n"


def build(wheel: Path, output: Path) -> Path:
    wheel = wheel.resolve()
    output = output.resolve()
    if not wheel.is_file() or wheel.suffix != ".whl":
        raise ValueError(f"wheel not found: {wheel}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="projectmind-pyz-") as temporary:
        stage = Path(temporary)
        with ZipFile(wheel) as archive:
            for member in sorted(archive.namelist()):
                relative = PurePosixPath(member)
                if relative.is_absolute() or ".." in relative.parts:
                    raise ValueError(f"unsafe wheel member: {member}")
                if member.endswith("/") or member.endswith("/RECORD"):
                    continue
                if not (member.startswith("projectmind/") or ".dist-info/" in member):
                    continue
                destination = stage.joinpath(*relative.parts)
                destination.parent.mkdir(parents=True, exist_ok=True)
                destination.write_bytes(archive.read(member))
        (stage / "__main__.py").write_text(ENTRY_POINT, encoding="utf-8", newline="\n")
        for path in sorted(stage.rglob("*")):
            if path.is_file():
                os.utime(path, (FIXED_TIME, FIXED_TIME))
        zipapp.create_archive(stage, output, interpreter="/usr/bin/env python3", compressed=False)
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wheel", required=True, type=Path)
    parser.add_argument("--out", type=Path, default=Path("dist/projectmind.pyz"))
    args = parser.parse_args(argv)
    result = build(args.wheel, args.out)
    print(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
