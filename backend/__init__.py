"""Backend package for the Etymology Knowledge Graph ecosystem."""

from pathlib import Path

from .vault_parser import (
    generate_index_markdown,
    parse_markdown_file,
    render_node_markdown,
    slugify_node_id,
)
from .graph_db import VaultGraphManager
from .watcher import VaultFileWatcher


def get_app_version() -> str:
    """Read current release version from root `VERSION` file (e.g. '0.9', '0.9.1', '1.0')."""
    version_file = Path(__file__).resolve().parent.parent / "VERSION"
    try:
        val = version_file.read_text(encoding="utf-8").strip()
        if val:
            return val
    except OSError:
        pass
    return "0.9"


__version__ = get_app_version()

__all__ = [
    "VaultFileWatcher",
    "VaultGraphManager",
    "__version__",
    "generate_index_markdown",
    "get_app_version",
    "parse_markdown_file",
    "render_node_markdown",
    "slugify_node_id",
]
