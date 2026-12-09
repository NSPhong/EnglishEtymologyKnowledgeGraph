# Implementation Plan & Interface Contracts: `001-etymology-knowledge-graph`

This document is the **strict integration contract** shared across all parallel Build Subagents. Every module MUST adhere exactly to the paths, schemas, Python method signatures, and HTTP/MCP contracts defined below.

---

## 1. Runtime & Zero-Fragility Stack
- **Backend & MCP Runtime:** Python 3.13.13 using standard library `sqlite3` (v3.50.4 with FTS5), `http.server.ThreadingHTTPServer`, `threading`, `json`, `re`, `difflib`, `pathlib`, plus `requests` (installed) / `urllib.request`. Zero external C-extension compilation required.
- **Frontend Stack:** Pure modular ES6 (`frontend/index.html`, `frontend/css/styles.css`, `frontend/js/*.js`) with a custom 60-FPS HTML5 Canvas Force-Directed Graph Engine (renders circular node thumbnail images, typed color rings, edge labels, pan/zoom/drag/click, 1-hop/2-hop toggle), Web Speech API STT + Vault Audio/TTS player, Structured & Raw `.md` Editor Modal, Smart Delete Orphan Modal, and Live SSE Agent Queue Monitor. Works 100% offline.

---

## 2. Canonical Directory Structure
- `vault/` — Portable Google-Drive-ready Single Source of Truth:
  - `vault/index.md` — Karpathy Wiki catalog (`## Words`, `## Phrases`, `## Prefixes`, `## Roots`, `## Suffixes`, `## Particles`) with `- [[node-id|title]] — summary` bullets.
  - `vault/graph-snapshot.json` — Full portable JSON snapshot (`{"generated_at": "...", "stats": {...}, "nodes": [...], "edges": [...]}`) for instant Android APK / offline load.
  - `vault/nodes/words/*.md` (`type: word`)
  - `vault/nodes/phrases/*.md` (`type: phrasal_verb | collocation | idiom`)
  - `vault/nodes/prefixes/*.md` (`type: prefix`)
  - `vault/nodes/roots/*.md` (`type: root`)
  - `vault/nodes/suffixes/*.md` (`type: suffix`)
  - `vault/nodes/particles/*.md` (`type: particle`)
  - `vault/assets/images/*` — Local images (`.jpg`, `.png`, `.svg`, `.webp`)
  - `vault/assets/audio/*` — Local audio (`.mp3`, `.ogg`)
  - `vault/queue/pending_words.json` — Pending queue items array
  - `vault/logs/agent_activity.json` — Agent activity log entries array
- `.cache/etymology_graph.sqlite` — Rebuildable local SQLite FTS5 Graph Database (never needs Google Drive sync).
- `backend/` — `vault_parser.py`, `graph_db.py`, `watcher.py`, `api_server.py`
- `mcp_server/` — `media_fetcher.py`, `server.py`
- `frontend/` — `index.html`, `css/styles.css`, `js/api.js`, `js/graph-engine.js`, `js/voice-audio.js`, `js/app.js`
- `.agents/plugins/etymology-graph/` — Antigravity Plugin (`plugin.json`, `mcp_config.json`, `assets/logo.svg`, `rules/AGENTS.md`, `skills/etymology-tutor-graph/SKILL.md`)

---

## 3. Canonical Node & Edge JSON Contract

