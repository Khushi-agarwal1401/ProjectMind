#!/usr/bin/env python3
"""Check whether a normalized name currently exists on PyPI."""

from __future__ import annotations

import json
import re
import sys
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def check(name: str) -> tuple[str, str]:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,199}", name):
        raise ValueError("NAME must be a valid PyPI project-name candidate")
    request = Request(f"https://pypi.org/pypi/{name}/json", headers={"User-Agent": "projectmind-name-check/1"})
    try:
        with urlopen(request, timeout=8) as response:
            json.load(response)
        return "taken", "PyPI returned 200; this name is already registered."
    except HTTPError as exc:
        if exc.code == 404:
            return "looks-free", "PyPI returned 404; the name looks free at check time."
        return "unknown", f"PyPI returned HTTP {exc.code}; availability is unknown."
    except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        return "unknown", f"Network or response failure ({type(exc).__name__}); availability is unknown."


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print("Usage: python scripts/check_name.py NAME", file=sys.stderr)
        return 2
    try:
        state, detail = check(args[0])
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"{args[0]}: {state} — {detail}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
