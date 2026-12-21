"""MCP Server package for the Etymology Knowledge Graph."""

from pathlib import Path


def _read_version() -> str:
    version_file = Path(__file__).resolve().parent.parent / "VERSION"
    try:
        val = version_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    except OSError:
        pass
    return "0.9"


__version__ = _read_version()