### 3.1 Node Object (`dict` / JSON)
```json
{
  "id": "word-prosperity",
  "type": "word",
  "title": "prosperity",
  "core_meaning": "Sự thịnh vượng, phồn vinh",
  "origin": "Latin prosperus (pro- + spes)",
  "ipa_uk": "/prɒsˈper.ə.ti/",
  "ipa_us": "/prɑːˈsper.ə.t̬i/",
  "audio_uk": "assets/audio/word-prosperity-uk.mp3",
  "audio_us": "assets/audio/word-prosperity-us.mp3",
  "pos": ["Noun (uncountable)"],
  "prefixes": ["prefix-pro"],
  "roots": ["root-sper"],
  "suffixes": ["suffix-ity"],
  "particles": [],
  "core_words": [],
  "related": ["word-prosper", "word-prosperous", "word-despair", "word-desperate"],
  "image": "assets/images/word-prosperity.jpg",
  "image_caption": "Cánh đồng mùa gặt trù phú dưới nắng vàng — biểu trưng cho trạng thái mọi việc thuận lợi đúng như kỳ vọng.",
  "formula": "[[prefix-pro|pro-]] *(thuận hướng)* + [[root-sper|-sper-]] *(hy vọng)* + [[suffix-ity|-ity]] *(trạng thái)* → **prosperity**",
  "semantic_steps": [
    "Bước 1 (Nghĩa gốc): Ghép thành tính từ Latin prosperus ('diễn ra đúng như kỳ vọng'), thêm -ity chỉ danh từ trạng thái.",
    "Bước 2 (Chuyển nghĩa lịch sử): Từ trạng thái 'thuận theo ước nguyện' mở rộng sang sự hanh thông trong mùa màng, thương mại.",
    "Bước 3 (Nghĩa hiện đại): Sự thịnh vượng, phồn vinh và sung túc bền vững về kinh tế hoặc đời sống."
  ],
  "meanings_vi": [
    "(Noun): Sự thịnh vượng, sự phồn vinh (trạng thái phát triển mạnh mẽ và giàu có về kinh tế của một quốc gia, khu vực hoặc doanh nghiệp).",
    "(Noun): Sự sung túc, sự phát đạt, thành công trong cuộc sống cá nhân hay gia đình."
  ],
  "examples": [
    "Long-term economic **prosperity** depends heavily on continuous investment in education and technological innovation.",
    "People traditionally exchange red envelopes during the Lunar New Year to wish one another health, happiness, and **prosperity**."
  ],
  "tags": ["etymology", "latin"],
  "file_path": "nodes/words/word-prosperity.md",
  "updated_at": "2026-12-09T11:15:00+07:00",
  "raw_markdown": "..."
}
```
- Valid `type` values: `"word"`, `"prefix"`, `"root"`, `"suffix"`, `"particle"`, `"phrasal_verb"`, `"collocation"`, `"idiom"`.
- Node folder mapping by `type`:
  - `"word"` -> `nodes/words/<id>.md`
  - `"prefix"` -> `nodes/prefixes/<id>.md`
  - `"root"` -> `nodes/roots/<id>.md`
  - `"suffix"` -> `nodes/suffixes/<id>.md`
  - `"particle"` -> `nodes/particles/<id>.md`
  - `"phrasal_verb" | "collocation" | "idiom"` -> `nodes/phrases/<id>.md`
- ID helper `slugify_node_id(node_type: str, title: str) -> str`:
  - Strips leading/trailing hyphens from morphemes (`-sper-` -> `sper`, `pro-` -> `pro`, `-ity` -> `ity`) and prefixes with `<type>-<slug>` (e.g. `prefix-pro`, `root-sper`, `suffix-ity`, `word-prosperity`, `collocation-at-the-expense-of`).
- Frontmatter link lists (`prefixes`, `roots`, `suffixes`, `particles`, `core_words`, `related`) are serialized in `.md` YAML as `["[[prefix-pro|pro-]]"]` or `["[[prefix-pro]]"]` for Karpathy Wiki / Obsidian compatibility, and normalized to clean node IDs `["prefix-pro"]` in the parsed Python/JSON `dict`!

### 3.2 Edge Object
```json
{
  "source": "word-prosperity",
  "target": "root-sper",
  "relation": "HAS_ROOT"
}
```
Relation types:
- `HAS_PREFIX` (`source` -> `prefix`)
- `HAS_ROOT` (`source` -> `root`)
- `HAS_SUFFIX` (`source` -> `suffix`)
- `USES_PARTICLE` (`source` -> `particle`)
- `COMPOSED_OF_WORD` (`source` -> `word`)
- `RELATED_TO` (`source` -> `related` or body `[[wikilink]]`)

