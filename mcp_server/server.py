"""Stdio MCP Server (`etymology-graph`) for the Etymology Knowledge Graph Ecosystem.

Implements JSON-RPC 2.0 over `sys.stdin.buffer` / `sys.stdout.buffer` with UTF-8 encoding,
seamlessly supporting BOTH:
  - Modern MCP newline-delimited JSON messages (`2024-11-05` / `2025-03-26`)
  - Classic `Content-Length: <N>\\r\\n\\r\\n` header framing

Never writes logs to `stdout`; any diagnostics go strictly to `sys.stderr`.
"""

from __future__ import annotations

import json
import os
import re
import sys
import traceback
from pathlib import Path
from typing import Any, BinaryIO

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.allomorphs import (  # noqa: E402
    canonicalize_morpheme_id,
    get_canonical_morpheme_info,
    resolve_allomorph_query,
)
from mcp_server import __version__ as SERVER_VERSION  # noqa: E402
from mcp_server.media_fetcher import (  # noqa: E402
    ABSTRACT_MORPHEME_TYPES,
    fetch_node_media,
    fetch_open_image,
    fetch_pronunciation_audio,
    local_slugify_node_id,
)

SERVER_NAME = "etymology-graph"
DEFAULT_PROTOCOL_VERSION = "2024-11-05"

VALID_NODE_TYPES = [
    "word",
    "prefix",
    "root",
    "suffix",
    "particle",
    "phrasal_verb",
    "collocation",
    "idiom",
]

VALID_QUEUE_STATUSES = [
    "queued",
    "analyzing_etymology",
    "fetching_open_media",
    "generating_ai_image",
    "linking_graph",
    "completed",
    "error",
]

_MANAGER_INSTANCE: Any = None


def _log_stderr(msg: str) -> None:
    """Write diagnostic message strictly to stderr."""
    try:
        sys.stderr.write(f"[etymology-graph MCP] {msg}\n")
        sys.stderr.flush()
    except Exception:
        pass


def get_vault_dir() -> Path:
    """Resolve Vault root directory from `ETYMOLOGY_VAULT_DIR` or `<project_root>/vault`."""
    env_val = os.environ.get("ETYMOLOGY_VAULT_DIR", "").strip()
    if env_val:
        return Path(env_val).resolve()
    return (PROJECT_ROOT / "vault").resolve()


def set_manager_for_testing(manager: Any) -> None:
    """Inject a mock or isolated VaultGraphManager instance during unit tests."""
    global _MANAGER_INSTANCE
    _MANAGER_INSTANCE = manager


def get_manager() -> Any:
    """Lazily import and initialize `VaultGraphManager` from `backend.graph_db`."""
    global _MANAGER_INSTANCE
    if _MANAGER_INSTANCE is not None:
        return _MANAGER_INSTANCE

    from backend.graph_db import VaultGraphManager

    vault_dir = get_vault_dir()
    db_env = os.environ.get("ETYMOLOGY_DB_PATH", "").strip()
    db_path = Path(db_env).resolve() if db_env else None

    mgr = VaultGraphManager(vault_dir=vault_dir, db_path=db_path)
    mgr.ensure_vault_dirs()
    try:
        stats = mgr.get_stats()
        if stats.get("total_nodes", 0) == 0:
            nodes_root = vault_dir / "nodes"
            if nodes_root.exists() and any(nodes_root.rglob("*.md")):
                mgr.sync_all_from_vault()
    except Exception as exc:
        _log_stderr(f"Initial vault sync check warning: {exc}")

    _MANAGER_INSTANCE = mgr
    return _MANAGER_INSTANCE


def _clean_link_ids(values: Any) -> list[str]:
    """Normalize wikilinks like `[[prefix-pro|pro-]]` or `prefix-pro` into clean node IDs."""
    if not values:
        return []
    if isinstance(values, str):
        values = [values]
    cleaned: list[str] = []
    seen: set[str] = set()
    for raw in values:
        item = str(raw or "").strip()
        if not item:
            continue
        match = re.match(r"^\[\[([^\]|]+)(?:\|[^\]]*)?\]\]$", item)
        if match:
            item = match.group(1).strip()
        item = canonicalize_morpheme_id(item)
        if item and item not in seen:
            seen.add(item)
            cleaned.append(item)
    return cleaned


TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "name": "etymology_lookup_node",
        "description": (
            "Search or retrieve an etymology node (word, prefix, root, suffix, particle, "
            "phrasal_verb, collocation, idiom) from the Vault & SQLite FTS5 Graph Database, "
            "including its constituent morpheme nodes and 1-2 hop neighborhood subgraph. "
            "ALWAYS call this first before creating nodes so existing prefixes/roots/suffixes are reused."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Node ID (e.g. 'word-prosperity', 'root-sper') or search term / meaning.",
                },
                "include_subgraph": {
                    "type": "boolean",
                    "default": True,
                    "description": "Include full component cards and 1-2 hop neighborhood subgraph on exact match.",
                },
                "depth": {
                    "type": "integer",
                    "enum": [1, 2],
                    "default": 2,
                    "description": "Neighborhood traversal hop depth (1 or 2).",
                },
                "node_type": {
                    "type": "string",
                    "enum": VALID_NODE_TYPES,
                    "description": "Optional filter by node type.",
                },
                "limit": {
                    "type": "integer",
                    "default": 15,
                    "description": "Maximum number of FTS5/fuzzy search hits to return.",
                },
            },
            "required": ["query"],
        },
    },
    {
        "name": "etymology_upsert_node",
        "description": (
            "Create or update a Markdown node file in `vault/nodes/<category>/<id>.md`, "
            "sync edges into SQLite FTS5 + `vault/index.md` + `vault/graph-snapshot.json`, "
            "optionally auto-fetch open image / spatial SVG & UK/US pronunciation audio, "
            "and mark any matching item in `pending_words.json` as completed."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "description": "Canonical node ID (e.g. 'word-prosperity', 'prefix-pro', 'root-sper'). Auto-derived if omitted.",
                },
                "type": {
                    "type": "string",
                    "enum": VALID_NODE_TYPES,
                    "description": "Graph node category.",
                },
                "title": {
                    "type": "string",
                    "description": "Display title (e.g. 'prosperity', 'pro-', '-sper-', '-ity', 'at the expense of').",
                },
                "variants": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Optional surface allomorph variants stored on a canonical morpheme hub "
                        "(e.g. ['im-', 'il-', 'ir-'] on 'prefix-in', or ['-cept-', '-cip-'] on a root). "
                        "NEVER create separate nodes for assimilated prefix/suffix allomorphs."
                    ),
                },
                "core_meaning": {
                    "type": "string",
                    "description": "Concise Vietnamese core meaning shown on cards and graph tooltips.",
                },
                "origin": {
                    "type": "string",
                    "description": "Etymological origin summary (e.g. 'Latin prosperus (pro- + spes)').",
                },
                "ipa_uk": {"type": "string", "description": "British English IPA transcription."},
                "ipa_us": {"type": "string", "description": "American English IPA transcription."},
                "audio_uk": {"type": "string", "description": "Relative vault path to UK audio (e.g. 'assets/audio/word-x-uk.mp3')."},
                "audio_us": {"type": "string", "description": "Relative vault path to US audio (e.g. 'assets/audio/word-x-us.mp3')."},
                "pos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Part(s) of speech (e.g. ['Noun (uncountable)']).",
                },
                "prefixes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Linked prefix node IDs (e.g. ['prefix-pro']).",
                },
                "roots": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Linked root node IDs (e.g. ['root-sper']).",
                },
                "suffixes": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Linked suffix node IDs (e.g. ['suffix-ity']).",
                },
                "particles": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Linked spatial particle node IDs (e.g. ['particle-at', 'particle-of']).",
                },
                "core_words": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Linked core word node IDs for phrasal verbs, collocations, or idioms.",
                },
                "related": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "Default []. ONLY include existing Vault lexical node IDs that share at least one "
                        "identical `root` or `core_word` with this node. NEVER link words merely sharing a "
                        "prefix/suffix or loose thematic association; non-cognate links are automatically stripped."
                    ),
                },
                "image": {
                    "type": "string",
                    "description": "Relative vault image path (e.g. 'assets/images/word-prosperity.jpg').",
                },
                "image_caption": {
                    "type": "string",
                    "description": "Short Vietnamese mnemonic explanation connecting the visual image to the node's core meaning.",
                },
                "formula": {
                    "type": "string",
                    "description": "Morpheme combination formula using [[wikilinks]].",
                },
                "semantic_steps": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "3-step semantic evolution: [Bước 1 (Nghĩa gốc), Bước 2 (Chuyển nghĩa lịch sử/ẩn dụ), Bước 3 (Nghĩa hiện đại)].",
                },
                "meanings_vi": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Vietnamese meanings grouped by POS and nuance.",
                },
                "examples": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": (
                        "2-3 natural, domain-neutral everyday/academic English sentences (Oxford/Cambridge style) "
                        "with the target term **bolded**. Do NOT inject PLC, sensor, electronics, servo, or R&D "
                        "jargon unless the term itself is strictly technical or explicitly requested in queue note."
                    ),
                },
                "tags": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Classification tags (e.g. ['etymology', 'latin']).",
                },
                "auto_fetch_media": {
                    "type": "boolean",
                    "default": True,
                    "description": "Automatically fetch open image / spatial SVG and UK/US pronunciation audio if missing.",
                },
                "media_search_query": {
                    "type": "string",
                    "description": "Concrete 2-3 word English visual keywords for open photo lookup (leave empty or set visual_mode='ai_illustration' for abstract terms).",
                },
                "visual_mode": {
                    "type": "string",
                    "enum": ["auto", "photo", "ai_illustration", "spatial_svg"],
                    "default": "auto",
                    "description": (
                        "Smart visual routing: 'auto' routes concrete nouns/objects to open photos, "
                        "prefix/suffix/particle to spatial_svg, and abstract verbs/adjectives/adverbs/roots/idioms "
                        "directly to 'ai_illustration' (skipping noisy stock searches)."
                    ),
                },
                "force_refresh_audio": {
                    "type": "boolean",
                    "default": False,
                    "description": "Re-download UK/US pronunciation audio and refresh missing IPA even if audio paths already exist (useful for pronunciation feedback fixes).",
                },
                "clear_fields": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Optional list of field names (e.g. ['audio_uk', 'related']) to explicitly clear/reset to empty when resolving user feedback.",
                },
            },
            "required": ["type", "title", "core_meaning"],
        },
    },
    {
        "name": "etymology_delete_node",
        "description": (
            "Smart graph-safe deletion: removes the node's Markdown file, cleans dead [[wikilinks]] "
            "from remaining files, preserves shared prefixes/roots/suffixes still used by other words, "
            "and reports or optionally deletes newly orphaned morphemes."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {
                    "type": "string",
                    "description": "Canonical node ID (or exact title) to delete.",
                },
                "cleanup_orphans": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, also delete newly orphaned zero-degree morpheme nodes.",
                },
            },
            "required": ["node_id"],
        },
    },
    {
        "name": "etymology_fetch_open_media",
        "description": (
            "Fetch open-license mnemonic image (Openverse / Wikimedia Commons, or tailored "
            "high-contrast spatial-metaphor SVG for prefix/suffix/particle) into `vault/assets/images/` "
            "and UK/US pronunciation audio + IPA (Free Dictionary API / Wikimedia) into `vault/assets/audio/`. "
            "Returns `needs_ai_image_fallback: true` when no suitable open image exists so you can "
            "invoke the `image-generator` subagent."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "node_id": {
                    "type": "string",
                    "description": "Canonical node ID (auto-derived from node_type + title if omitted).",
                },
                "node_type": {
                    "type": "string",
                    "enum": VALID_NODE_TYPES,
                    "description": "Node category.",
                },
                "title": {
                    "type": "string",
                    "description": "Word, phrase, or morpheme title.",
                },
                "search_query": {
                    "type": "string",
                    "description": "Concrete English visual search keywords (e.g. 'golden wheat harvest field').",
                },
                "core_meaning": {
                    "type": "string",
                    "description": "Short Vietnamese meaning used to label spatial metaphor SVGs.",
                },
                "fetch_audio": {
                    "type": "boolean",
                    "default": True,
                    "description": "Also download UK/US pronunciation audio and extract IPA.",
                },
                "prefer_photo": {
                    "type": "boolean",
                    "default": False,
                    "description": "Search open photo repositories even for prefix/suffix/particle instead of spatial SVG.",
                },
                "pos": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Part of speech tags (e.g. ['Verb (transitive)']) used by 'auto' visual_mode to distinguish concrete nouns from abstract verbs/adjectives.",
                },
                "visual_mode": {
                    "type": "string",
                    "enum": ["auto", "photo", "ai_illustration", "spatial_svg"],
                    "default": "auto",
                    "description": (
                        "Visual routing mode: 'auto' (default), 'photo' (force open-photo search), "
                        "'ai_illustration' (skip open-photo search for abstract terms/roots/idioms and fetch audio only), "
                        "or 'spatial_svg'."
                    ),
                },
            },
            "required": ["node_type", "title"],
        },
    },
    {
        "name": "etymology_list_pending_queue",
        "description": (
            "List words, image redraw requests (`task_type='redraw_image'`), and user error/feedback "
            "reports (`task_type='fix_node'`) queued in `vault/queue/pending_words.json` along with "
            "recent Multi-Agent activity logs."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "status_filter": {
                    "type": "string",
                    "description": "Filter by status ('queued', 'pending' for all non-completed, 'completed', 'error', or omit for all).",
                },
                "task_type_filter": {
                    "type": "string",
                    "enum": ["all", "create_node", "fix_node", "redraw_image"],
                    "description": "Optional filter by task_type ('fix_node' for user feedback corrections, 'redraw_image' for AI redraws, 'create_node' for new terms).",
                },
            },
        },
    },
    {
        "name": "etymology_update_agent_progress",
        "description": (
            "Broadcast live Multi-Agent pipeline progress to `vault/queue/pending_words.json` and "
            "`vault/logs/agent_activity.json` so the Web App SSE Live Agent Monitor updates in real time."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "term": {
                    "type": "string",
                    "description": "Target word/phrase or queue item ID being processed.",
                },
                "status": {
                    "type": "string",
                    "enum": VALID_QUEUE_STATUSES,
                    "description": "Current pipeline stage.",
                },
                "agent_name": {
                    "type": "string",
                    "description": "Subagent role name (e.g. 'Linguist Subagent', 'Media Curator Subagent', 'Graph Linker Subagent').",
                },
                "message": {
                    "type": "string",
                    "description": "Concise human-readable status message in Vietnamese/English.",
                },
                "node_id": {
                    "type": "string",
                    "description": "Optional canonical node ID once known.",
                },
            },
            "required": ["term", "status", "agent_name", "message"],
        },
    },
    {
        "name": "etymology_audit_orphans",
        "description": (
            "Find zero-degree orphan morpheme nodes (`prefix`, `root`, `suffix`, `particle`) "
            "not connected to any word or phrase, and optionally clean them up."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "delete_orphans": {
                    "type": "boolean",
                    "default": False,
                    "description": "If true, delete all zero-degree orphan morpheme nodes found.",
                }
            },
        },
    },
    {
        "name": "etymology_rebuild_graph",
        "description": (
            "Force a full Vault rescan across `vault/nodes/**/*.md`, rebuilding the local SQLite "
            "FTS5 database, `vault/index.md`, and `vault/graph-snapshot.json`."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {},
        },
    },
]


