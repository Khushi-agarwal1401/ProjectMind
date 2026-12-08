"""ProjectMind deterministic change verification."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("projectmind-cli")
except PackageNotFoundError:  # Source checkout and zipapp fallback.
    from ._version import __version__

REPORT_SCHEMA_VERSION = 1