### 3.3 Queue Item & Agent Activity Schemas
`vault/queue/pending_words.json`:
```json
[
  {
    "id": "q-1765253000-resilient",
    "term": "resilient",
    "note": "",
    "source": "web",
    "status": "queued",
    "agent_name": "Pending",
    "stage_message": "Đang chờ AI Agent xử lý",
    "node_id": null,
    "created_at": "2026-12-09T11:15:00+07:00",
    "updated_at": "2026-12-09T11:15:00+07:00"
  }
]
```
Valid `status` values: `"queued"`, `"analyzing_etymology"`, `"fetching_open_media"`, `"generating_ai_image"`, `"linking_graph"`, `"completed"`, `"error"`.

`vault/logs/agent_activity.json`:
```json
[
  {
    "id": "act-1",
    "timestamp": "2026-12-09T11:15:05+07:00",
    "agent_name": "Linguist Subagent",
    "term": "resilient",
    "status": "analyzing_etymology",
    "message": "Đang tách tiền tố re- + gốc -sil- (salire: nhảy bật lại)"
  }
]
```

---

## 4. Python Backend Module Signatures (`backend/`)

### 4.1 `backend/vault_parser.py`
- `slugify_node_id(node_type: str, title: str) -> str`
- `parse_markdown_file(md_path: Path, vault_dir: Path) -> dict`
- `render_node_markdown(node: dict, title_lookup: dict[str, str] | None = None) -> str`
- `generate_index_markdown(nodes: list[dict]) -> str`

### 4.2 `backend/graph_db.py`
Class `VaultGraphManager`:
- `__init__(self, vault_dir: Path | str, db_path: Path | str | None = None)`
- `ensure_vault_dirs(self) -> None`
- `sync_all_from_vault(self) -> dict` -> returns `{"nodes_count": int, "edges_count": int}`
- `sync_single_file(self, md_path: Path) -> dict | None`
- `handle_deleted_file(self, md_path: Path) -> str | None`
- `get_stats(self) -> dict` -> `{"total_nodes": int, "total_edges": int, "by_type": dict, "pending_queue": int, "orphans_count": int}`
- `search_nodes(self, query: str, node_type: str | None = None, limit: int = 25) -> dict` -> `{"results": list[dict], "elapsed_ms": float}`
- `get_full_graph(self) -> dict` -> `{"nodes": list[dict], "edges": list[dict], "stats": dict}`
- `get_node(self, node_id_or_title: str) -> dict | None`
- `get_node_with_subgraph(self, node_id_or_title: str, depth: int = 2) -> dict | None` -> returns:
  ```json
  {
    "node": { ... },
    "components": {
      "prefixes": [ ...full node dicts... ],
      "roots": [ ... ],
      "suffixes": [ ... ],
      "particles": [ ... ],
      "core_words": [ ... ]
    },
    "subgraph": {
      "nodes": [ ...lightweight or full node dicts with degree... ],
      "edges": [ ... ]
    }
  }
  ```
- `upsert_node(self, node_data: dict) -> dict`
- `update_raw_markdown(self, node_id: str, raw_markdown: str) -> dict`
- `delete_node(self, node_id: str, cleanup_orphans: bool = False) -> dict` -> returns `{"deleted": str, "preserved_shared": list[dict], "orphans_found": list[dict], "orphans_deleted": list[str]}`
- `audit_orphans(self) -> list[dict]`
- `list_queue(self) -> list[dict]`
- `enqueue_word(self, term: str, note: str = "", source: str = "web") -> dict`
- `update_queue_status(self, item_id_or_term: str, status: str, agent_name: str, message: str = "", node_id: str | None = None) -> dict`
- `remove_queue_item(self, item_id: str) -> bool`
- `log_agent_activity(self, agent_name: str, term: str, status: str, message: str) -> dict`
- `get_agent_activity(self, limit: int = 50) -> list[dict]`