# ---------------------------------------------------------------------------
# Tool Handlers
# ---------------------------------------------------------------------------


def _tool_lookup_node(args: dict[str, Any]) -> dict[str, Any]:
    mgr = get_manager()
    query = str(args.get("query") or "").strip()
    if not query:
        raise ValueError("'query' must be a non-empty string.")

    include_subgraph = bool(args.get("include_subgraph", True))
    depth = int(args.get("depth", 2))
    depth = 1 if depth <= 1 else 2
    node_type = args.get("node_type")
    if node_type:
        node_type = str(node_type).strip().lower()
    limit = max(1, min(int(args.get("limit", 15)), 100))

    candidates_to_try = [query]
    if node_type:
        slug_cand = local_slugify_node_id(node_type, query)
        if slug_cand not in candidates_to_try:
            candidates_to_try.append(slug_cand)

    allo = resolve_allomorph_query(query, node_type=node_type)
    if allo and allo["canonical_id"] not in candidates_to_try:
        candidates_to_try.append(allo["canonical_id"])

    exact_match = None
    for cand in candidates_to_try:
        if include_subgraph:
            res = mgr.get_node_with_subgraph(cand, depth=depth)
            if res is not None:
                if not node_type or (res.get("node") or {}).get("type") == node_type:
                    exact_match = res
                    break
        else:
            res = mgr.get_node(cand)
            if res is not None:
                if not node_type or res.get("type") == node_type:
                    exact_match = res
                    break

    search_res = mgr.search_nodes(query, node_type=node_type, limit=limit)
    results = search_res.get("results", []) if isinstance(search_res, dict) else []
    elapsed_ms = search_res.get("elapsed_ms", 0.0) if isinstance(search_res, dict) else 0.0

    payload: dict[str, Any] = {
        "found": exact_match is not None or len(results) > 0,
        "exact_match": exact_match,
        "search_results": results,
        "elapsed_ms": elapsed_ms,
    }
    if allo:
        payload["allomorph_redirect"] = {
            "queried": query,
            "variant_id": allo["variant_id"],
            "variant_label": allo["variant_label"],
            "canonical_id": allo["canonical_id"],
            "canonical_title": allo["canonical_title"],
            "all_variants": allo["all_variants"],
            "recommended_wikilink": f"[[{allo['canonical_id']}|{allo['variant_label']}]]",
            "instruction": (
                f"'{allo['variant_label']}' is an assimilated allomorph of canonical '{allo['canonical_title']}' "
                f"({allo['canonical_id']}). Do NOT create '{allo['variant_id']}'; reuse '{allo['canonical_id']}' "
                f"and write [[{allo['canonical_id']}|{allo['variant_label']}]] in prefixes/suffixes and formula."
            ),
        }
    return payload


