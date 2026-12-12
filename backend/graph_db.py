"""SQLite 3 + FTS5 Graph Database & Vault Synchronizer (`VaultGraphManager`).

Provides thread-safe CRUD, sub-10ms FTS5 + fuzzy/phonetic search, bidirectional
1-2 hop subgraph traversal, smart deletion with shared-morpheme preservation and
orphan detection, Karpathy Wiki `index.md` + `graph-snapshot.json` generation,
and atomic pending-queue / agent-activity persistence.
"""

from __future__ import annotations

from collections import deque
import difflib
import json
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from typing import Any, Callable

from .allomorphs import (
    get_canonical_morpheme_info,
    merge_canonical_variants,
    resolve_allomorph_query,
)
from .vault_parser import (
    MORPHEME_TYPES,
    NODE_TYPE_FOLDERS,
    VALID_NODE_TYPES,
    extract_wikilink_ids,
    generate_index_markdown,
    get_node_relative_path,
    infer_type_from_id,
    normalize_node_dict,
    normalize_node_type,
    now_iso,
    parse_markdown_file,
    parse_markdown_text,
    render_node_markdown,
    slugify_node_id,
    strip_dead_wikilinks,
)

VALID_QUEUE_STATUSES: frozenset[str] = frozenset(
    {
        "queued",
        "analyzing_etymology",
        "fetching_open_media",
        "generating_ai_image",
        "linking_graph",
        "completed",
        "error",
    }
)

ACTIVE_QUEUE_STATUSES: frozenset[str] = frozenset(
    {
        "queued",
        "analyzing_etymology",
        "fetching_open_media",
        "generating_ai_image",
        "linking_graph",
    }
)

STRUCTURAL_RELATIONS: frozenset[str] = frozenset(
    {
        "HAS_PREFIX",
        "HAS_ROOT",
        "HAS_SUFFIX",
        "USES_PARTICLE",
        "COMPOSED_OF_WORD",
    }
)

SEARCH_STOPWORDS: frozenset[str] = frozenset(
    {"a", "an", "the", "of", "at", "to", "in", "on", "for", "with", "and", "or", "by"}
)


def _phonetic_key(text: str) -> str:
    """Lightweight English phonetic normalization key for Voice Search near-misses."""
    s = re.sub(r"[^a-z0-9]", "", text.lower())
    if not s:
        return ""
    replacements = (
        ("ph", "f"),
        ("gh", "g"),
        ("kn", "n"),
        ("wr", "r"),
        ("wh", "w"),
        ("tion", "shn"),
        ("sion", "shn"),
        ("cious", "shs"),
        ("tious", "shs"),
        ("ck", "k"),
        ("qu", "kw"),
        ("ee", "i"),
        ("ea", "i"),
        ("oo", "u"),
        ("ou", "u"),
    )
    for src, dst in replacements:
        s = s.replace(src, dst)
    s = s.replace("c", "k").replace("y", "i").replace("z", "s")
    # Collapse consecutive duplicate letters
    collapsed: list[str] = []
    for ch in s:
        if not collapsed or collapsed[-1] != ch:
            collapsed.append(ch)
    result = "".join(collapsed)
    # Keep leading vowel if word starts with vowel, strip interior vowels if long enough
    if len(result) > 4:
        result = result[0] + re.sub(r"[aeiou]", "", result[1:])
    return result


def _public_node(node: dict[str, Any], include_raw: bool = True) -> dict[str, Any]:
    """Return a clean copy of a node dict without private `_` helper fields."""
    out = {k: v for k, v in node.items() if not k.startswith("_")}
    if not include_raw:
        out.pop("raw_markdown", None)
    return out


