# Tasks: `001-etymology-knowledge-graph`

## Workstream 1 — Backend & SQLite Graph Engine (`Backend & Graph DB Engineer`)
- [x] **T1.1** Implement `backend/vault_parser.py` (YAML frontmatter + `[[wikilink]]` parser/renderer + `vault/index.md` Karpathy Wiki generator, resilient to manual user edits in `.md` files).
- [x] **T1.2** Implement `backend/graph_db.py` (`VaultGraphManager` with SQLite 3.50.4 `nodes`, `edges`, `nodes_fts` FTS5 virtual table, fuzzy fallback, 1–2 hop subgraph query, smart delete + wikilink cleanup + orphan detector, queue & agent activity persistence, and `vault/graph-snapshot.json` exporter).
- [x] **T1.3** Implement `backend/watcher.py` (background File Watcher polling `vault/nodes/**/*.md`, `vault/queue/pending_words.json`, and `vault/logs/agent_activity.json` for external edits/deletions/additions and triggering callbacks).
- [x] **T1.4** Implement `backend/api_server.py` (`ThreadingHTTPServer` on port `8765` serving REST endpoints, `/api/events` SSE live broadcast stream, `/vault/assets/*` static media, and `frontend/*` UI) + `start-app.ps1`.

## Workstream 2 — MCP Server, Media Fetcher & Multi-Agent Plugin (`MCP Server & Skill Developer`)
- [x] **T2.1** Implement `mcp_server/media_fetcher.py` (Open-source image search & download via Wikimedia Commons API / Openverse API with User-Agent compliance, Free Dictionary API / Wikimedia UK & US pronunciation audio downloader, and clean vector SVG spatial-metaphor generator for abstract prefixes/suffixes/particles).
- [x] **T2.2** Implement `mcp_server/server.py` (Stdio MCP Server exposing all 8 `etymology_*` tools wired to `VaultGraphManager` and `media_fetcher`).
- [x] **T2.3** Author Antigravity Plugin `.agents/plugins/etymology-graph/` (`plugin.json`, `mcp_config.json`, `assets/logo.svg`, `rules/AGENTS.md`, and Multi-Agent `skills/etymology-tutor-graph/SKILL.md` documenting parallel Linguist / Media Curator / Graph Linker subagent orchestration and live SSE queue progress reporting).

## Workstream 3 — Reference Web App with Interactive Graph, Voice & Live Agent Monitor (`Frontend Graph & Voice UI Engineer`)
- [x] **T3.1** Build modern dark/light-capable Knowledge Studio layout (`frontend/index.html`, `frontend/css/styles.css`) with instant search bar, Mic Voice Search button, Node Type filters, Queue badge, and split Reading + Interactive Graph workspace.
- [x] **T3.2** Build `frontend/js/graph-engine.js` (60-FPS HTML5 Canvas Force-Directed Graph rendering circular node images, color-coded type rings, directional edge labels, hover tooltips, 1-hop/2-hop depth toggle, type filters, zoom/pan/drag, and single-click navigation).
- [x] **T3.3** Build `frontend/js/voice-audio.js` (Web Speech API STT Microphone search + UK/US Vault MP3 player with Web Speech TTS fallback for words & example sentences).
- [x] **T3.4** Build `frontend/js/api.js` & `frontend/js/app.js` (8-part Etymology View with visual morpheme breakdown cards, Missing-Word "Add to AI Pending Queue" prompt, Structured + Raw `.md` File Editor Modal + Image Upload/Open-Search Replacer, Smart Delete Dialog with Orphan Morpheme Review, and SSE-driven Live Queue & Agent Activity Monitor drawer/tab).

## Workstream 4 — Seed Migration, Media Hydration & End-to-End QA (`Seed Migration & QA Engineer`)
- [x] **T4.1** Implement & run `scripts/seed_vault.py` to convert all 11 entries from `Thiết Lập Gia Sư Etymology.md` (`prosperity`, `recruit`, `finest`, `inferior`, `nevertheless`, `gradually`, `securely`, `at the expense of`, `pertinent`, `perceive`, `intact`) plus all shared `prefix`, `root`, `suffix`, `particle`, and key related words into `vault/` with real downloaded Wikimedia/open images, spatial SVGs, and UK/US audio (64 Nodes, 144 Edges, 64 Images, 22 Audio files).
- [x] **T4.2** Implement & run `tests/test_system_e2e.py` verifying `< 10ms` search (`0.61–1.14ms`), Create, Read subgraph, Update via API & direct `.md` file edit (Watcher 2-way sync), Smart Delete preserving shared morphemes & detecting orphans, and MCP JSON-RPC tool calls.
- [x] **T4.3** Verify `vault/` compatibility with `understand-anything` (`parse-knowledge-base.py` -> 64 Karpathy Wiki articles, 0 unresolved wikilinks) and visually test the running Web App on `http://127.0.0.1:8765` via `browser` subagent.