def _tool_upsert_node(args: dict[str, Any]) -> dict[str, Any]:
    mgr = get_manager()
    vault_dir = get_vault_dir()

    node_type = str(args.get("type") or "").strip().lower()
    if node_type not in VALID_NODE_TYPES:
        raise ValueError(f"Invalid 'type': {node_type!r}. Expected one of {VALID_NODE_TYPES}.")

    title = str(args.get("title") or "").strip()
    if not title:
        raise ValueError("'title' is required.")

    core_meaning = str(args.get("core_meaning") or "").strip()
    if not core_meaning:
        raise ValueError("'core_meaning' is required.")

    node_id = str(args.get("id") or "").strip() or local_slugify_node_id(node_type, title)
    allo = get_canonical_morpheme_info(node_id) if node_type in ("prefix", "suffix") else None
    existing_canonical = mgr.get_node(allo["canonical_id"]) if allo else None

    if allo and existing_canonical:
        # Canonical hub already exists in Vault: delegate straight to mgr.upsert_node so we preserve
        # the canonical hub's SVG/meaning without generating orphan variant SVG files.
        saved_node = mgr.upsert_node(
            {
                "id": node_id,
                "type": node_type,
                "title": title,
                "core_meaning": core_meaning,
                "variants": args.get("variants") or [],
            }
        )
        final_rel_img = str(saved_node.get("image") or "").strip()
        return {
            "status": "reused_canonical_allomorph_hub",
            "node_id": saved_node["id"],
            "canonicalized_from": allo["variant_id"],
            "recommended_wikilink": f"[[{allo['canonical_id']}|{allo['variant_label']}]]",
            "file_path": saved_node.get("file_path", ""),
            "image": final_rel_img,
            "image_source": "existing",
            "vault_absolute_image_path": str((vault_dir / final_rel_img).resolve()) if final_rel_img else "",
            "visual_verification_required": False,
            "bounded_1shot_review_instruction": "",
            "needs_ai_image_fallback": False,
            "target_ai_image_path": f"assets/images/{saved_node['id']}.png",
            "vault_absolute_ai_image_path": str((vault_dir / "assets" / "images" / f"{saved_node['id']}.png").resolve()),
            "audio_uk": saved_node.get("audio_uk", ""),
            "audio_us": saved_node.get("audio_us", ""),
            "stripped_invalid_related": [],
            "queue_completed": False,
            "node": saved_node,
        }

    if allo and not existing_canonical:
        # Redirect new morpheme creation to the canonical hub ID & title
        node_id = allo["canonical_id"]
        title = allo["canonical_title"]

    existing = mgr.get_node(node_id) or {}

    def _pick_str(key: str, default: str = "") -> str:
        if key in args and args[key] is not None and str(args[key]).strip() != "":
            return str(args[key]).strip()
        return str(existing.get(key) or default).strip()

    def _pick_list(key: str, clean_links: bool = False) -> list[str]:
        if key in args and args[key] is not None:
            raw_list = args[key]
        else:
            raw_list = existing.get(key) or []
        if clean_links:
            return _clean_link_ids(raw_list)
        if isinstance(raw_list, str):
            return [raw_list.strip()] if raw_list.strip() else []
        return [str(x).strip() for x in raw_list if str(x).strip()]

    node_data: dict[str, Any] = {
        "id": node_id,
        "type": node_type,
        "title": title,
        "variants": _pick_list("variants"),
        "core_meaning": core_meaning,
        "origin": _pick_str("origin"),
        "ipa_uk": _pick_str("ipa_uk"),
        "ipa_us": _pick_str("ipa_us"),
        "audio_uk": _pick_str("audio_uk"),
        "audio_us": _pick_str("audio_us"),
        "pos": _pick_list("pos"),
        "prefixes": _pick_list("prefixes", clean_links=True),
        "roots": _pick_list("roots", clean_links=True),
        "suffixes": _pick_list("suffixes", clean_links=True),
        "particles": _pick_list("particles", clean_links=True),
        "core_words": _pick_list("core_words", clean_links=True),
        "related": _pick_list("related", clean_links=True),
        "image": _pick_str("image"),
        "image_caption": _pick_str("image_caption"),
        "formula": _pick_str("formula"),
        "semantic_steps": _pick_list("semantic_steps"),
        "meanings_vi": _pick_list("meanings_vi"),
        "examples": _pick_list("examples"),
        "tags": _pick_list("tags") or ["etymology"],
    }

    clear_fields = {str(f).strip() for f in (args.get("clear_fields") or []) if str(f).strip()}
    for cf in clear_fields:
        if cf in ("prefixes", "roots", "suffixes", "particles", "core_words", "related", "pos", "variants", "semantic_steps", "meanings_vi", "examples", "tags"):
            node_data[cf] = []
        elif cf in ("origin", "ipa_uk", "ipa_us", "audio_uk", "audio_us", "image", "image_caption", "formula"):
            node_data[cf] = ""

    auto_fetch_media = bool(args.get("auto_fetch_media", True))
    force_refresh_audio = bool(args.get("force_refresh_audio", False))
    media_search_query = str(args.get("media_search_query") or "").strip()
    visual_mode = str(args.get("visual_mode") or "auto").strip().lower()
    needs_ai_image_fallback = False
    image_source = "existing" if node_data["image"] else "none"

    if auto_fetch_media or force_refresh_audio:
        if auto_fetch_media and not node_data["image"]:
            img_res = fetch_open_image(
                vault_dir=vault_dir,
                node_id=node_id,
                node_type=node_type,
                title=title,
                search_query=media_search_query,
                core_meaning=core_meaning,
                prefer_photo=False,
                create_placeholder=True,
                pos=node_data.get("pos") or [],
                visual_mode=visual_mode,
            )
            if img_res.get("image_path"):
                node_data["image"] = img_res["image_path"]
            image_source = str(img_res.get("source") or "none")
            needs_ai_image_fallback = bool(img_res.get("needs_ai_image_fallback", False))

        if node_type not in ABSTRACT_MORPHEME_TYPES and node_type != "root":
            if force_refresh_audio or (not node_data["audio_uk"] and not node_data["audio_us"]):
                aud_res = fetch_pronunciation_audio(
                    vault_dir=vault_dir,
                    node_id=node_id,
                    word_title=title,
                )
                if aud_res.get("audio_uk"):
                    node_data["audio_uk"] = aud_res["audio_uk"]
                if aud_res.get("audio_us"):
                    node_data["audio_us"] = aud_res["audio_us"]
                if (force_refresh_audio or not node_data["ipa_uk"]) and aud_res.get("ipa_uk"):
                    node_data["ipa_uk"] = aud_res["ipa_uk"]
                if (force_refresh_audio or not node_data["ipa_us"]) and aud_res.get("ipa_us"):
                    node_data["ipa_us"] = aud_res["ipa_us"]

    saved_node = mgr.upsert_node(node_data)

    # Automatically mark matching item in pending_words.json as completed and log activity
    queue_completed = False
    try:
        queue_items = mgr.list_queue() or []
        title_norm = title.lower()
        for q_item in queue_items:
            if not isinstance(q_item, dict):
                continue
            q_term = str(q_item.get("term") or "").strip().lower()
            q_nid = str(q_item.get("node_id") or "").strip()
            if (q_term == title_norm or q_nid == node_id) and q_item.get("status") != "completed":
                q_id = str(q_item.get("id") or q_item.get("term") or title)
                q_task = str(q_item.get("task_type") or "create_node")
                if q_task == "fix_node":
                    msg = f"Đã xử lý phản hồi sửa lỗi & cập nhật node {node_id} ({title})"
                elif q_task == "redraw_image":
                    msg = f"Đã vẽ lại & cập nhật hình ảnh cho node {node_id} ({title})"
                else:
                    msg = f"Hoàn tất lưu node {node_id} ({title}) vào Vault & Graph DB"
                mgr.update_queue_status(
                    q_id,
                    status="completed",
                    agent_name="Graph Linker Subagent",
                    message=msg,
                    node_id=node_id,
                )
                _ensure_activity_logged(
                    mgr,
                    agent_name="Graph Linker Subagent",
                    term=str(q_item.get("term") or title),
                    status="completed",
                    message=msg,
                )
                queue_completed = True
    except Exception as exc:
        _log_stderr(f"Pending queue auto-complete check warning: {exc}")

    final_rel_img = str(saved_node.get("image") or node_data["image"] or "").strip()
    abs_downloaded_img = (
        str((vault_dir / final_rel_img).resolve())
        if final_rel_img and not final_rel_img.startswith(("http://", "https://", "data:"))
        else ""
    )
    requires_1shot_review = image_source in ("wikimedia", "openverse", "pexels", "pixabay")

    return {
        "status": "upserted",
        "node_id": saved_node.get("id", node_id),
        "file_path": saved_node.get("file_path", ""),
        "image": final_rel_img,
        "image_source": image_source,
        "vault_absolute_image_path": abs_downloaded_img,
        "visual_verification_required": requires_1shot_review,
        "bounded_1shot_review_instruction": (
            "Call read_file AT MOST ONCE on vault_absolute_image_path to verify visual clarity & relevance. "
            "If crisp and matching, update image_caption to describe this exact image; if blurry/off-topic, "
            "DO NOT retry open-media search (0 retries) — invoke image-generator ONCE and save to vault_absolute_ai_image_path."
            if requires_1shot_review
            else ""
        ),
        "needs_ai_image_fallback": needs_ai_image_fallback,
        "target_ai_image_path": f"assets/images/{node_id}.png",
        "vault_absolute_ai_image_path": str((vault_dir / "assets" / "images" / f"{node_id}.png").resolve()),
        "audio_uk": saved_node.get("audio_uk", node_data["audio_uk"]),
        "audio_us": saved_node.get("audio_us", node_data["audio_us"]),
        "stripped_invalid_related": saved_node.get("stripped_invalid_related", []),
        "queue_completed": queue_completed,
        "node": saved_node,
    }