class VaultGraphManager:
    """Thread-safe SQLite + Markdown Vault Knowledge Graph Engine."""

    def __init__(self, vault_dir: Path | str, db_path: Path | str | None = None) -> None:
        self.vault_dir: Path = Path(vault_dir).resolve()
        if db_path is not None:
            self.db_path = Path(db_path).resolve()
        elif self.vault_dir.name.lower() == "vault":
            self.db_path = (self.vault_dir.parent / ".cache" / "etymology_graph.sqlite").resolve()
        else:
            self.db_path = (self.vault_dir / ".cache" / "etymology_graph.sqlite").resolve()

        self._lock = threading.RLock()
        self._event_listeners: list[Callable[[str, Any], None]] = []
        # Maps resolved file path -> (mtime_ns, size, recorded_monotonic_ts)
        self._self_writes: dict[str, tuple[int, int, float]] = {}

        self.ensure_vault_dirs()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

        # Auto-hydrate or reconcile SQLite if DB is empty or `.md` files changed while offline
        with self._lock:
            row = self._conn.execute("SELECT COUNT(*) AS cnt FROM nodes").fetchone()
            existing_count = int(row["cnt"]) if row else 0
            nodes_root = self.vault_dir / "nodes"
            if nodes_root.is_dir():
                disk_mds = [
                    p
                    for p in nodes_root.rglob("*.md")
                    if not p.name.startswith(".") and not p.name.endswith(".tmp") and p.is_file()
                ]
                if disk_mds:
                    needs_resync = existing_count == 0 or len(disk_mds) != existing_count
                    if not needs_resync:
                        try:
                            db_mtime_ns = self.db_path.stat().st_mtime_ns
                            latest_md_ns = max(p.stat().st_mtime_ns for p in disk_mds)
                            if latest_md_ns > db_mtime_ns:
                                needs_resync = True
                        except OSError:
                            needs_resync = True
                    if needs_resync:
                        self.sync_all_from_vault()

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    # ------------------------------------------------------------------
    # Event listener & Self-write suppression hooks (for SSE & Watcher)
    # ------------------------------------------------------------------

    def add_event_listener(self, callback: Callable[[str, Any], None]) -> None:
        """Register an in-process listener `callback(event_type, payload)`."""
        with self._lock:
            if callback not in self._event_listeners:
                self._event_listeners.append(callback)

    def remove_event_listener(self, callback: Callable[[str, Any], None]) -> None:
        with self._lock:
            if callback in self._event_listeners:
                self._event_listeners.remove(callback)

    def emit_event(self, event_type: str, payload: Any) -> None:
        """Broadcast an event to all registered in-process listeners (e.g., SSE clients)."""
        with self._lock:
            listeners = list(self._event_listeners)
        for listener in listeners:
            try:
                listener(event_type, payload)
            except Exception:
                pass

    def _emit_event(self, event_type: str, payload: Any) -> None:
        self.emit_event(event_type, payload)

    def record_self_write(self, path: Path) -> None:
        """Record a path written or unlinked by VaultGraphManager to prevent Watcher echo loops."""
        key = str(Path(path).resolve())
        try:
            st = Path(path).stat()
            sig = (st.st_mtime_ns, st.st_size, time.monotonic())
        except OSError:
            sig = (-1, -1, time.monotonic())
        with self._lock:
            self._self_writes[key] = sig
            # Prune old entries (> 30s)
            cutoff = time.monotonic() - 30.0
            stale = [k for k, v in self._self_writes.items() if v[2] < cutoff]
            for k in stale:
                self._self_writes.pop(k, None)

    def is_recent_self_write(self, path: Path, mtime_ns: int = -1, size: int = -1) -> bool:
        """Check whether an observed filesystem stat matches a recent manager write."""
        key = str(Path(path).resolve())
        with self._lock:
            entry = self._self_writes.get(key)
        if not entry:
            return False
        rec_mtime, rec_size, rec_ts = entry
        age = time.monotonic() - rec_ts
        if mtime_ns == -1:
            return rec_mtime == -1 and age < 10.0
        return rec_mtime == mtime_ns and rec_size == size and age < 30.0

    def _atomic_write_text(self, target_path: Path, content: str) -> None:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = target_path.with_name(f".{target_path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
        tmp_path.write_text(content, encoding="utf-8")
        os.replace(tmp_path, target_path)
        self.record_self_write(target_path)

    def _safe_unlink(self, target_path: Path) -> bool:
        try:
            if target_path.is_file():
                target_path.unlink()
                self.record_self_write(target_path)
                return True
        except OSError:
            pass
        return False

    # ------------------------------------------------------------------
    # Directory & SQLite Schema Initialization
    # ------------------------------------------------------------------

    def ensure_vault_dirs(self) -> None:
        """Create canonical `vault/` subdirectories and JSON state files if missing."""
        subdirs = [
            "nodes/words",
            "nodes/phrases",
            "nodes/prefixes",
            "nodes/roots",
            "nodes/suffixes",
            "nodes/particles",
            "assets/images",
            "assets/audio",
            "queue",
            "logs",
        ]
        for rel in subdirs:
            (self.vault_dir / rel).mkdir(parents=True, exist_ok=True)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)

        queue_file = self.vault_dir / "queue" / "pending_words.json"
        if not queue_file.exists():
            self._atomic_write_text(queue_file, "[]\n")

        activity_file = self.vault_dir / "logs" / "agent_activity.json"
        if not activity_file.exists():
            self._atomic_write_text(activity_file, "[]\n")

        index_file = self.vault_dir / "index.md"
        if not index_file.exists():
            self._atomic_write_text(index_file, generate_index_markdown([]))

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute("PRAGMA synchronous=NORMAL;")
            cur.execute("PRAGMA temp_store=MEMORY;")
            cur.executescript(
                """
                CREATE TABLE IF NOT EXISTS nodes (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL,
                    title TEXT NOT NULL,
                    title_lower TEXT NOT NULL,
                    core_meaning TEXT NOT NULL DEFAULT '',
                    origin TEXT NOT NULL DEFAULT '',
                    formula TEXT NOT NULL DEFAULT '',
                    image TEXT NOT NULL DEFAULT '',
                    image_caption TEXT NOT NULL DEFAULT '',
                    file_path TEXT NOT NULL,
                    updated_at TEXT NOT NULL DEFAULT '',
                    prefixes_json TEXT NOT NULL DEFAULT '[]',
                    roots_json TEXT NOT NULL DEFAULT '[]',
                    suffixes_json TEXT NOT NULL DEFAULT '[]',
                    particles_json TEXT NOT NULL DEFAULT '[]',
                    core_words_json TEXT NOT NULL DEFAULT '[]',
                    related_json TEXT NOT NULL DEFAULT '[]',
                    meanings_json TEXT NOT NULL DEFAULT '[]',
                    examples_json TEXT NOT NULL DEFAULT '[]',
                    tags_json TEXT NOT NULL DEFAULT '[]',
                    variants_json TEXT NOT NULL DEFAULT '[]',
                    data_json TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_nodes_type ON nodes(type);
                CREATE INDEX IF NOT EXISTS idx_nodes_title_lower ON nodes(title_lower);
                CREATE INDEX IF NOT EXISTS idx_nodes_file_path ON nodes(file_path);

                CREATE TABLE IF NOT EXISTS edges (
                    source TEXT NOT NULL,
                    target TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    PRIMARY KEY (source, target, relation)
                );

                CREATE INDEX IF NOT EXISTS idx_edges_source ON edges(source);
                CREATE INDEX IF NOT EXISTS idx_edges_target ON edges(target);

                CREATE VIRTUAL TABLE IF NOT EXISTS nodes_fts USING fts5(
                    id UNINDEXED,
                    title,
                    core_meaning,
                    meanings_text,
                    origin,
                    formula,
                    tags_text,
                    tokenize='unicode61'
                );
                """
            )
            existing_cols = {
                str(r["name"]).lower()
                for r in cur.execute("PRAGMA table_info(nodes)").fetchall()
            }
            if "variants_json" not in existing_cols:
                cur.execute("ALTER TABLE nodes ADD COLUMN variants_json TEXT NOT NULL DEFAULT '[]'")
            self._conn.commit()

    # ------------------------------------------------------------------
    # Internal SQLite Node & Edge Persistence Helpers
    # ------------------------------------------------------------------

    def _derive_edges_for_node(self, node: dict[str, Any]) -> list[tuple[str, str, str]]:
        """Derive `(source, target, relation)` tuples from a parsed/normalized node dict."""
        src = node["id"]
        edges: list[tuple[str, str, str]] = []
        seen: set[tuple[str, str, str]] = set()
        structural_targets: set[str] = {src}

        def add_edge(target: str, relation: str, is_structural: bool = False) -> None:
            if not target or target == src:
                return
            if is_structural:
                structural_targets.add(target)
            tup = (src, target, relation)
            if tup not in seen:
                seen.add(tup)
                edges.append(tup)

        for p in node.get("prefixes") or []:
            add_edge(p, "HAS_PREFIX", True)
        for r in node.get("roots") or []:
            add_edge(r, "HAS_ROOT", True)
        for s in node.get("suffixes") or []:
            add_edge(s, "HAS_SUFFIX", True)
        for pt in node.get("particles") or []:
            add_edge(pt, "USES_PARTICLE", True)
        for cw in node.get("core_words") or []:
            add_edge(cw, "COMPOSED_OF_WORD", True)

        # Morpheme nodes (`prefix`, `root`, `suffix`, `particle`) are connected inbound via
        # structural `HAS_*` / `USES_PARTICLE` edges; only lexical nodes emit validated `RELATED_TO` edges.
        if node.get("type") not in MORPHEME_TYPES:
            for rel in node.get("related") or []:
                if rel not in structural_targets:
                    add_edge(rel, "RELATED_TO", False)

        return edges

    def _sanitize_related_links_unlocked(
        self,
        node: dict[str, Any],
        node_lookup: dict[str, dict[str, Any]] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Validate `node['related']` to prevent cross-cluster graph contamination.

        Rules:
        1. Bound morpheme nodes (`prefix`, `root`, `suffix`, `particle`) keep `related = []`
           because words/phrases already link to them via structural edges (`HAS_ROOT`, etc.).
        2. Lexical nodes (`word`, `phrasal_verb`, `collocation`, `idiom`) may ONLY keep a
           `related` link to another existing lexical node if they share at least ONE common
           `root` or `core_word` (or one is directly in the other's `core_words`).
           Words merely sharing a common prefix/suffix (or unrelated guesses) are stripped.
        Returns `(kept_related_ids, stripped_related_ids)`.
        """
        raw_related = list(node.get("related") or [])
        if not raw_related:
            return [], []

        if node.get("type") in MORPHEME_TYPES:
            return [], raw_related

        if node_lookup is None:
            rows = self._conn.execute("SELECT id, data_json FROM nodes").fetchall()
            lookup = {r["id"]: json.loads(r["data_json"]) for r in rows}
        else:
            lookup = node_lookup

        src_id = node["id"]
        src_roots = set(node.get("roots") or [])
        src_cores = set(node.get("core_words") or [])
        structural_ids = (
            set(node.get("prefixes") or [])
            | src_roots
            | set(node.get("suffixes") or [])
            | set(node.get("particles") or [])
            | src_cores
        )

        kept: list[str] = []
        stripped: list[str] = []

        for target_id in raw_related:
            if not target_id or target_id == src_id or target_id in structural_ids:
                stripped.append(target_id)
                continue
            target = lookup.get(target_id)
            if not target or target.get("type") in MORPHEME_TYPES:
                stripped.append(target_id)
                continue

            tgt_roots = set(target.get("roots") or [])
            tgt_cores = set(target.get("core_words") or [])

            shares_etymological_core = bool(
                (src_roots and (src_roots & tgt_roots))
                or (src_cores and (src_cores & tgt_cores))
                or (target_id in src_cores)
                or (src_id in tgt_cores)
            )
            if shares_etymological_core:
                if target_id not in kept:
                    kept.append(target_id)
            else:
                stripped.append(target_id)

        return kept, stripped

    def _store_node_in_db(self, cur: sqlite3.Cursor, node: dict[str, Any]) -> None:
        nid = node["id"]
        # Remove any stale node sharing the same file_path under a renamed ID
        cur.execute("SELECT id FROM nodes WHERE file_path = ? AND id != ?", (node["file_path"], nid))
        for stale in cur.fetchall():
            stale_id = stale["id"]
            cur.execute("DELETE FROM nodes WHERE id = ?", (stale_id,))
            cur.execute("DELETE FROM nodes_fts WHERE id = ?", (stale_id,))
            cur.execute("DELETE FROM edges WHERE source = ?", (stale_id,))

        cur.execute("DELETE FROM nodes_fts WHERE id = ?", (nid,))
        cur.execute("DELETE FROM edges WHERE source = ?", (nid,))

        variants = merge_canonical_variants(nid, node.get("variants") or [])
        node["variants"] = variants

        data_json = json.dumps(node, ensure_ascii=False)
        cur.execute(
            """
            INSERT OR REPLACE INTO nodes (
                id, type, title, title_lower, core_meaning, origin, formula,
                image, image_caption, file_path, updated_at,
                prefixes_json, roots_json, suffixes_json, particles_json,
                core_words_json, related_json, meanings_json, examples_json,
                tags_json, variants_json, data_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                nid,
                node["type"],
                node["title"],
                node["title"].strip().lower(),
                node.get("core_meaning") or "",
                node.get("origin") or "",
                node.get("formula") or "",
                node.get("image") or "",
                node.get("image_caption") or "",
                node["file_path"],
                node.get("updated_at") or "",
                json.dumps(node.get("prefixes") or [], ensure_ascii=False),
                json.dumps(node.get("roots") or [], ensure_ascii=False),
                json.dumps(node.get("suffixes") or [], ensure_ascii=False),
                json.dumps(node.get("particles") or [], ensure_ascii=False),
                json.dumps(node.get("core_words") or [], ensure_ascii=False),
                json.dumps(node.get("related") or [], ensure_ascii=False),
                json.dumps(node.get("meanings_vi") or [], ensure_ascii=False),
                json.dumps(node.get("examples") or [], ensure_ascii=False),
                json.dumps(node.get("tags") or [], ensure_ascii=False),
                json.dumps(variants, ensure_ascii=False),
                data_json,
            ),
        )

        meanings_text = " \n ".join(node.get("meanings_vi") or [])
        variant_fts_tokens: list[str] = []
        for v in variants:
            v_clean = str(v or "").strip()
            if v_clean:
                variant_fts_tokens.append(v_clean)
                v_stripped = v_clean.strip("-")
                if v_stripped and v_stripped != v_clean:
                    variant_fts_tokens.append(v_stripped)
        tags_text = " ".join([*(node.get("tags") or []), *variant_fts_tokens])
        cur.execute(
            """
            INSERT INTO nodes_fts (id, title, core_meaning, meanings_text, origin, formula, tags_text)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                nid,
                node["title"],
                node.get("core_meaning") or "",
                meanings_text,
                node.get("origin") or "",
                node.get("formula") or "",
                tags_text,
            ),
        )

        derived_edges = self._derive_edges_for_node(node)
        if derived_edges:
            cur.executemany(
                "INSERT OR IGNORE INTO edges (source, target, relation) VALUES (?, ?, ?)",
                derived_edges,
            )

    def _get_title_lookup_unlocked(self) -> dict[str, str]:
        rows = self._conn.execute("SELECT id, title FROM nodes").fetchall()
        return {r["id"]: r["title"] for r in rows}

    def _compute_degrees_unlocked(self) -> dict[str, int]:
        """Compute connected neighbor degree for every existing node in `nodes`."""
        node_rows = self._conn.execute("SELECT id FROM nodes").fetchall()
        existing_ids = {r["id"] for r in node_rows}
        neighbors: dict[str, set[str]] = {nid: set() for nid in existing_ids}

        edge_rows = self._conn.execute("SELECT source, target FROM edges").fetchall()
        for r in edge_rows:
            s, t = r["source"], r["target"]
            if s != t and s in existing_ids and t in existing_ids:
                neighbors[s].add(t)
                neighbors[t].add(s)

        return {nid: len(adj) for nid, adj in neighbors.items()}

    def _valid_edges_unlocked(self, existing_ids: set[str] | None = None) -> list[dict[str, str]]:
        if existing_ids is None:
            existing_ids = {r["id"] for r in self._conn.execute("SELECT id FROM nodes").fetchall()}
        rows = self._conn.execute(
            "SELECT source, target, relation FROM edges ORDER BY source, relation, target"
        ).fetchall()
        return [
            {"source": r["source"], "target": r["target"], "relation": r["relation"]}
            for r in rows
            if r["source"] in existing_ids and r["target"] in existing_ids and r["source"] != r["target"]
        ]

    def _refresh_vault_catalog_unlocked(self) -> None:
        """Regenerate `vault/index.md` and `vault/graph-snapshot.json` from current SQLite state."""
        rows = self._conn.execute("SELECT data_json FROM nodes ORDER BY title_lower, id").fetchall()
        degrees = self._compute_degrees_unlocked()
        all_nodes_raw = [json.loads(r["data_json"]) for r in rows]

        index_md = generate_index_markdown(all_nodes_raw)
        self._atomic_write_text(self.vault_dir / "index.md", index_md)

        snapshot_nodes: list[dict[str, Any]] = []
        existing_ids: set[str] = set()
        for n in all_nodes_raw:
            pub = _public_node(n, include_raw=False)
            pub["degree"] = degrees.get(pub["id"], 0)
            snapshot_nodes.append(pub)
            existing_ids.add(pub["id"])

        valid_edges = self._valid_edges_unlocked(existing_ids)
        snapshot = {
            "generated_at": now_iso(),
            "stats": self._get_stats_unlocked(degrees=degrees, valid_edges_count=len(valid_edges)),
            "nodes": snapshot_nodes,
            "edges": valid_edges,
        }
        self._atomic_write_text(
            self.vault_dir / "graph-snapshot.json",
            json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n",
        )

    # ------------------------------------------------------------------
    # Vault <-> SQLite Synchronization Methods
    # ------------------------------------------------------------------

    def sync_all_from_vault(self) -> dict[str, int]:
        """Full rebuild of SQLite tables from `vault/nodes/**/*.md`."""
        self.ensure_vault_dirs()
        nodes_root = self.vault_dir / "nodes"
        md_files = sorted(nodes_root.rglob("*.md")) if nodes_root.is_dir() else []

        parsed_nodes: list[dict[str, Any]] = []
        for md_path in md_files:
            if md_path.name.startswith("."):
                continue
            try:
                parsed_nodes.append(parse_markdown_file(md_path, self.vault_dir))
            except Exception:
                continue

        with self._lock:
            cur = self._conn.cursor()
            cur.execute("DELETE FROM nodes;")
            cur.execute("DELETE FROM nodes_fts;")
            cur.execute("DELETE FROM edges;")
            for node in parsed_nodes:
                self._store_node_in_db(cur, node)
            self._conn.commit()
            self._refresh_vault_catalog_unlocked()
            existing_ids = {n["id"] for n in parsed_nodes}
            edges_count = len(self._valid_edges_unlocked(existing_ids))
            result = {"nodes_count": len(parsed_nodes), "edges_count": edges_count}

        self._emit_event("vault_synced", result)
        return result

    def sync_single_file(self, md_path: Path) -> dict[str, Any] | None:
        """Parse and sync a single created/modified `.md` file into SQLite."""
        md_path = Path(md_path).resolve()
        if not md_path.is_file() or md_path.suffix.lower() != ".md":
            return None

        node = parse_markdown_file(md_path, self.vault_dir)
        with self._lock:
            cur = self._conn.cursor()
            self._store_node_in_db(cur, node)
            self._conn.commit()
            degrees = self._compute_degrees_unlocked()
            self._refresh_vault_catalog_unlocked()

        pub = _public_node(node, include_raw=True)
        pub["degree"] = degrees.get(pub["id"], 0)
        self._emit_event("node_updated", {"node_id": pub["id"], "title": pub["title"], "type": pub["type"]})
        return pub

    def handle_deleted_file(self, md_path: Path) -> str | None:
        """Handle an externally deleted `.md` file by removing its SQLite row and incident edges."""
        md_path = Path(md_path).resolve()
        try:
            rel_path = md_path.relative_to(self.vault_dir).as_posix()
        except ValueError:
            rel_path = md_path.name

        with self._lock:
            row = self._conn.execute(
                "SELECT id FROM nodes WHERE file_path = ? OR id = ?",
                (rel_path, md_path.stem),
            ).fetchone()
            if not row:
                return None
            nid = str(row["id"])
            cur = self._conn.cursor()
            cur.execute("DELETE FROM nodes WHERE id = ?", (nid,))
            cur.execute("DELETE FROM nodes_fts WHERE id = ?", (nid,))
            cur.execute("DELETE FROM edges WHERE source = ? OR target = ?", (nid, nid))
            self._conn.commit()
            self._refresh_vault_catalog_unlocked()

        self._emit_event("node_deleted", {"node_id": nid})
        return nid

    # ------------------------------------------------------------------
    # Stats, Search & Graph Query Methods
    # ------------------------------------------------------------------

    def _get_stats_unlocked(
        self,
        degrees: dict[str, int] | None = None,
        valid_edges_count: int | None = None,
    ) -> dict[str, Any]:
        if degrees is None:
            degrees = self._compute_degrees_unlocked()
        rows = self._conn.execute("SELECT id, type FROM nodes").fetchall()
        by_type: dict[str, int] = {t: 0 for t in VALID_NODE_TYPES}
        orphans_count = 0
        for r in rows:
            ntype = r["type"]
            by_type[ntype] = by_type.get(ntype, 0) + 1
            if ntype in MORPHEME_TYPES and degrees.get(r["id"], 0) == 0:
                orphans_count += 1

        if valid_edges_count is None:
            existing_ids = {r["id"] for r in rows}
            valid_edges_count = len(self._valid_edges_unlocked(existing_ids))

        queue_items = self._read_json_array_unlocked(self.vault_dir / "queue" / "pending_words.json")
        pending_queue = sum(
            1 for item in queue_items if str(item.get("status") or "queued") in ACTIVE_QUEUE_STATUSES
        )

        return {
            "total_nodes": len(rows),
            "total_edges": valid_edges_count,
            "by_type": by_type,
            "pending_queue": pending_queue,
            "orphans_count": orphans_count,
        }

    def get_stats(self) -> dict[str, Any]:
        """Return summary statistics across nodes, edges, queue, and orphan morphemes."""
        with self._lock:
            return self._get_stats_unlocked()

    def search_nodes(
        self,
        query: str,
        node_type: str | None = None,
        limit: int = 25,
    ) -> dict[str, Any]:
        """Sub-10ms hybrid search combining exact/substring, SQLite FTS5 prefix, and fuzzy/phonetic matching."""
        t0 = time.perf_counter()
        limit = max(1, min(int(limit or 25), 200))
        q_raw = str(query or "").strip()
        q_low = q_raw.lower()
        q_stripped_morpheme = q_low.strip("-")

        ntype_filter: str | None = None
        if node_type and str(node_type).strip().lower() not in ("", "all", "*"):
            raw_nt = str(node_type).strip().lower()
            if raw_nt == "phrase" or raw_nt == "phrases":
                ntype_filter = "__phrases__"
            else:
                ntype_filter = normalize_node_type(raw_nt)

        def _matches_type(nt: str) -> bool:
            if not ntype_filter:
                return True
            if ntype_filter == "__phrases__":
                return nt in ("phrasal_verb", "collocation", "idiom")
            return nt == ntype_filter

        with self._lock:
            degrees = self._compute_degrees_unlocked()

            if not q_raw:
                if ntype_filter == "__phrases__":
                    rows = self._conn.execute(
                        "SELECT data_json FROM nodes WHERE type IN ('phrasal_verb', 'collocation', 'idiom') "
                        "ORDER BY updated_at DESC, title_lower ASC LIMIT ?",
                        (limit,),
                    ).fetchall()
                elif ntype_filter:
                    rows = self._conn.execute(
                        "SELECT data_json FROM nodes WHERE type = ? ORDER BY updated_at DESC, title_lower ASC LIMIT ?",
                        (ntype_filter, limit),
                    ).fetchall()
                else:
                    rows = self._conn.execute(
                        "SELECT data_json FROM nodes ORDER BY updated_at DESC, title_lower ASC LIMIT ?",
                        (limit,),
                    ).fetchall()

                results: list[dict[str, Any]] = []
                for r in rows:
                    obj = _public_node(json.loads(r["data_json"]), include_raw=False)
                    obj["degree"] = degrees.get(obj["id"], 0)
                    results.append(obj)
                elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
                return {"results": results, "elapsed_ms": elapsed_ms}

            scores: dict[str, float] = {}

            # 1. Exact / Prefix / Substring match on title, id, and (when query >= 3 chars) core_meaning
            like_sub = f"%{q_low}%"
            if len(q_low) >= 3:
                direct_rows = self._conn.execute(
                    """
                    SELECT id, type, title_lower, core_meaning
                    FROM nodes
                    WHERE title_lower LIKE ? OR id LIKE ? OR LOWER(core_meaning) LIKE ?
                    """,
                    (like_sub, f"%-{q_low}%", f"%{q_raw.lower()}%"),
                ).fetchall()
            else:
                direct_rows = self._conn.execute(
                    """
                    SELECT id, type, title_lower, core_meaning
                    FROM nodes
                    WHERE title_lower LIKE ? OR id = ?
                    """,
                    (like_sub, q_low),
                ).fetchall()

            for r in direct_rows:
                if not _matches_type(r["type"]):
                    continue
                nid = r["id"]
                tl = r["title_lower"]
                tl_clean = tl.strip("-")
                if tl == q_low or nid == q_low or (q_stripped_morpheme and tl_clean == q_stripped_morpheme):
                    score = 120.0
                elif tl.startswith(q_low) or (q_stripped_morpheme and tl_clean.startswith(q_stripped_morpheme)):
                    score = 95.0 - min(len(tl), 30) * 0.2
                elif q_low in tl:
                    score = 78.0
                else:
                    # Substring match in core_meaning: require word-boundary match so 'in' doesn't match 'linh kiện'
                    cm_low = (r["core_meaning"] or "").lower()
                    if not re.search(rf"\b{re.escape(q_raw.lower())}", cm_low, flags=re.UNICODE):
                        continue
                    score = 68.0
                scores[nid] = max(scores.get(nid, 0.0), score)

            # 1b. Canonical Allomorph & `variants` match (e.g. searching "im-", "il-", "-tion", "-able")
            allo_hit = resolve_allomorph_query(
                q_raw,
                node_type=ntype_filter if (ntype_filter and ntype_filter != "__phrases__") else None,
            )
            if allo_hit:
                cid = allo_hit["canonical_id"]
                c_row = self._conn.execute("SELECT id, type FROM nodes WHERE id = ?", (cid,)).fetchone()
                if c_row and _matches_type(c_row["type"]):
                    scores[cid] = max(scores.get(cid, 0.0), 118.0)

            if q_stripped_morpheme:
                variant_rows = self._conn.execute(
                    "SELECT id, type, variants_json FROM nodes WHERE variants_json != '[]'"
                ).fetchall()
                for vr in variant_rows:
                    if not _matches_type(vr["type"]):
                        continue
                    vid = vr["id"]
                    try:
                        vlist = json.loads(vr["variants_json"] or "[]")
                    except json.JSONDecodeError:
                        vlist = []
                    for v_item in vlist:
                        vl = str(v_item or "").strip().lower()
                        vl_clean = vl.strip("-")
                        if not vl_clean:
                            continue
                        if vl == q_low:
                            scores[vid] = max(scores.get(vid, 0.0), 118.0)
                        elif vl_clean == q_stripped_morpheme and len(q_stripped_morpheme) >= 2:
                            scores[vid] = max(scores.get(vid, 0.0), 108.0)
                        elif len(q_stripped_morpheme) >= 2 and vl_clean.startswith(q_stripped_morpheme):
                            scores[vid] = max(scores.get(vid, 0.0), 88.0)

            # 2. FTS5 full-text prefix match across title, Vietnamese meanings, origin, formula, tags
            tokens = re.findall(r"\w+", q_raw, flags=re.UNICODE)
            if tokens:
                fts_and = " ".join(f'"{tok}"*' for tok in tokens)
                try:
                    fts_rows = self._conn.execute(
                        """
                        SELECT n.id, n.type, bm25(nodes_fts, 0.0, 10.0, 6.0, 4.0, 2.0, 2.0, 1.5) AS rk
                        FROM nodes_fts
                        JOIN nodes n ON n.id = nodes_fts.id
                        WHERE nodes_fts MATCH ?
                        ORDER BY rk
                        LIMIT ?
                        """,
                        (fts_and, limit * 2),
                    ).fetchall()
                except sqlite3.OperationalError:
                    fts_rows = []

                content_tokens = [
                    t for t in tokens if len(t) >= 3 and t.lower() not in SEARCH_STOPWORDS
                ]
                if len(fts_rows) == 0 and len(content_tokens) > 1:
                    fts_or = " OR ".join(f'"{tok}"*' for tok in content_tokens)
                    try:
                        more_rows = self._conn.execute(
                            """
                            SELECT n.id, n.type, bm25(nodes_fts, 0.0, 10.0, 6.0, 4.0, 2.0, 2.0, 1.5) AS rk
                            FROM nodes_fts
                            JOIN nodes n ON n.id = nodes_fts.id
                            WHERE nodes_fts MATCH ?
                            ORDER BY rk
                            LIMIT ?
                            """,
                            (fts_or, limit),
                        ).fetchall()
                        fts_rows = list(more_rows)
                    except sqlite3.OperationalError:
                        pass

                for idx, r in enumerate(fts_rows):
                    if not _matches_type(r["type"]):
                        continue
                    nid = r["id"]
                    # bm25 in SQLite FTS5 is negative (more negative = better match)
                    fts_score = 82.0 - idx * 0.8 + min(15.0, max(0.0, -float(r["rk"] or 0.0)))
                    scores[nid] = max(scores.get(nid, 0.0), fts_score)

            # 3. Phonetic + difflib fuzzy fallback ONLY when exact + FTS5 returned 0 matches
            # (Prevents appending unrelated fuzzy lookalikes to valid search results or missing words)
            q_clean = q_stripped_morpheme or q_low
            if len(scores) == 0 and len(q_clean) >= 3:
                all_rows = self._conn.execute("SELECT id, type, title_lower FROM nodes").fetchall()
                title_to_ids: dict[str, list[str]] = {}
                phonetic_q = _phonetic_key(q_clean)

                for r in all_rows:
                    if not _matches_type(r["type"]):
                        continue
                    nid = r["id"]
                    tl = r["title_lower"].strip("-")
                    title_to_ids.setdefault(tl, []).append(nid)
                    if (
                        phonetic_q
                        and len(phonetic_q) >= 4
                        and abs(len(tl) - len(q_clean)) <= 3
                        and tl[:1] == q_clean[:1]
                        and _phonetic_key(tl) == phonetic_q
                    ):
                        scores[nid] = max(scores.get(nid, 0.0), 55.0)

                close_titles = difflib.get_close_matches(
                    q_clean,
                    list(title_to_ids.keys()),
                    n=min(limit, 5),
                    cutoff=0.74,
                )
                for rank_idx, matched_title in enumerate(close_titles):
                    ratio = difflib.SequenceMatcher(None, q_clean, matched_title).ratio()
                    fuzzy_score = 40.0 + ratio * 20.0 - rank_idx * 0.5
                    for nid in title_to_ids[matched_title]:
                        scores[nid] = max(scores.get(nid, 0.0), fuzzy_score)

            ranked_ids = sorted(scores.keys(), key=lambda k: (-scores[k], k))[:limit]
            results = []
            if ranked_ids:
                placeholders = ",".join("?" for _ in ranked_ids)
                fetched = {
                    r["id"]: json.loads(r["data_json"])
                    for r in self._conn.execute(
                        f"SELECT id, data_json FROM nodes WHERE id IN ({placeholders})",
                        ranked_ids,
                    ).fetchall()
                }
                for nid in ranked_ids:
                    if nid in fetched:
                        obj = _public_node(fetched[nid], include_raw=False)
                        obj["degree"] = degrees.get(nid, 0)
                        obj["score"] = round(scores[nid], 2)
                        results.append(obj)

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return {"results": results, "elapsed_ms": elapsed_ms}

    def get_full_graph(self) -> dict[str, Any]:
        """Return all nodes (with `degree`), valid edges, and vault stats."""
        with self._lock:
            degrees = self._compute_degrees_unlocked()
            rows = self._conn.execute("SELECT data_json FROM nodes ORDER BY title_lower, id").fetchall()
            nodes: list[dict[str, Any]] = []
            existing_ids: set[str] = set()
            for r in rows:
                obj = _public_node(json.loads(r["data_json"]), include_raw=False)
                obj["degree"] = degrees.get(obj["id"], 0)
                nodes.append(obj)
                existing_ids.add(obj["id"])
            edges = self._valid_edges_unlocked(existing_ids)
            stats = self._get_stats_unlocked(degrees=degrees, valid_edges_count=len(edges))
            return {"nodes": nodes, "edges": edges, "stats": stats}

    def _resolve_node_row_unlocked(
        self,
        node_id_or_title: str,
        allow_allomorph_fallback: bool = True,
    ) -> dict[str, Any] | None:
        key = str(node_id_or_title or "").strip()
        if not key:
            return None
        key_low = key.lower()

        # 1. Exact ID match
        row = self._conn.execute("SELECT data_json FROM nodes WHERE LOWER(id) = ?", (key_low,)).fetchone()
        if row:
            return json.loads(row["data_json"])

        # 2. Exact title_lower match (prefer word/phrase over morpheme if ambiguous)
        rows = self._conn.execute(
            """
            SELECT type, data_json FROM nodes
            WHERE title_lower = ?
            ORDER BY CASE
                WHEN type = 'word' THEN 0
                WHEN type IN ('phrasal_verb', 'collocation', 'idiom') THEN 1
                ELSE 2
            END
            """,
            (key_low,),
        ).fetchall()
        if rows:
            return json.loads(rows[0]["data_json"])

        # 3. Slugified candidate IDs across all node types (handles `-sper-`, `sper`, `pro-`, etc.)
        candidates = [slugify_node_id(nt, key) for nt in VALID_NODE_TYPES]
        placeholders = ",".join("?" for _ in candidates)
        rows = self._conn.execute(
            f"SELECT id, data_json FROM nodes WHERE id IN ({placeholders})",
            candidates,
        ).fetchall()
        if rows:
            by_id = {r["id"]: json.loads(r["data_json"]) for r in rows}
            for cand in candidates:
                if cand in by_id:
                    return by_id[cand]

        # 4. Canonical Allomorph resolution (`prefix-im` / `im-` -> `prefix-in`, `-tion` -> `suffix-ion`)
        if allow_allomorph_fallback:
            allo = resolve_allomorph_query(key)
            if allo:
                c_row = self._conn.execute(
                    "SELECT data_json FROM nodes WHERE LOWER(id) = ?",
                    (allo["canonical_id"].lower(),),
                ).fetchone()
                if c_row:
                    return json.loads(c_row["data_json"])

        return None

    def get_node(self, node_id_or_title: str) -> dict[str, Any] | None:
        """Retrieve a single full node dict (with `raw_markdown` and `degree`) by ID or title."""
        with self._lock:
            raw_node = self._resolve_node_row_unlocked(node_id_or_title)
            if not raw_node:
                return None
            degrees = self._compute_degrees_unlocked()
            out = _public_node(raw_node, include_raw=True)
            out["degree"] = degrees.get(out["id"], 0)
            return out

    def get_node_with_subgraph(self, node_id_or_title: str, depth: int = 2) -> dict[str, Any] | None:
        """Retrieve a node, its resolved component cards, and its bidirectional 1..N-hop subgraph."""
        hop_limit = max(1, min(int(depth or 2), 4))
        with self._lock:
            center_raw = self._resolve_node_row_unlocked(node_id_or_title)
            if not center_raw:
                return None

            all_rows = self._conn.execute("SELECT id, data_json FROM nodes").fetchall()
            node_map: dict[str, dict[str, Any]] = {
                r["id"]: json.loads(r["data_json"]) for r in all_rows
            }
            existing_ids = set(node_map.keys())
            degrees = self._compute_degrees_unlocked()
            all_valid_edges = self._valid_edges_unlocked(existing_ids)

            # Build typed undirected adjacency list `(neighbor_id, relation)`
            # Anti-amplification 2-Hop Traversal Rule:
            #   - Hop 0 -> Hop 1: traverse ALL valid incident edges (structural + validated RELATED_TO).
            #   - Hop 1 -> Hop 2+: ONLY expand through structural component hubs (`prefix`, `root`,
            #     `suffix`, `particle`, or `center_raw`'s `core_words`) and ONLY along structural
            #     relations (`HAS_PREFIX`, `HAS_ROOT`, `HAS_SUFFIX`, `USES_PARTICLE`, `COMPOSED_OF_WORD`).
            #     Never hop transitively across `Word A <--RELATED_TO--> Word B` into Word B's unrelated affixes!
            adj: dict[str, list[tuple[str, str]]] = {nid: [] for nid in existing_ids}
            for e in all_valid_edges:
                s, t, rel = e["source"], e["target"], e["relation"]
                adj[s].append((t, rel))
                adj[t].append((s, rel))

            center_id = center_raw["id"]
            center_core_words = set(center_raw.get("core_words") or [])
            visited_hops: dict[str, int] = {center_id: 0}
            queue: deque[str] = deque([center_id])

            while queue:
                curr = queue.popleft()
                curr_hop = visited_hops[curr]
                if curr_hop >= hop_limit:
                    continue

                if curr_hop >= 1:
                    curr_type = node_map.get(curr, {}).get("type", "")
                    is_component_hub = (curr_type in MORPHEME_TYPES) or (curr in center_core_words)
                    if not is_component_hub:
                        continue

                for nxt, rel in adj.get(curr, ()):
                    if curr_hop >= 1 and rel not in STRUCTURAL_RELATIONS:
                        continue
                    if nxt not in visited_hops:
                        visited_hops[nxt] = curr_hop + 1
                        queue.append(nxt)

            subgraph_nodes: list[dict[str, Any]] = []
            for nid, hop in sorted(visited_hops.items(), key=lambda kv: (kv[1], kv[0])):
                n_obj = _public_node(node_map[nid], include_raw=False)
                n_obj["degree"] = degrees.get(nid, 0)
                n_obj["hop"] = hop
                subgraph_nodes.append(n_obj)

            subgraph_edges = [
                e
                for e in all_valid_edges
                if e["source"] in visited_hops
                and e["target"] in visited_hops
                and (
                    e["source"] == center_id
                    or e["target"] == center_id
                    or e["relation"] in STRUCTURAL_RELATIONS
                )
            ]

            def resolve_component_list(ids: list[str], fallback_type: str) -> list[dict[str, Any]]:
                resolved: list[dict[str, Any]] = []
                for cid in ids:
                    if cid in node_map:
                        comp = _public_node(node_map[cid], include_raw=False)
                        comp["degree"] = degrees.get(cid, 0)
                        resolved.append(comp)
                    else:
                        inf_t = infer_type_from_id(cid) or fallback_type
                        short_title = cid[len(inf_t) + 1 :] if cid.startswith(f"{inf_t}-") else cid
                        resolved.append(
                            {
                                "id": cid,
                                "type": inf_t,
                                "title": short_title,
                                "core_meaning": "",
                                "origin": "",
                                "image": "",
                                "image_caption": "",
                                "degree": 0,
                            }
                        )
                return resolved

            center_pub = _public_node(center_raw, include_raw=True)
            center_pub["degree"] = degrees.get(center_id, 0)

            return {
                "node": center_pub,
                "components": {
                    "prefixes": resolve_component_list(center_pub.get("prefixes") or [], "prefix"),
                    "roots": resolve_component_list(center_pub.get("roots") or [], "root"),
                    "suffixes": resolve_component_list(center_pub.get("suffixes") or [], "suffix"),
                    "particles": resolve_component_list(center_pub.get("particles") or [], "particle"),
                    "core_words": resolve_component_list(center_pub.get("core_words") or [], "word"),
                },
                "subgraph": {
                    "nodes": subgraph_nodes,
                    "edges": subgraph_edges,
                },
            }

    # ------------------------------------------------------------------
    # Create / Update / Smart Delete / Orphan Audit Methods
    # ------------------------------------------------------------------

    def upsert_node(self, node_data: dict[str, Any]) -> dict[str, Any]:
        """Create or update a node, writing its canonical `.md` file and syncing SQLite + catalogs."""
        if not isinstance(node_data, dict):
            raise ValueError("node_data must be a dictionary")

        with self._lock:
            # Intercept non-canonical allomorph creation (e.g. `type="prefix", title="im-"` -> `prefix-in`)
            raw_type_hint = normalize_node_type(
                str(node_data.get("type") or infer_type_from_id(str(node_data.get("id") or "")) or "word")
            )
            raw_id_hint = str(node_data.get("id") or "").strip()
            raw_title_hint = str(node_data.get("title") or "").strip()
            cand_check_id = (
                slugify_node_id(raw_type_hint, raw_id_hint or raw_title_hint)
                if (raw_id_hint or raw_title_hint)
                else ""
            )
            allo_info = (
                get_canonical_morpheme_info(cand_check_id)
                if raw_type_hint in ("prefix", "suffix") and cand_check_id
                else None
            )
            canonicalized_from = ""
            recommended_wikilink = ""

            if allo_info:
                canonicalized_from = allo_info["variant_id"]
                recommended_wikilink = f"[[{allo_info['canonical_id']}|{allo_info['variant_label']}]]"
                existing_canonical_row = self._conn.execute(
                    "SELECT data_json FROM nodes WHERE id = ?",
                    (allo_info["canonical_id"],),
                ).fetchone()
                if existing_canonical_row:
                    # Canonical hub already exists: preserve its canonical title/meaning/image,
                    # ensure the variant is listed in `variants`, and return it without creating a duplicate node.
                    existing_canonical = json.loads(existing_canonical_row["data_json"])
                    updated_variants = merge_canonical_variants(
                        allo_info["canonical_id"],
                        [*(existing_canonical.get("variants") or []), allo_info["variant_label"]],
                    )
                    if updated_variants != (existing_canonical.get("variants") or []):
                        existing_canonical["variants"] = updated_variants
                        existing_canonical["updated_at"] = now_iso()
                        title_lookup = self._get_title_lookup_unlocked()
                        rendered_md = render_node_markdown(existing_canonical, title_lookup=title_lookup)
                        existing_canonical["raw_markdown"] = rendered_md
                        self._atomic_write_text(self.vault_dir / existing_canonical["file_path"], rendered_md)
                        cur = self._conn.cursor()
                        self._store_node_in_db(cur, existing_canonical)
                        self._conn.commit()
                        self._refresh_vault_catalog_unlocked()
                    degrees = self._compute_degrees_unlocked()
                    out = _public_node(existing_canonical, include_raw=True)
                    out["degree"] = degrees.get(out["id"], 0)
                    out["canonicalized_from"] = canonicalized_from
                    out["recommended_wikilink"] = recommended_wikilink
                    return out

                # Canonical hub does not exist yet: redirect creation to canonical ID & title
                node_data = dict(node_data)
                node_data["id"] = allo_info["canonical_id"]
                node_data["type"] = allo_info["node_type"]
                node_data["title"] = allo_info["canonical_title"]
                node_data["variants"] = merge_canonical_variants(
                    allo_info["canonical_id"],
                    [*(node_data.get("variants") or []), allo_info["variant_label"]],
                )

            existing: dict[str, Any] | None = None
            lookup_key = str(node_data.get("id") or "").strip()
            if lookup_key:
                row_exact = self._conn.execute(
                    "SELECT data_json FROM nodes WHERE LOWER(id) = ?",
                    (lookup_key.lower(),),
                ).fetchone()
                existing = json.loads(row_exact["data_json"]) if row_exact else self._resolve_node_row_unlocked(lookup_key)
            elif node_data.get("title") and node_data.get("type"):
                cand_id = slugify_node_id(str(node_data["type"]), str(node_data["title"]))
                row_exact = self._conn.execute(
                    "SELECT data_json FROM nodes WHERE LOWER(id) = ?",
                    (cand_id.lower(),),
                ).fetchone()
                existing = json.loads(row_exact["data_json"]) if row_exact else None

            normalized = normalize_node_dict(node_data, existing=existing)
            kept_related, stripped_related = self._sanitize_related_links_unlocked(normalized)
            normalized["related"] = kept_related
            normalized["updated_at"] = now_iso()

            # If existing node moved folders (e.g. type changed), remove old file
            if existing and existing.get("file_path") and existing["file_path"] != normalized["file_path"]:
                self._safe_unlink(self.vault_dir / existing["file_path"])

            title_lookup = self._get_title_lookup_unlocked()
            title_lookup[normalized["id"]] = normalized["title"]

            rendered_md = render_node_markdown(normalized, title_lookup=title_lookup)
            normalized["raw_markdown"] = rendered_md

            md_abs_path = self.vault_dir / normalized["file_path"]
            self._atomic_write_text(md_abs_path, rendered_md)

            cur = self._conn.cursor()
            self._store_node_in_db(cur, normalized)
            self._conn.commit()

            degrees = self._compute_degrees_unlocked()
            self._refresh_vault_catalog_unlocked()

        out = _public_node(normalized, include_raw=True)
        out["degree"] = degrees.get(out["id"], 0)
        if canonicalized_from:
            out["canonicalized_from"] = canonicalized_from
            out["recommended_wikilink"] = recommended_wikilink
        if stripped_related:
            out["stripped_invalid_related"] = stripped_related
        self._emit_event("node_updated", {"node_id": out["id"], "title": out["title"], "type": out["type"]})
        return out

    def update_raw_markdown(self, node_id: str, raw_markdown: str) -> dict[str, Any]:
        """Save user-edited raw Markdown for `node_id`, re-parse it, and sync SQLite + catalogs."""
        if not isinstance(raw_markdown, str) or not raw_markdown.strip():
            raise ValueError("raw_markdown must be a non-empty string")

        with self._lock:
            existing = self._resolve_node_row_unlocked(node_id, allow_allomorph_fallback=False)
            if existing:
                rel_path = existing["file_path"]
                fallback_stem = existing["id"]
            else:
                inferred_t = infer_type_from_id(node_id) or "word"
                clean_id = slugify_node_id(inferred_t, node_id)
                rel_path = get_node_relative_path(inferred_t, clean_id)
                fallback_stem = clean_id

            parsed = parse_markdown_text(
                raw_markdown=raw_markdown,
                rel_file_path=rel_path,
                fallback_stem=fallback_stem,
            )
            # If user changed type in frontmatter, place in canonical type folder
            canonical_rel = get_node_relative_path(parsed["type"], parsed["id"])
            if existing and existing["file_path"] != canonical_rel:
                self._safe_unlink(self.vault_dir / existing["file_path"])
            if existing and existing["id"] != parsed["id"]:
                cur = self._conn.cursor()
                cur.execute("DELETE FROM nodes WHERE id = ?", (existing["id"],))
                cur.execute("DELETE FROM nodes_fts WHERE id = ?", (existing["id"],))
                cur.execute("DELETE FROM edges WHERE source = ?", (existing["id"],))

            parsed["file_path"] = canonical_rel
            text_to_write = raw_markdown if raw_markdown.endswith("\n") else raw_markdown + "\n"
            parsed["raw_markdown"] = text_to_write

            self._atomic_write_text(self.vault_dir / canonical_rel, text_to_write)

            cur = self._conn.cursor()
            self._store_node_in_db(cur, parsed)
            self._conn.commit()

            degrees = self._compute_degrees_unlocked()
            self._refresh_vault_catalog_unlocked()

        out = _public_node(parsed, include_raw=True)
        out["degree"] = degrees.get(out["id"], 0)
        self._emit_event("node_updated", {"node_id": out["id"], "title": out["title"], "type": out["type"]})
        return out

    def _cleanup_unreferenced_assets_unlocked(self, candidate_assets: set[str]) -> None:
        """Delete local `vault/assets/...` files in `candidate_assets` if no remaining node references them."""
        clean_candidates = {
            a.strip().lstrip("/")
            for a in candidate_assets
            if a and str(a).strip().startswith("assets/")
        }
        if not clean_candidates:
            return

        rows = self._conn.execute("SELECT data_json FROM nodes").fetchall()
        referenced: set[str] = set()
        for r in rows:
            n = json.loads(r["data_json"])
            for field in ("image", "audio_uk", "audio_us"):
                val = str(n.get(field) or "").strip().lstrip("/")
                if val:
                    referenced.add(val)

        for rel_asset in clean_candidates - referenced:
            asset_abs = (self.vault_dir / rel_asset).resolve()
            # Security check: ensure asset is strictly inside vault_dir / "assets"
            try:
                asset_abs.relative_to((self.vault_dir / "assets").resolve())
            except ValueError:
                continue
            self._safe_unlink(asset_abs)

    def _clean_dead_links_across_vault_unlocked(self, dead_ids: set[str]) -> None:
        """Rewrite any remaining `.md` files referencing `dead_ids` and update their SQLite rows."""
        if not dead_ids:
            return
        title_lookup = self._get_title_lookup_unlocked()
        rows = self._conn.execute("SELECT id, file_path, data_json FROM nodes").fetchall()
        cur = self._conn.cursor()

        for r in rows:
            nid = r["id"]
            if nid in dead_ids:
                continue
            rel_path = r["file_path"]
            abs_path = self.vault_dir / rel_path
            if abs_path.is_file():
                raw_md = abs_path.read_text(encoding="utf-8-sig")
            else:
                node_obj = json.loads(r["data_json"])
                raw_md = node_obj.get("raw_markdown") or ""

            cleaned_md, modified = strip_dead_wikilinks(
                raw_markdown=raw_md,
                dead_ids=dead_ids,
                rel_file_path=rel_path,
                fallback_stem=nid,
                title_lookup=title_lookup,
            )
            if modified:
                self._atomic_write_text(abs_path, cleaned_md)
                reparsed = parse_markdown_text(
                    raw_markdown=cleaned_md,
                    rel_file_path=rel_path,
                    fallback_stem=nid,
                )
                self._store_node_in_db(cur, reparsed)

    def delete_node(self, node_id: str, cleanup_orphans: bool = False) -> dict[str, Any]:
        """Smart Graph-Safe Delete: removes node, strips dead wikilinks, preserves shared morphemes, and handles orphans."""
        with self._lock:
            target = self._resolve_node_row_unlocked(node_id, allow_allomorph_fallback=False)
            if not target:
                raise KeyError(f"Node not found: {node_id}")

            actual_id = target["id"]
            candidate_assets: set[str] = {
                str(target.get("image") or ""),
                str(target.get("audio_uk") or ""),
                str(target.get("audio_us") or ""),
            }

            # 1. Identify all existing neighbor nodes connected to actual_id prior to deletion
            edge_rows = self._conn.execute(
                "SELECT source, target FROM edges WHERE source = ? OR target = ?",
                (actual_id, actual_id),
            ).fetchall()
            neighbor_ids: set[str] = set()
            for r in edge_rows:
                if r["source"] != actual_id:
                    neighbor_ids.add(r["source"])
                if r["target"] != actual_id:
                    neighbor_ids.add(r["target"])

            # 2. Delete target's .md file and remove from SQLite tables
            self._safe_unlink(self.vault_dir / target["file_path"])
            cur = self._conn.cursor()
            cur.execute("DELETE FROM nodes WHERE id = ?", (actual_id,))
            cur.execute("DELETE FROM nodes_fts WHERE id = ?", (actual_id,))
            cur.execute("DELETE FROM edges WHERE source = ? OR target = ?", (actual_id, actual_id))

            # 3. Clean dead [[wikilinks]] pointing to actual_id across remaining nodes
            self._clean_dead_links_across_vault_unlocked({actual_id})
            self._conn.commit()

            # 4. Evaluate remaining degrees of previously connected neighbors
            degrees = self._compute_degrees_unlocked()
            preserved_shared: list[dict[str, Any]] = []
            orphans_found: list[dict[str, Any]] = []

            if neighbor_ids:
                placeholders = ",".join("?" for _ in neighbor_ids)
                neighbor_rows = self._conn.execute(
                    f"SELECT id, data_json FROM nodes WHERE id IN ({placeholders}) ORDER BY type, title_lower",
                    list(neighbor_ids),
                ).fetchall()
                for r in neighbor_rows:
                    nb = _public_node(json.loads(r["data_json"]), include_raw=False)
                    deg = degrees.get(nb["id"], 0)
                    nb["degree"] = deg
                    summary = {
                        "id": nb["id"],
                        "type": nb["type"],
                        "title": nb["title"],
                        "core_meaning": nb.get("core_meaning") or "",
                        "image": nb.get("image") or "",
                        "file_path": nb["file_path"],
                        "degree": deg,
                    }
                    if deg > 0:
                        preserved_shared.append(summary)
                    elif nb["type"] in MORPHEME_TYPES:
                        orphans_found.append(summary)

            # 5. Optionally clean up newly orphaned morphemes
            orphans_deleted: list[str] = []
            if cleanup_orphans and orphans_found:
                orphan_id_set = {o["id"] for o in orphans_found}
                cur = self._conn.cursor()
                for orphan in orphans_found:
                    oid = orphan["id"]
                    o_row = self._conn.execute("SELECT data_json FROM nodes WHERE id = ?", (oid,)).fetchone()
                    if o_row:
                        o_data = json.loads(o_row["data_json"])
                        candidate_assets.update(
                            {
                                str(o_data.get("image") or ""),
                                str(o_data.get("audio_uk") or ""),
                                str(o_data.get("audio_us") or ""),
                            }
                        )
                    self._safe_unlink(self.vault_dir / orphan["file_path"])
                    cur.execute("DELETE FROM nodes WHERE id = ?", (oid,))
                    cur.execute("DELETE FROM nodes_fts WHERE id = ?", (oid,))
                    cur.execute("DELETE FROM edges WHERE source = ? OR target = ?", (oid, oid))
                    orphans_deleted.append(oid)

                self._clean_dead_links_across_vault_unlocked(orphan_id_set)
                self._conn.commit()

            # 6. Clean up unreferenced media files & refresh index.md / graph-snapshot.json
            self._cleanup_unreferenced_assets_unlocked(candidate_assets)
            self._refresh_vault_catalog_unlocked()

        result = {
            "deleted": actual_id,
            "preserved_shared": preserved_shared,
            "orphans_found": orphans_found,
            "orphans_deleted": orphans_deleted,
        }
        self._emit_event("node_deleted", result)
        return result

    def audit_orphans(self) -> list[dict[str, Any]]:
        """Return all morpheme nodes (`prefix`, `root`, `suffix`, `particle`) with `degree == 0`."""
        with self._lock:
            degrees = self._compute_degrees_unlocked()
            placeholders = ",".join("?" for _ in MORPHEME_TYPES)
            rows = self._conn.execute(
                f"SELECT id, data_json FROM nodes WHERE type IN ({placeholders}) ORDER BY type, title_lower",
                list(MORPHEME_TYPES),
            ).fetchall()
            orphans: list[dict[str, Any]] = []
            for r in rows:
                nid = r["id"]
                if degrees.get(nid, 0) == 0:
                    obj = _public_node(json.loads(r["data_json"]), include_raw=False)
                    obj["degree"] = 0
                    orphans.append(obj)
            return orphans

    # ------------------------------------------------------------------
    # Pending Queue & Live Agent Activity Persistence
    # ------------------------------------------------------------------

    def _read_json_array_unlocked(self, path: Path) -> list[dict[str, Any]]:
        if not path.is_file():
            return []
        try:
            raw = path.read_text(encoding="utf-8-sig").strip()
            if not raw:
                return []
            parsed = json.loads(raw)
            if isinstance(parsed, list):
                return [x for x in parsed if isinstance(x, dict)]
        except Exception:
            pass
        return []

    def _write_json_array_unlocked(self, path: Path, items: list[dict[str, Any]]) -> None:
        self._atomic_write_text(path, json.dumps(items, ensure_ascii=False, indent=2) + "\n")

    def list_queue(self) -> list[dict[str, Any]]:
        """List all pending/processed word queue items from `vault/queue/pending_words.json`."""
        with self._lock:
            return self._read_json_array_unlocked(self.vault_dir / "queue" / "pending_words.json")

    def enqueue_word(
        self,
        term: str,
        note: str = "",
        source: str = "web",
        task_type: str = "create_node",
        node_id: str | None = None,
        feedback_category: str = "",
    ) -> dict[str, Any]:
        """Enqueue a missing word (`create_node`), AI image redraw (`redraw_image`), or user feedback fix (`fix_node`)."""
        clean_term = str(term or "").strip()
        if not clean_term:
            raise ValueError("term must not be empty")
        raw_task = str(task_type or "").strip().lower()
        if raw_task in ("redraw_image", "fix_node"):
            norm_task = raw_task
        else:
            norm_task = "create_node"
        clean_cat = str(feedback_category or "").strip().lower()
        clean_note = str(note or "").strip()

        queue_path = self.vault_dir / "queue" / "pending_words.json"
        with self._lock:
            items = self._read_json_array_unlocked(queue_path)
            # Reuse existing active queue entry for the same term/node & task_type to prevent duplicates
            for existing in items:
                existing_task = str(existing.get("task_type") or "create_node")
                same_target = (
                    str(existing.get("term") or "").strip().lower() == clean_term.lower()
                    or (node_id and str(existing.get("node_id") or "").strip() == str(node_id).strip())
                )
                if (
                    same_target
                    and existing_task == norm_task
                    and str(existing.get("status") or "") in ACTIVE_QUEUE_STATUSES
                ):
                    if clean_note:
                        prev_note = str(existing.get("note") or "").strip()
                        if norm_task == "fix_node" and prev_note and clean_note not in prev_note:
                            existing["note"] = f"{prev_note} | {clean_note}"
                        else:
                            existing["note"] = clean_note
                    if clean_cat:
                        existing["feedback_category"] = clean_cat
                    if node_id:
                        existing["node_id"] = str(node_id).strip()
                    existing["updated_at"] = now_iso()
                    self._write_json_array_unlocked(queue_path, items)
                    self._emit_event("queue_updated", {"item": existing, "items": items})
                    return existing

            existing_node = self._resolve_node_row_unlocked(node_id or clean_term)
            resolved_nid = str(node_id).strip() if node_id else (existing_node["id"] if existing_node else None)
            slug = re.sub(r"[^a-z0-9]+", "-", clean_term.lower()).strip("-") or "term"
            if norm_task == "redraw_image":
                prefix_tag = "q-img"
            elif norm_task == "fix_node":
                prefix_tag = "q-fix"
            else:
                prefix_tag = "q"
            ts_ms = int(time.time() * 1000)
            ts_sec = ts_ms // 1000
            new_id = f"{prefix_tag}-{ts_sec}-{slug}"
            existing_ids = {str(x.get("id")) for x in items}
            if new_id in existing_ids:
                new_id = f"{prefix_tag}-{ts_ms}-{slug}"

            now = now_iso()
            if norm_task == "redraw_image":
                default_stage_msg = "Đang chờ AI Agent vẽ lại hình ảnh Neo Thị Giác"
            elif norm_task == "fix_node":
                default_stage_msg = "Đang chờ AI Agent đọc phản hồi & sửa lỗi"
            else:
                default_stage_msg = "Đang chờ AI Agent xử lý"

            item: dict[str, Any] = {
                "id": new_id,
                "term": clean_term,
                "task_type": norm_task,
                "feedback_category": clean_cat or ("general" if norm_task == "fix_node" else ""),
                "note": clean_note,
                "source": str(source or "web").strip(),
                "status": "queued",
                "agent_name": "Pending",
                "stage_message": default_stage_msg,
                "node_id": resolved_nid,
                "created_at": now,
                "updated_at": now,
            }
            items.append(item)
            self._write_json_array_unlocked(queue_path, items)

        if norm_task == "redraw_image":
            act_msg = f"Đã đưa yêu cầu AI vẽ lại ảnh cho '{clean_term}' vào hàng đợi ({source})"
        elif norm_task == "fix_node":
            short_note = clean_note[:90] + ("…" if len(clean_note) > 90 else "")
            act_msg = f"Phản hồi sửa lỗi cho '{clean_term}': {short_note}" if short_note else f"Đã gửi phản hồi sửa lỗi cho '{clean_term}'"
        else:
            act_msg = f"Đã thêm '{clean_term}' vào hàng đợi ({source})"

        self.log_agent_activity(
            agent_name="Queue Manager",
            term=clean_term,
            status="queued",
            message=act_msg,
        )
        self._emit_event("queue_updated", {"item": item, "items": items})
        return item

    def update_queue_status(
        self,
        item_id_or_term: str,
        status: str,
        agent_name: str,
        message: str = "",
        node_id: str | None = None,
    ) -> dict[str, Any]:
        """Update stage status for a queued item (auto-creating entry if invoked directly by Agent) and log activity."""
        key = str(item_id_or_term or "").strip()
        if not key:
            raise ValueError("item_id_or_term must not be empty")

        clean_status = str(status or "queued").strip().lower()
        if clean_status not in VALID_QUEUE_STATUSES:
            clean_status = "queued"
        clean_agent = str(agent_name or "Etymology Agent").strip()
        clean_msg = str(message or "").strip()

        queue_path = self.vault_dir / "queue" / "pending_words.json"
        with self._lock:
            items = self._read_json_array_unlocked(queue_path)
            target_item: dict[str, Any] | None = None

            # 1. Exact ID match
            for it in items:
                if str(it.get("id") or "") == key:
                    target_item = it
                    break

            # 2. Active term match -> fallback to most recent term match
            if target_item is None:
                key_low = key.lower()
                for it in reversed(items):
                    if str(it.get("term") or "").strip().lower() == key_low and str(it.get("status")) in ACTIVE_QUEUE_STATUSES:
                        target_item = it
                        break
                if target_item is None:
                    for it in reversed(items):
                        if str(it.get("term") or "").strip().lower() == key_low:
                            target_item = it
                            break

            now = now_iso()
            if target_item is None:
                slug = re.sub(r"[^a-z0-9]+", "-", key.lower()).strip("-") or "term"
                target_item = {
                    "id": f"q-{int(time.time())}-{slug}",
                    "term": key,
                    "note": "",
                    "source": "agent",
                    "status": clean_status,
                    "agent_name": clean_agent,
                    "stage_message": clean_msg or clean_status,
                    "node_id": node_id,
                    "created_at": now,
                    "updated_at": now,
                }
                items.append(target_item)
            else:
                target_item["status"] = clean_status
                target_item["agent_name"] = clean_agent
                if clean_msg:
                    target_item["stage_message"] = clean_msg
                if node_id is not None:
                    target_item["node_id"] = node_id
                elif clean_status == "completed" and not target_item.get("node_id"):
                    resolved = self._resolve_node_row_unlocked(str(target_item.get("term") or ""))
                    if resolved:
                        target_item["node_id"] = resolved["id"]
                target_item["updated_at"] = now

            self._write_json_array_unlocked(queue_path, items)

        activity_entry = self.log_agent_activity(
            agent_name=clean_agent,
            term=str(target_item.get("term") or key),
            status=clean_status,
            message=clean_msg or f"Trạng thái: {clean_status}",
        )
        self._emit_event("queue_updated", {"item": target_item, "activity": activity_entry})
        return target_item

    def remove_queue_item(self, item_id: str) -> bool:
        """Remove an item from `vault/queue/pending_words.json` by ID (or exact term fallback)."""
        key = str(item_id or "").strip()
        if not key:
            return False

        queue_path = self.vault_dir / "queue" / "pending_words.json"
        with self._lock:
            items = self._read_json_array_unlocked(queue_path)
            new_items = [it for it in items if str(it.get("id") or "") != key]
            if len(new_items) == len(items):
                # Fallback to case-insensitive term match if caller passed term
                new_items = [it for it in items if str(it.get("term") or "").strip().lower() != key.lower()]
            removed = len(new_items) < len(items)
            if removed:
                self._write_json_array_unlocked(queue_path, new_items)

        if removed:
            self._emit_event("queue_updated", {"removed_id": key, "items": new_items})
        return removed

    def log_agent_activity(
        self,
        agent_name: str,
        term: str,
        status: str,
        message: str,
    ) -> dict[str, Any]:
        """Append a live Multi-Agent progress entry to `vault/logs/agent_activity.json`."""
        activity_path = self.vault_dir / "logs" / "agent_activity.json"
        with self._lock:
            entries = self._read_json_array_unlocked(activity_path)
            entry: dict[str, Any] = {
                "id": f"act-{int(time.time() * 1000)}-{len(entries) + 1}",
                "timestamp": now_iso(),
                "agent_name": str(agent_name or "Agent").strip(),
                "term": str(term or "").strip(),
                "status": str(status or "queued").strip(),
                "message": str(message or "").strip(),
            }
            entries.append(entry)
            if len(entries) > 500:
                entries = entries[-500:]
            self._write_json_array_unlocked(activity_path, entries)

        self._emit_event("agent_activity", entry)
        return entry

    def get_agent_activity(self, limit: int = 50) -> list[dict[str, Any]]:
        """Return the most recent `limit` agent activity entries (newest first)."""
        max_items = max(1, min(int(limit or 50), 500))
        activity_path = self.vault_dir / "logs" / "agent_activity.json"
        with self._lock:
            entries = self._read_json_array_unlocked(activity_path)
            return list(reversed(entries[-max_items:]))
