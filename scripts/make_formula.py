#!/usr/bin/env python3
"""Render a Homebrew tap formula from verified release metadata."""

from __future__ import annotations

import argparse
import re
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "packaging/homebrew/projectmind.rb.tmpl"
PLACEHOLDERS = ("youruser", "yourname", "placeholder", "example.com", "example.org", "changeme", "<", ">", "...")


def validate(version: str, url: str, checksum: str, python_formula: str, homepage: str) -> None:
    for label, value in (("version", version), ("url", url), ("sha256", checksum),
                         ("python-formula", python_formula), ("homepage", homepage)):
        if any(token in value.casefold() for token in PLACEHOLDERS):
            raise ValueError(f"{label} contains a placeholder value")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise ValueError("--version must be stable semantic version X.Y.Z")
    parsed = urlparse(url)
    if (parsed.scheme != "https" or parsed.hostname != "files.pythonhosted.org" or
            not parsed.path.startswith("/packages/") or not parsed.path.endswith(f"/projectmind_cli-{version}.tar.gz")):
        raise ValueError("--url must be the published PyPI sdist URL for projectmind-cli and this version")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", checksum):
        raise ValueError("--sha256 must contain exactly 64 hexadecimal digits")
    if not re.fullmatch(r"python(?:@\d+\.\d+)?", python_formula):
        raise ValueError("--python-formula must be python or python@MAJOR.MINOR")
    site = urlparse(homepage)
    if site.scheme != "https" or not site.hostname or site.username or site.password:
        raise ValueError("--homepage must be an HTTPS URL without embedded credentials")


def render(version: str, url: str, checksum: str, python_formula: str, homepage: str) -> str:
    validate(version, url, checksum, python_formula, homepage)
    replacements = {"__VERSION__": version, "__SDIST_URL__": url, "__SHA256__": checksum,
                    "__PYTHON_FORMULA__": python_formula, "__HOMEPAGE__": homepage}
    result = TEMPLATE.read_text(encoding="utf-8")
    for key, value in replacements.items():
        result = result.replace(key, value)
    if re.search(r"__[A-Z_]+__", result):
        raise ValueError("formula template has an unfilled field")
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--version", required=True)
    parser.add_argument("--url", required=True)
    parser.add_argument("--sha256", required=True)
    parser.add_argument("--python-formula", required=True)
    parser.add_argument("--homepage", required=True)
    parser.add_argument("--out", type=Path, default=Path("dist/homebrew/projectmind.rb"))
    args = parser.parse_args(argv)
    try:
        content = render(args.version, args.url, args.sha256, args.python_formula, args.homepage)
    except ValueError as exc:
        parser.error(str(exc))
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(content, encoding="utf-8")
    print(f"Generated {args.out.resolve()}")
    print("For a tap repository named homebrew-tap, put it at homebrew-tap/Formula/projectmind.rb.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