def _tool_delete_node(args: dict[str, Any]) -> dict[str, Any]:
    mgr = get_manager()
    raw_id = str(args.get("node_id") or "").strip()
    if not raw_id:
        raise ValueError("'node_id' is required.")
    cleanup_orphans = bool(args.get("cleanup_orphans", False))

    existing = mgr.get_node(raw_id)
    target_id = str(existing.get("id")) if isinstance(existing, dict) and existing.get("id") else raw_id

    result = mgr.delete_node(target_id, cleanup_orphans=cleanup_orphans)
    try:
        mgr.log_agent_activity(
            agent_name="Graph Linker Subagent",
            term=target_id,
            status="completed",
            message=f"Đã xóa node {target_id} (cleanup_orphans={cleanup_orphans})",
        )
    except Exception:
        pass
    return result


def _tool_fetch_open_media(args: dict[str, Any]) -> dict[str, Any]:
    vault_dir = get_vault_dir()
    node_type = str(args.get("node_type") or "word").strip().lower()
    if node_type not in VALID_NODE_TYPES:
        raise ValueError(f"Invalid 'node_type': {node_type!r}. Expected one of {VALID_NODE_TYPES}.")

    title = str(args.get("title") or "").strip()
    if not title:
        raise ValueError("'title' is required.")

    node_id = str(args.get("node_id") or "").strip() or local_slugify_node_id(node_type, title)
    allo = get_canonical_morpheme_info(node_id) if node_type in ("prefix", "suffix") else None
    if allo:
        node_id = allo["canonical_id"]
        title = allo["canonical_title"]
    search_query = str(args.get("search_query") or "").strip()
    core_meaning = str(args.get("core_meaning") or "").strip()
    fetch_audio = bool(args.get("fetch_audio", True))
    prefer_photo = bool(args.get("prefer_photo", False))
    visual_mode = str(args.get("visual_mode") or "auto").strip().lower()
    raw_pos = args.get("pos") or []
    pos_list = [str(p).strip() for p in raw_pos] if isinstance(raw_pos, list) else [str(raw_pos)]

    media = fetch_node_media(
        vault_dir=vault_dir,
        node_id=node_id,
        node_type=node_type,
        title=title,
        search_query=search_query,
        core_meaning=core_meaning,
        fetch_audio=fetch_audio,
        prefer_photo=prefer_photo,
        create_placeholder=False,
        pos=pos_list,
        visual_mode=visual_mode,
    )
    rel_img = str(media.get("image_path") or "").strip()
    abs_img = (
        str((vault_dir / rel_img).resolve())
        if rel_img and not rel_img.startswith(("http://", "https://", "data:"))
        else ""
    )
    requires_1shot_review = str(media.get("image_source") or "") in (
        "wikimedia",
        "openverse",
        "pexels",
        "pixabay",
    )
    media["vault_absolute_image_path"] = abs_img
    media["visual_verification_required"] = requires_1shot_review
    media["bounded_1shot_review_instruction"] = (
        "Call read_file AT MOST ONCE on vault_absolute_image_path BEFORE writing image_caption. "
        "Pass -> write image_caption matching this exact photo. "
        "Fail (blurry/cluttered/off-topic) -> STOP open search immediately (0 retries) and invoke image-generator ONCE."
        if requires_1shot_review
        else ""
    )
    media["vault_absolute_ai_image_path"] = str(
        (vault_dir / "assets" / "images" / f"{node_id}.png").resolve()
    )
    if allo:
        media["canonicalized_from"] = allo["variant_id"]
        media["canonical_id"] = allo["canonical_id"]
        media["recommended_wikilink"] = f"[[{allo['canonical_id']}|{allo['variant_label']}]]"
    return media


