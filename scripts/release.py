#!/usr/bin/env python3
"""Build and verify local ProjectMind release artifacts. This script never uploads."""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tarfile
import tomllib
import venv
from pathlib import Path
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"
DISTRIBUTION_NAME = "projectmind-cli"
DISTRIBUTION_FILE_STEM = DISTRIBUTION_NAME.replace("-", "_")
EXPECTED_DATA_SUFFIXES = {".sql", ".css"}


def run(argv: list[str], *, cwd: Path, env: dict[str, str] | None = None) -> None:
    print("$ " + " ".join(str(part) for part in argv), flush=True)
    subprocess.run(argv, cwd=cwd, env=env, check=True)


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def version_info() -> tuple[str, str]:
    metadata = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    project_version = (ROOT / "src/projectmind/_version.py").read_text(encoding="utf-8")
    match = re.search(r'^__version__\s*=\s*["\']([^"\']+)["\']\s*$', project_version, re.M)
    if not match:
        raise RuntimeError("src/projectmind/_version.py has no literal __version__")
    version = match.group(1)
    if metadata["project"]["name"] != DISTRIBUTION_NAME:
        raise RuntimeError(f"pyproject project name must be {DISTRIBUTION_NAME}")
    if not re.fullmatch(r"\d+\.\d+\.\d+", version):
        raise RuntimeError(f"version must be stable semver X.Y.Z: {version}")
    return version, "v" + version


def require_clean_tree() -> None:
    result = subprocess.run(["git", "status", "--porcelain"], cwd=ROOT, check=True,
                            capture_output=True, text=True)
    if result.stdout.strip():
        raise RuntimeError("release requires a clean git tree; commit or discard changes first")


def build_pair(output: Path) -> tuple[Path, Path]:
    output.mkdir(parents=True, exist_ok=True)
    run([sys.executable, "-m", "build", "--no-isolation", "--sdist", "--wheel", "--outdir", str(output)], cwd=ROOT)
    sdists, wheels = sorted(output.glob("*.tar.gz")), sorted(output.glob("*.whl"))
    if len(sdists) != 1 or len(wheels) != 1:
        raise RuntimeError("build must produce exactly one sdist and one wheel")
    return sdists[0], wheels[0]


def build_zipapp(wheel: Path, output: Path) -> Path:
    run([sys.executable, str(ROOT / "scripts/build_zipapp.py"), "--wheel", str(wheel), "--out", str(output)], cwd=ROOT)
    return output


def verify_wheel(wheel: Path) -> list[str]:
    expected = {"projectmind/__init__.py", "projectmind/cli.py", "projectmind/__main__.py",
                "projectmind/assets/SKILL.md", "projectmind/migrations/001.sql",
                "projectmind/migrations/002.sql", "projectmind/static/tokens.css"}
    with ZipFile(wheel) as archive:
        contents = set(archive.namelist())
        actual_code = {path.relative_to(ROOT / "src").as_posix() for path in (ROOT / "src/projectmind").rglob("*")
                       if path.is_file() and path.suffix == ".py"}
        missing = sorted(expected.difference(contents) | actual_code.difference(contents))
        if missing:
            raise RuntimeError("wheel is missing runtime files: " + ", ".join(missing))
        runtime = sorted(item for item in contents if item.startswith("projectmind/") and
                         (item.endswith(".py") or Path(item).suffix in EXPECTED_DATA_SUFFIXES or item.endswith("SKILL.md")))
    print("Wheel runtime files verified:")
    for item in runtime:
        print("  " + item)
    return runtime


def venv_python(environment: Path) -> Path:
    return environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def smoke_wheel(wheel: Path, name: str) -> None:
    with tempfile.TemporaryDirectory(prefix=f"projectmind-{name}-") as temporary:
        temporary_path = Path(temporary)
        environment = temporary_path / "venv"
        outside = temporary_path / "outside"
        outside.mkdir()
        venv.EnvBuilder(with_pip=True).create(environment)
        python = venv_python(environment)
        run([str(python), "-m", "pip", "install", "--no-deps", str(wheel)], cwd=outside)
        executable = environment / ("Scripts/projectmind.exe" if os.name == "nt" else "bin/projectmind")
        run([str(executable), "--version"], cwd=outside)
        run([str(executable), "doctor"], cwd=outside)
        # The existing CLI accepts the demo scenario as a positional name.
        run([str(executable), "demo", "strong"], cwd=outside)
        run([str(python), "-m", "projectmind", "--version"], cwd=outside)
        location = subprocess.run([str(python), "-c", "import pathlib, projectmind; print(pathlib.Path(projectmind.__file__).resolve())"],
                                 cwd=outside, check=True, capture_output=True, text=True).stdout.strip()
        if location.startswith(str(ROOT.resolve())):
            raise RuntimeError(f"{name} import came from the source checkout: {location}")
        print(f"  {name} import resolved outside checkout: {location}")


def smoke_zipapp(zipapp: Path) -> None:
    expected_data = {"projectmind/assets/SKILL.md", "projectmind/migrations/001.sql",
                     "projectmind/migrations/002.sql", "projectmind/static/tokens.css"}
    with ZipFile(zipapp) as archive:
        missing = sorted(expected_data.difference(archive.namelist()))
    if missing:
        raise RuntimeError("zipapp is missing runtime data: " + ", ".join(missing))
    print("Zipapp runtime data verified: " + ", ".join(sorted(expected_data)))
    with tempfile.TemporaryDirectory(prefix="projectmind-zipapp-") as temporary:
        outside = Path(temporary)
        for args in (("--version",), ("doctor",), ("demo", "strong")):
            run([sys.executable, str(zipapp), *args], cwd=outside)


