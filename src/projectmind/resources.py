"""Read package assets through importlib.resources (including zipapps)."""

from importlib.resources import files


def read_text(*parts: str) -> str:
    return files("projectmind").joinpath(*parts).read_text(encoding="utf-8")