def _tool_list_pending_queue(args: dict[str, Any]) -> dict[str, Any]:
    mgr = get_manager()
    status_filter = args.get("status_filter")
    task_type_filter = str(args.get("task_type_filter") or "").strip().lower()
    items = mgr.list_queue() or []

    if status_filter:
        sf = str(status_filter).strip().lower()
        if sf == "pending":
            items = [it for it in items if isinstance(it, dict) and it.get("status") != "completed"]
        elif sf != "all":
            items = [it for it in items if isinstance(it, dict) and it.get("status") == sf]

    if task_type_filter and task_type_filter != "all":
        items = [
            it
            for it in items
            if isinstance(it, dict) and str(it.get("task_type") or "create_node") == task_type_filter
        ]

    summary_by_task_type: dict[str, int] = {"create_node": 0, "fix_node": 0, "redraw_image": 0}
    for it in items:
        if isinstance(it, dict):
            tt = str(it.get("task_type") or "create_node")
            summary_by_task_type[tt] = summary_by_task_type.get(tt, 0) + 1

    activity = []
    try:
        activity = mgr.get_agent_activity(20) or []
    except Exception:
        pass

    return {
        "count": len(items),
        "summary_by_task_type": summary_by_task_type,
        "items": items,
        "recent_activity": activity,
    }


