# Etymology Knowledge Graph — Always-On Project Rules

When looking up, adding, updating, deleting, or batch-processing English words, prefixes, roots, suffixes, spatial particles, phrasal verbs, collocations, or idioms in this workspace:

1. **Portable Markdown Vault is the Single Source of Truth (`vault/`)**:
   - Every graph entity lives as a human-readable Markdown file under `vault/nodes/{words,phrases,prefixes,roots,suffixes,particles}/<id>.md` with local media in `vault/assets/images/` and `vault/assets/audio/`.
   - Never bypass the Vault by writing directly to `.cache/etymology_graph.sqlite`; always use the `etymology-graph` MCP Server tools (`etymology_lookup_node`, `etymology_upsert_node`, `etymology_delete_node`, `etymology_fetch_open_media`, `etymology_list_pending_queue`, `etymology_update_agent_progress`, `etymology_audit_orphans`, `etymology_rebuild_graph`), which atomically update the `.md` files, SQLite FTS5 graph database, `vault/index.md`, and `vault/graph-snapshot.json`.

2. **Deduplicate & Reuse Shared Morphemes First**:
   - Always call `etymology_lookup_node` before creating a `prefix`, `root`, `suffix`, `particle`, or core `word`.
   - Canonical node ID format: `<type>-<slug>` with leading/trailing hyphens stripped from morphemes (`prefix-pro`, `root-sper`, `suffix-ity`, `particle-off`, `word-prosperity`, `collocation-at-the-expense-of`).
   - Upsert constituent morpheme nodes (`prefix`, `root`, `suffix`, `particle`, `core_words`) **before** upserting the target word/phrase so every graph edge points to a complete, image-equipped node.

3. **Concise 8-Part Etymology Standard**:
   Every `word` / `phrasal_verb` / `collocation` / `idiom` node MUST be concise, crisp, and structured with:
   1. **Target Term + UK/US IPA + Local UK/US Audio** (`ipa_uk`, `ipa_us`, `audio_uk`, `audio_us`)
   2. **Part of Speech** (`pos`, e.g. `["Noun (uncountable)"]`)
   3. **Morpheme / Component Links** (`prefixes`, `roots`, `suffixes` OR `core_words`, `particles`)
   4. **3-Step Semantic Combination Logic** (`formula` using `[[node-id|label]]` wikilinks + `semantic_steps` with exact 3 steps: `Bước 1 (Nghĩa gốc)`, `Bước 2 (Chuyển nghĩa lịch sử / ẩn dụ)`, `Bước 3 (Nghĩa hiện đại)`)
   5. **Related Graph Links** (`related` IDs sharing the same root, prefix, or semantic contrast)
   6. **Vietnamese Meanings** (`meanings_vi`, concise definitions grouped by POS/nuance)
   7. **Natural English Examples** (`examples`, 2–3 realistic sentences with the target term **bolded**)
   8. **Visual Mnemonic Anchor** (`image` + `image_caption` in Vietnamese explaining *why* the image anchors the core meaning)

4. **Mandatory Local Image + Open-Media-First Strategy**:
   - Every node (`word`, `phrase`, `prefix`, `root`, `suffix`, `particle`) **MUST** have a local image under `vault/assets/images/` and a concise `image_caption`.
   - Call `etymology_fetch_open_media` first:
     - Abstract `prefix`, `suffix`, and `particle` nodes automatically get a high-contrast spatial-metaphor SVG diagram (`spatial_svg`).
     - Concrete `root`, `word`, and phrase nodes search Openverse & Wikimedia Commons (`iiurlwidth=640`) and download UK/US pronunciation audio from Free Dictionary API / Wikimedia.
   - **AI Image Fallback**: Whenever `etymology_fetch_open_media` (or `etymology_upsert_node`) returns `"needs_ai_image_fallback": true`, invoke the `image-generator` subagent to generate a vivid mnemonic illustration, copy/save the PNG to `vault/assets/images/<node_id>.png` (`vault_absolute_ai_image_path`), and update the node's `image` field to `"assets/images/<node_id>.png"`.

5. **Dual-Layer Live Progress Monitoring**:
   - When processing single or queued terms (`vault/queue/pending_words.json`), broadcast each pipeline transition (`analyzing_etymology` -> `fetching_open_media` -> `generating_ai_image` -> `linking_graph` -> `completed`) via `etymology_update_agent_progress` so the Web App's Live SSE Agent Monitor stays synchronized in real time.
   - For multi-word requests or pending queue processing, read and follow the `etymology-tutor-graph` skill.