---

## 5. HTTP REST & SSE API Contract (`backend/api_server.py`, Port `8765`)
All `/api/*` endpoints return UTF-8 JSON with CORS headers (`Access-Control-Allow-Origin: *`).
- `GET /` and static paths -> Serves `frontend/index.html` and `frontend/*`
- `GET /vault/assets/<subpath>` -> Serves files from `vault/assets/<subpath>`
- `GET /api/health` -> `{"status": "ok", "stats": manager.get_stats()}`
- `GET /api/graph` -> `manager.get_full_graph()`
- `GET /api/search?q=<str>&type=<str>&limit=<int>` -> `manager.search_nodes(...)`
- `GET /api/nodes/<id>?depth=<1|2>` -> `manager.get_node_with_subgraph(id, depth)` (404 if not found)
- `POST /api/nodes` -> Body: node dict -> `manager.upsert_node(body)`
- `PUT /api/nodes/<id>` -> If `"raw_markdown"` in body (and `"mode": "raw"`), calls `manager.update_raw_markdown(id, body["raw_markdown"])`; otherwise merges with existing node and calls `manager.upsert_node(...)`
- `POST /api/nodes/<id>/media` -> Body: `{"image_data_url"?: str, "image_url"?: str, "open_search_query"?: str, "image_caption"?: str}` -> Saves/fetches image into `vault/assets/images/` and updates node!
- `DELETE /api/nodes/<id>?cleanup_orphans=<true|false>` -> `manager.delete_node(id, cleanup_orphans)`
- `GET /api/orphans` -> `{"orphans": manager.audit_orphans()}`
- `GET /api/queue` -> `{"items": manager.list_queue(), "activity": manager.get_agent_activity(60)}`
- `POST /api/queue` -> Body: `{"term": str, "note"?: str}` -> `manager.enqueue_word(...)`
- `PATCH /api/queue/<id_or_term>` -> Body: `{"status": str, "agent_name": str, "message"?: str, "node_id"?: str}` -> `manager.update_queue_status(...)`
- `DELETE /api/queue/<id>` -> `manager.remove_queue_item(id)`
- `POST /api/resync` -> `manager.sync_all_from_vault()`
- `GET /api/events` -> Server-Sent Events (`text/event-stream`), sending `event: update\ndata: {"type": "...", "payload": ...}\n\n` whenever nodes, queue, or `.md` files change + heartbeat every 15s.

---

## 6. MCP Server Tools (`mcp_server/server.py`, Server Name: `etymology-graph`)
JSON-RPC 2.0 over Stdio supporting both Content-Length and newline-delimited JSON framing (standard MCP 2024-11-05 / 2025-03-26).
Tools exposed:
1. `etymology_lookup_node` (`query`, `include_subgraph=True`, `depth=2`)
2. `etymology_upsert_node` (full structured node fields + optional `auto_fetch_media=True`, `media_search_query`)
3. `etymology_delete_node` (`node_id`, `cleanup_orphans=False`)
4. `etymology_fetch_open_media` (`node_id`, `node_type`, `title`, `search_query`, `core_meaning`, `fetch_audio=True`) -> Searches Wikimedia Commons / Openverse for open-license image (or generates crisp spatial-metaphor SVG badge for abstract `prefix`/`suffix`/`particle` when requested or as instant visual diagram), downloads locally to `vault/assets/images/`, fetches UK/US pronunciation MP3 from Free Dictionary API / Wikimedia into `vault/assets/audio/`, and returns paths + status (`needs_ai_image_fallback: bool`).
5. `etymology_list_pending_queue` (`status_filter=None`)
6. `etymology_update_agent_progress` (`term`, `status`, `agent_name`, `message`, `node_id=None`)
7. `etymology_audit_orphans` (`delete_orphans=False`)
8. `etymology_rebuild_graph` ()