def _ensure_activity_logged(
    mgr: Any,
    agent_name: str,
    term: str,
    status: str,
    message: str,
) -> None:
    """Append to `agent_activity.json` if `update_queue_status` did not already append an identical entry."""
    try:
        recent = mgr.get_agent_activity(1) or []
        if recent and isinstance(recent[0], dict):
            top = recent[0]
            if (
                top.get("agent_name") == agent_name
                and top.get("status") == status
                and top.get("message") == message
                and str(top.get("term") or "").lower() == term.lower()
            ):
                return
        mgr.log_agent_activity(agent_name=agent_name, term=term, status=status, message=message)
    except Exception as exc:
        _log_stderr(f"log_agent_activity warning: {exc}")


def _tool_update_agent_progress(args: dict[str, Any]) -> dict[str, Any]:
    mgr = get_manager()
    term = str(args.get("term") or "").strip()
    status = str(args.get("status") or "").strip()
    agent_name = str(args.get("agent_name") or "").strip()
    message = str(args.get("message") or "").strip()
    node_id = args.get("node_id")
    if node_id is not None:
        node_id = str(node_id).strip() or None

    if not term:
        raise ValueError("'term' is required.")
    if status not in VALID_QUEUE_STATUSES:
        raise ValueError(f"Invalid 'status': {status!r}. Expected one of {VALID_QUEUE_STATUSES}.")
    if not agent_name:
        raise ValueError("'agent_name' is required.")

    queue_item = mgr.update_queue_status(
        term,
        status=status,
        agent_name=agent_name,
        message=message,
        node_id=node_id,
    )
    _ensure_activity_logged(mgr, agent_name=agent_name, term=term, status=status, message=message)

    return {
        "updated": True,
        "queue_item": queue_item,
    }


def _tool_audit_orphans(args: dict[str, Any]) -> dict[str, Any]:
    mgr = get_manager()
    delete_orphans = bool(args.get("delete_orphans", False))
    orphans = mgr.audit_orphans() or []
    deleted_ids: list[str] = []

    if delete_orphans and orphans:
        for item in orphans:
            oid = str(item.get("id") if isinstance(item, dict) else item).strip()
            if oid:
                mgr.delete_node(oid, cleanup_orphans=False)
                deleted_ids.append(oid)

    return {
        "orphans_count": len(orphans),
        "orphans_found": orphans,
        "deleted_orphans": deleted_ids,
    }


def _tool_rebuild_graph(_args: dict[str, Any]) -> dict[str, Any]:
    mgr = get_manager()
    sync_result = mgr.sync_all_from_vault()
    stats = mgr.get_stats()
    return {
        "status": "rebuilt",
        "sync": sync_result,
        "stats": stats,
    }


TOOL_DISPATCH = {
    "etymology_lookup_node": _tool_lookup_node,
    "etymology_upsert_node": _tool_upsert_node,
    "etymology_delete_node": _tool_delete_node,
    "etymology_fetch_open_media": _tool_fetch_open_media,
    "etymology_list_pending_queue": _tool_list_pending_queue,
    "etymology_update_agent_progress": _tool_update_agent_progress,
    "etymology_audit_orphans": _tool_audit_orphans,
    "etymology_rebuild_graph": _tool_rebuild_graph,
}


# ---------------------------------------------------------------------------
# JSON-RPC 2.0 Request Dispatcher & Dual-Framing Stdio Loop
# ---------------------------------------------------------------------------


