"""Background 2-Way File Watcher for `vault/nodes/**/*.md`, queue, and agent activity.

Polls filesystem `(mtime_ns, size)` signatures every `poll_interval` seconds (default `1.0s`),
ignores self-writes made by the local `VaultGraphManager` instance, and immediately syncs
external edits (Notepad, VS Code, Obsidian, Google Drive sync, or separate MCP Server processes)
into SQLite and live SSE listeners.
"""

from __future__ import annotations

from pathlib import Path
import threading
from typing import Any, Callable

from .graph_db import VaultGraphManager


def _stat_sig(path: Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


class VaultFileWatcher:
    """Daemon polling file watcher keeping SQLite and SSE clients synchronized with `vault/`."""

    def __init__(
        self,
        manager: VaultGraphManager,
        on_event: Callable[[str, Any], None] | None = None,
        poll_interval: float = 1.0,
    ) -> None:
        self.manager = manager
        self.on_event = on_event
        self.poll_interval = max(0.1, float(poll_interval))

        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._state_lock = threading.Lock()

        self._md_snapshot: dict[str, tuple[Path, int, int]] = {}
        self._queue_sig: tuple[int, int] | None = None
        self._activity_sig: tuple[int, int] | None = None

        if self.on_event is not None:
            self.manager.add_event_listener(self.on_event)

        self.prime_snapshot()

    @property
    def queue_path(self) -> Path:
        return self.manager.vault_dir / "queue" / "pending_words.json"

    @property
    def activity_path(self) -> Path:
        return self.manager.vault_dir / "logs" / "agent_activity.json"

    def _iter_markdown_files(self) -> list[Path]:
        nodes_root = self.manager.vault_dir / "nodes"
        if not nodes_root.is_dir():
            return []
        files: list[Path] = []
        for p in nodes_root.rglob("*.md"):
            if p.name.startswith(".") or p.name.endswith(".tmp"):
                continue
            if p.is_file():
                files.append(p)
        return files

    def prime_snapshot(self) -> None:
        """Capture current disk state so startup does not emit spurious change events."""
        with self._state_lock:
            snap: dict[str, tuple[Path, int, int]] = {}
            for md_path in self._iter_markdown_files():
                resolved = md_path.resolve()
                sig = _stat_sig(resolved)
                if sig is not None:
                    snap[str(resolved)] = (resolved, sig[0], sig[1])
            self._md_snapshot = snap
            self._queue_sig = _stat_sig(self.queue_path)
            self._activity_sig = _stat_sig(self.activity_path)

    def scan_once(self) -> list[tuple[str, Any]]:
        """Execute a single filesystem poll cycle and sync any external changes.

        Returns a list of `(event_type, payload)` tuples detected during this scan.
        """
        detected: list[tuple[str, Any]] = []
        with self._state_lock:
            current_md: dict[str, tuple[Path, int, int]] = {}
            for md_path in self._iter_markdown_files():
                resolved = md_path.resolve()
                sig = _stat_sig(resolved)
                if sig is not None:
                    current_md[str(resolved)] = (resolved, sig[0], sig[1])

            old_keys = set(self._md_snapshot.keys())
            new_keys = set(current_md.keys())

            # 1. Externally deleted .md files
            for removed_key in sorted(old_keys - new_keys):
                old_path, _, _ = self._md_snapshot.pop(removed_key)
                if self.manager.is_recent_self_write(old_path, -1, -1):
                    continue
                try:
                    deleted_id = self.manager.handle_deleted_file(old_path)
                    if deleted_id:
                        detected.append(("node_deleted", {"node_id": deleted_id, "source": "watcher"}))
                except Exception:
                    pass

            # 2. Externally created or modified .md files
            for key in sorted(new_keys):
                path_obj, mtime_ns, size = current_md[key]
                prev = self._md_snapshot.get(key)
                if prev is not None and prev[1] == mtime_ns and prev[2] == size:
                    continue
                self._md_snapshot[key] = (path_obj, mtime_ns, size)
                if self.manager.is_recent_self_write(path_obj, mtime_ns, size):
                    continue
                try:
                    synced = self.manager.sync_single_file(path_obj)
                    if synced:
                        detected.append(
                            (
                                "node_updated",
                                {
                                    "node_id": synced["id"],
                                    "title": synced["title"],
                                    "type": synced["type"],
                                    "source": "watcher",
                                },
                            )
                        )
                except Exception:
                    pass

            # 3. External updates to pending_words.json (e.g. from MCP Server process)
            q_sig = _stat_sig(self.queue_path)
            if q_sig != self._queue_sig:
                self._queue_sig = q_sig
                if q_sig is not None and not self.manager.is_recent_self_write(
                    self.queue_path, q_sig[0], q_sig[1]
                ):
                    items = self.manager.list_queue()
                    payload = {"items": items, "source": "watcher"}
                    self.manager.emit_event("queue_updated", payload)
                    detected.append(("queue_updated", payload))

            # 4. External updates to agent_activity.json (e.g. from MCP Server process)
            a_sig = _stat_sig(self.activity_path)
            if a_sig != self._activity_sig:
                self._activity_sig = a_sig
                if a_sig is not None and not self.manager.is_recent_self_write(
                    self.activity_path, a_sig[0], a_sig[1]
                ):
                    recent = self.manager.get_agent_activity(25)
                    payload = {
                        "latest": recent[0] if recent else None,
                        "activity": recent,
                        "source": "watcher",
                    }
                    self.manager.emit_event("agent_activity", payload)
                    detected.append(("agent_activity", payload))

        return detected

    def _run_loop(self) -> None:
        while not self._stop_event.wait(self.poll_interval):
            try:
                self.scan_once()
            except Exception:
                pass

    def start(self) -> None:
        """Start the background watcher thread if not already running."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self.prime_snapshot()
        self._thread = threading.Thread(
            target=self._run_loop,
            name="VaultFileWatcher",
            daemon=True,
        )
        self._thread.start()

    def stop(self, timeout: float = 3.0) -> None:
        """Stop the background watcher thread cleanly."""
        self._stop_event.set()
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=timeout)
        self._thread = None