def unpack_sdist(sdist: Path, destination: Path) -> Path:
    destination.mkdir(parents=True, exist_ok=True)
    with tarfile.open(sdist, "r:gz") as archive:
        members = sorted(archive.getmembers(), key=lambda member: member.name)
        for member in members:
            relative = Path(member.name)
            if relative.is_absolute() or ".." in relative.parts or not (member.isdir() or member.isfile()):
                raise RuntimeError(f"unsafe sdist member: {member.name}")
            target = destination / relative
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            source = archive.extractfile(member)
            if source is None:
                raise RuntimeError(f"cannot read sdist member: {member.name}")
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(source.read())
    roots = [path for path in destination.iterdir() if path.is_dir()]
    if len(roots) != 1:
        raise RuntimeError("sdist must contain one top-level source directory")
    return roots[0]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tag", help="expected release tag (defaults to vX.Y.Z from package version)")
    parser.add_argument("--dry-run", action="store_true", help="explicitly confirm local-only release preparation (the default)")
    args = parser.parse_args(argv)
    try:
        require_clean_tree()
        version, expected_tag = version_info()
        tag = args.tag or expected_tag
        if tag != expected_tag:
            raise RuntimeError(f"release tag {tag!r} does not match package version; expected {expected_tag}")
        print(f"Version {version}; expected tag {tag}; dry-run only (no upload or publish step exists).")
        run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=ROOT)

        DIST.mkdir(exist_ok=True)
        for name in ("SHA256SUMS", "projectmind.pyz", "install.sh", "uninstall.sh", "install.ps1", "uninstall.ps1"):
            (DIST / name).unlink(missing_ok=True)
        for pattern in ("projectmind-*.whl", "projectmind-*.tar.gz",
                        f"{DISTRIBUTION_FILE_STEM}-*.whl", f"{DISTRIBUTION_FILE_STEM}-*.tar.gz"):
            for stale in DIST.glob(pattern):
                stale.unlink()
        with tempfile.TemporaryDirectory(prefix="projectmind-release-") as temporary:
            stages = [Path(temporary) / "first", Path(temporary) / "second"]
            first_sdist, first_wheel = build_pair(stages[0])
            second_sdist, second_wheel = build_pair(stages[1])
            first_zipapp = build_zipapp(first_wheel, stages[0] / "projectmind.pyz")
            second_zipapp = build_zipapp(second_wheel, stages[1] / "projectmind.pyz")
            print("Reproducibility (same environment, two builds):")
            for label, left, right in (("wheel", first_wheel, second_wheel), ("sdist", first_sdist, second_sdist),
                                       ("zipapp", first_zipapp, second_zipapp)):
                same = sha256(left) == sha256(right)
                print(f"  {label}: {'reproducible' if same else 'not reproducible'}")
            verify_wheel(first_wheel)
            sdist, wheel, zip_path = DIST / first_sdist.name, DIST / first_wheel.name, DIST / "projectmind.pyz"
            shutil.copy2(first_sdist, sdist)
            shutil.copy2(first_wheel, wheel)
            build_zipapp(wheel, zip_path)
            for name in ("install.sh", "uninstall.sh", "install.ps1", "uninstall.ps1"):
                shutil.copy2(ROOT / "scripts" / name, DIST / name)

            smoke_wheel(wheel, "wheel")
            # Rebuild the sdist into a wheel using the pinned backend, then install that
            # wheel in isolation; no source checkout is on the import path.
            sdist_tree = unpack_sdist(sdist, Path(temporary) / "sdist-tree")
            sdist_wheel_dir = Path(temporary) / "sdist-wheel"
            run([sys.executable, "-m", "build", "--no-isolation", "--wheel", "--outdir", str(sdist_wheel_dir), str(sdist_tree)], cwd=Path(temporary))
            derived = next(sdist_wheel_dir.glob("*.whl"))
            smoke_wheel(derived, "sdist")
            smoke_zipapp(zip_path)

        checksum_file = DIST / "SHA256SUMS"
        artifacts = sorted([path for path in DIST.iterdir() if path.suffix in {".whl", ".pyz", ".sh", ".ps1"} or path.name.endswith(".tar.gz")])
        checksum_file.write_text("".join(f"{sha256(path)}  {path.name}\n" for path in artifacts), encoding="utf-8")
        print("Artifacts:")
        for path in [*artifacts, checksum_file]:
            print(f"  {path.name}  {path.stat().st_size} bytes  sha256={sha256(path)}")
        print("Maintainer checklist (manual; no account action was performed):")
        print(f"  1. Confirm the PyPI project name {DISTRIBUTION_NAME} is available and register its pending publishers.")
        print("  2. Register GitHub trusted publishers for the testpypi and pypi environments.")
        print("  3. Install and smoke-test on TestPyPI before approving the pypi environment.")
        print(f"  4. Push the {tag} version tag after reviewing these artifacts.")
        print("  5. Copy the published sdist URL and matching SHA256 into the homebrew-tap Formula/projectmind.rb.")
        print("  6. Create the GitHub release and attach the sdist, wheel, zipapp, installers, and SHA256SUMS.")
        return 0
    except (OSError, RuntimeError, subprocess.CalledProcessError, StopIteration) as exc:
        print(f"release: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