def handle_jsonrpc_message(msg: dict[str, Any]) -> dict[str, Any] | None:
    """Process a single JSON-RPC 2.0 request or notification and return response (or None)."""
    if not isinstance(msg, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request"},
        }

    method = str(msg.get("method") or "")
    has_id = "id" in msg
    req_id = msg.get("id")
    params = msg.get("params") if isinstance(msg.get("params"), dict) else {}

    # Notifications (no "id") never produce a response
    if not has_id:
        return None

    if method == "initialize":
        requested_ver = str(params.get("protocolVersion") or "").strip()
        negotiated_ver = (
            requested_ver if requested_ver.startswith("202") else DEFAULT_PROTOCOL_VERSION
        )
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": negotiated_ver,
                "capabilities": {
                    "tools": {"listChanged": False},
                },
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                },
            },
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": req_id, "result": {}}

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {"tools": TOOLS_SCHEMA},
        }

    if method == "resources/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"resources": []}}

    if method == "prompts/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"prompts": []}}

    if method == "tools/call":
        tool_name = str(params.get("name") or "").strip()
        tool_args = params.get("arguments")
        if not isinstance(tool_args, dict):
            tool_args = {}

        handler = TOOL_DISPATCH.get(tool_name)
        if handler is None:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {
                    "code": -32602,
                    "message": f"Unknown tool: {tool_name!r}",
                },
            }

        try:
            payload = handler(tool_args)
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(payload, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": False,
                },
            }
        except Exception as exc:
            _log_stderr(f"Tool error in {tool_name}: {exc}\n{traceback.format_exc()}")
            err_payload = {
                "error": str(exc),
                "tool": tool_name,
            }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [
                        {
                            "type": "text",
                            "text": json.dumps(err_payload, ensure_ascii=False, indent=2),
                        }
                    ],
                    "isError": True,
                },
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {
            "code": -32601,
            "message": f"Method not found: {method}",
        },
    }


def _read_exact(stream: BinaryIO, num_bytes: int) -> bytes:
    """Read exact `num_bytes` from a binary stream, handling partial reads cleanly."""
    chunks: list[bytes] = []
    remaining = num_bytes
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def read_framed_message(stdin_buf: BinaryIO) -> tuple[Any, str] | tuple[None, None]:
    """Read one JSON-RPC message supporting BOTH newline-delimited JSON and `Content-Length:` headers.

    Returns `(parsed_json, framing_mode)` where `framing_mode` is `'ndjson'` or `'content-length'`,
    or `(None, None)` on EOF.
    """
    while True:
        first_line = stdin_buf.readline()
        if not first_line:
            return None, None

        stripped = first_line.strip()
        if not stripped:
            continue

        # Mode 1: Newline-delimited JSON (starts directly with '{' or '[')
        if stripped.startswith((b"{", b"[")):
            parsed = json.loads(stripped.decode("utf-8"))
            return parsed, "ndjson"

        # Mode 2: LSP / MCP Content-Length header block
        content_length: int | None = None
        hdr_line = first_line
        while True:
            s_hdr = hdr_line.strip()
            if not s_hdr:
                break
            if b":" in s_hdr:
                k, v = s_hdr.split(b":", 1)
                if k.strip().lower() == b"content-length":
                    content_length = int(v.strip())
            hdr_line = stdin_buf.readline()
            if not hdr_line:
                break

        if content_length is None or content_length < 0:
            raise ValueError(f"Invalid stdio framing header: {first_line!r}")

        body = _read_exact(stdin_buf, content_length)
        if len(body) < content_length:
            return None, None

        parsed = json.loads(body.decode("utf-8"))
        return parsed, "content-length"


def write_framed_message(stdout_buf: BinaryIO, payload: Any, framing_mode: str) -> None:
    """Write a JSON-RPC response matching the client's detected framing mode."""
    if framing_mode == "content-length":
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        stdout_buf.write(header)
        stdout_buf.write(raw)
        stdout_buf.flush()
    else:
        raw = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        stdout_buf.write(raw + b"\n")
        stdout_buf.flush()


def serve_stdio(
    stdin_buf: BinaryIO | None = None,
    stdout_buf: BinaryIO | None = None,
) -> None:
    """Run the main blocking stdio JSON-RPC server loop."""
    in_stream = stdin_buf if stdin_buf is not None else sys.stdin.buffer
    out_stream = stdout_buf if stdout_buf is not None else sys.stdout.buffer
    last_framing = "ndjson"

    while True:
        try:
            message, framing = read_framed_message(in_stream)
            if message is None or framing is None:
                break
            last_framing = framing
        except json.JSONDecodeError as exc:
            _log_stderr(f"JSON decode error: {exc}")
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {exc}"},
            }
            write_framed_message(out_stream, err_resp, last_framing)
            continue
        except Exception as exc:
            _log_stderr(f"Framing error: {exc}")
            break

        if isinstance(message, list):
            responses = []
            for item in message:
                resp = handle_jsonrpc_message(item)
                if resp is not None:
                    responses.append(resp)
            if responses:
                write_framed_message(out_stream, responses, framing)
        else:
            resp = handle_jsonrpc_message(message)
            if resp is not None:
                write_framed_message(out_stream, resp, framing)


if __name__ == "__main__":
    serve_stdio()
