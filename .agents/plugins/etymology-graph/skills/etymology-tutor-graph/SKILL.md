---
name: etymology-tutor-graph
description: Orchestrates Multi-Agent English Etymology & Vocabulary Graph CRUD (Linguist, Media Curator, and Graph Linker subagents) using the etymology-graph MCP server. Use whenever the user asks to analyze etymology, add words/phrases/morphemes to the Vault, process pending_words.json from the Web App, audit orphan morphemes, or update/delete nodes in the Etymology Knowledge Graph.
---

# Etymology Tutor & Multi-Agent Knowledge Graph Skill

This skill turns you into the **Coordinator** of a Graph-Native English Etymology Pipeline connected to `vault/` and `.cache/etymology_graph.sqlite` through the `etymology-graph` MCP server.

---

## 1. MCP Toolbelt (`etymology-graph`)

Always call these tools via `call_mcp_tool` (`ServerName: "etymology-graph"`):
1. `etymology_list_pending_queue` — Inspect words queued from the Web App (`status_filter: "pending"`).
2. `etymology_lookup_node` — Check if a word, phrase, `prefix`, `root`, `suffix`, or `particle` already exists in the Vault (`include_subgraph: true`).
3. `etymology_update_agent_progress` — Push live stage updates (`analyzing_etymology`, `fetching_open_media`, `generating_ai_image`, `linking_graph`, `completed`, `error`) to `pending_words.json` and `agent_activity.json` for the Web App SSE Monitor.
4. `etymology_fetch_open_media` — Download open-license images (Openverse / Wikimedia Commons), generate tailored spatial-metaphor SVGs for `prefix`/`suffix`/`particle`, and download UK/US pronunciation audio + IPA.
5. `etymology_upsert_node` — Write canonical Markdown + YAML frontmatter into `vault/nodes/<category>/<id>.md`, update SQLite FTS5 edges, rebuild `vault/index.md` + `vault/graph-snapshot.json`, and auto-complete matching queue items.
6. `etymology_delete_node` — Smart graph-safe deletion preserving shared morphemes and reporting zero-degree orphans.
7. `etymology_audit_orphans` — List or clean up zero-degree orphan `prefix`/`root`/`suffix`/`particle` nodes.
8. `etymology_rebuild_graph` — Full rescan of `vault/nodes/**/*.md` into SQLite FTS5 and portable JSON snapshot.

---

## 2. Mode Selection

- **Single Term (1 word or phrase)**: You may execute the 3 pipeline stages directly (or delegate `image-generator` only if open media misses), still calling `etymology_update_agent_progress` at each stage so the Web App Live Monitor reflects your work.
- **Batch / Pending Queue (2+ terms or processing `pending_words.json`)**: Orchestrate the **3-Stage Multi-Agent Pipeline** below using `invoke_subagent` (`TypeName: "self"` for Linguist / Media Curator / Graph Linker workers, and `TypeName: "image-generator"` for AI fallback illustrations) while updating `update_steps` and `update_focus` in Antigravity IDE!

---

## 3. Step-by-Step Multi-Agent Pipeline (Batch & Queue Processing)

### Step 0: Queue Discovery & Deduplication Check
1. If the user asks to process the pending queue, call `etymology_list_pending_queue` with `{"status_filter": "pending"}`.
2. Partition target terms into batches of **3–5 terms per Linguist Subagent** so parallel analysis stays fast, focused, and concise.
3. Call `etymology_lookup_node` on existing shared roots/prefixes if helpful, or instruct subagents to look up morphemes before creating new ones.

---

### Stage 1: Parallel **Linguist Subagents** (`status = "analyzing_etymology"`)
Launch parallel subagents via `invoke_subagent` (`TypeName: "self"`, `Role: "Linguist Subagent (Batch N)"`).

Each **Linguist Subagent** MUST:
1. For every assigned term, immediately broadcast:
   ```json
   {
     "term": "<term>",
     "status": "analyzing_etymology",
     "agent_name": "Linguist Subagent",
     "message": "Đang phân tách hình vị (Prefix / Root / Suffix), IPA UK/US và chuỗi 3 bước chuyển nghĩa..."
   }
   ```
   via `etymology_update_agent_progress`.
