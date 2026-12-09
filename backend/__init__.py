"""Backend package for the Etymology Knowledge Graph ecosystem."""

from .vault_parser import (
    generate_index_markdown,
    parse_markdown_file,
    render_node_markdown,
    slugify_node_id,
)
from .graph_db import VaultGraphManager
from .watcher import VaultFileWatcher

__all__ = [
    "VaultFileWatcher",
    "VaultGraphManager",
    "generate_index_markdown",
    "parse_markdown_file",
    "render_node_markdown",
    "slugify_node_id",
]