2. Call `etymology_lookup_node` for candidate constituent morphemes (`prefix-*`, `root-*`, `suffix-*`, `particle-*`, `word-*`) so existing Vault IDs and titles are reused identically.
3. Produce a structured JSON payload for:
   - **Constituent Morpheme Nodes** (any `prefix`, `root`, `suffix`, `particle`, or `core_words` not yet in the Vault, or needing enrichment):
     - `id`: `<type>-<slug>` (strip hyphens: `pro-` -> `prefix-pro`, `-sper-` -> `root-sper`, `-ity` -> `suffix-ity`, `off` -> `particle-off`)
     - `type`, `title`, `core_meaning` (Vietnamese), `origin`
     - `media_search_query`: Concrete English visual metaphor keywords for `root` nodes (e.g. `"sprouting green seed sunlight"` for `-sper-` / hope, `"crescent moon growing sprout"` for `-cresc-` / grow)
     - `image_caption`: 1 concise Vietnamese sentence explaining how the visual image anchors the morpheme's core meaning
     - `meanings_vi` & `examples` (1–2 short examples showing words built from this morpheme)
   - **Target Word / Phrase Node** (following the strict **8-Part Concise Schema**):
     - `id`, `type` (`"word" | "phrasal_verb" | "collocation" | "idiom"`), `title`, `core_meaning`, `origin`
     - `ipa_uk`, `ipa_us`, `pos` (array)
     - **Single Derived Words**: populate `prefixes`, `roots`, `suffixes` (canonical IDs)
     - **Phrasal Verbs / Collocations / Idioms**: populate `core_words` and `particles` (canonical IDs), emphasizing spatial/metaphorical particle imagery!
     - `formula`: Concise combination formula with wikilinks, e.g.:
       `"[[prefix-re|re-]] *(ngược lại)* + [[root-sil|-sil-]] *(nhảy bật)* + [[suffix-ent|-ent]] *(tính chất)* → **resilient**"`
     - `semantic_steps`: **Exactly 3 concise steps**:
       1. `"Bước 1 (Nghĩa gốc): ..."` (Literal Latin/Greek/PIE/spatial combination)
       2. `"Bước 2 (Chuyển nghĩa lịch sử): ..."` (Physical -> abstract / metaphorical bridge)
       3. `"Bước 3 (Nghĩa hiện đại): ..."` (Current crisp usage nuance)
     - `related`: 2–5 sibling words/phrases sharing the same root/morpheme (e.g. `["word-prosper", "word-despair"]`)
     - `meanings_vi`: Concise Vietnamese definitions grouped by `(POS): ...`
     - `examples`: 2–3 natural English sentences with the target term **bolded** (`**term**`)
     - `media_search_query`: Concrete, photographable 2–4 word English visual query (e.g. `"bamboo bending wind storm"` for `resilient`)
     - `image_caption`: 1 vivid Vietnamese sentence connecting the image to the word's etymological core

---

### Stage 2: **Media Curator Subagent** (`status = "fetching_open_media"` / `"generating_ai_image"`)
Pass the Linguist JSON specs to a **Media Curator Subagent** (`TypeName: "self"`, `Role: "Media Curator Subagent"`) — or execute directly for small batches:

1. For each target term, broadcast `status: "fetching_open_media"`, `agent_name: "Media Curator Subagent"` via `etymology_update_agent_progress`.
2. Call `etymology_fetch_open_media` for each new/missing-image constituent morpheme AND each target word/phrase:
   - `prefix`, `suffix`, `particle` -> instantly generates a high-contrast mnemonic `spatial_svg` in `vault/assets/images/<id>.svg`.
   - `root`, `word`, `phrasal_verb`, `collocation`, `idiom` -> searches Openverse & Wikimedia Commons (`640px` fast thumbnail) + downloads UK/US `.mp3`/`.ogg` pronunciation audio into `vault/assets/audio/`.
3. **AI Image Fallback (`needs_ai_image_fallback == true`)**:
   - Whenever `etymology_fetch_open_media` returns `"needs_ai_image_fallback": true`:
     1. Broadcast `status: "generating_ai_image"`, `agent_name: "Media Curator Subagent"`, `message: "Không tìm thấy ảnh nguồn mở phù hợp — đang tạo ảnh minh họa gợi nhớ bằng AI..."`.
     2. Invoke `invoke_subagent` with `TypeName: "image-generator"` and a vivid, clutter-free mnemonic illustration brief (no embedded text clutter, clear central visual metaphor matching `image_caption`).
     3. Copy the saved image file returned by `image-generator` to `vault_absolute_ai_image_path` (`vault/assets/images/<node_id>.png`) using Python `shutil.copyfile` or PowerShell `Copy-Item -Force`, and set `image: "assets/images/<node_id>.png"`.
4. Populate `image`, `audio_uk`, `audio_us`, and fill any missing `ipa_uk` / `ipa_us` on every node payload.

---

### Stage 3: **Graph Linker Subagent** (`status = "linking_graph"` -> `"completed"`)
Pass the media-enriched node payloads to the **Graph Linker Subagent** (`TypeName: "self"`, `Role: "Graph Linker Subagent"`):

1. Broadcast `status: "linking_graph"`, `agent_name: "Graph Linker Subagent"`, `message: "Đang liên kết các node hình vị và cập nhật SQLite Graph DB..."`.
2. **Upsert Order (Bottom-Up Graph Integrity)**:
   - First call `etymology_upsert_node` for all constituent `prefix`, `root`, `suffix`, `particle`, and `core_words` nodes (`auto_fetch_media: false` if media was already curated in Stage 2, or `true` as safety net).
   - If an existing morpheme node already exists in the Vault, merge its `related` list rather than overwriting existing connections.
   - Next call `etymology_upsert_node` for each target `word` / `phrasal_verb` / `collocation` / `idiom` node. (`etymology_upsert_node` automatically marks matching items in `pending_words.json` as `"completed"` and logs completion to `agent_activity.json`!)
3. If a term was not in `pending_words.json` or needs explicit final confirmation, call `etymology_update_agent_progress` with `status: "completed"`, `agent_name: "Graph Linker Subagent"`, `node_id: "<node_id>"`.

---

## 4. Smart Update & Graph-Safe Delete Workflows

- **Updating an Existing Node**:
  1. Call `etymology_lookup_node` (`include_subgraph: false`) to inspect current fields.
  2. Merge user-requested changes (new meanings, refined semantic steps, updated `image_caption`, or re-fetched media via `etymology_fetch_open_media`) and call `etymology_upsert_node`.
- **Deleting a Node Safely**:
  1. Call `etymology_delete_node` with `cleanup_orphans: false` first.
  2. Inspect the returned `preserved_shared` (morphemes kept because other words still link to them) and `orphans_found` (morphemes whose degree dropped to `0`).
  3. Report both lists clearly to the user and ask whether they want to keep the zero-degree morphemes in their morpheme library or remove them via `etymology_audit_orphans(delete_orphans=True)` / `etymology_delete_node`.
