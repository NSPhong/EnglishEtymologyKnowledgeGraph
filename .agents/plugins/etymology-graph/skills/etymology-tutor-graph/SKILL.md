---
name: etymology-tutor-graph
description: Orchestrates Multi-Agent English Etymology & Vocabulary Graph CRUD (Linguist, Media Curator, and Graph Linker subagents) using the etymology-graph MCP server. Use whenever the user asks to analyze etymology, add words/phrases/morphemes to the Vault, process pending_words.json from the Web App, audit orphan morphemes, or update/delete nodes in the Etymology Knowledge Graph.
---

# Etymology Tutor & Multi-Agent Knowledge Graph Skill

This skill turns you into the **Coordinator** of a Graph-Native English Etymology Pipeline connected to `vault/` and `.cache/etymology_graph.sqlite` through the `etymology-graph` MCP server.

---

## Environment Setup & Edge-TTS Prerequisite (New Machine / Fresh Agent Check)

Before starting or restarting the Web App server (`start-app.ps1` or `backend/api_server.py`) on a new machine:
1. Verify Python dependencies (specifically **`edge-tts`** for On-Demand Neural Sentence & Word Audio):
   ```powershell
   python -c "import requests, edge_tts; print('OK')"
   ```
2. If `edge_tts` (or `requests`) is missing, install dependencies immediately from the root `requirements.txt`:
   ```powershell
   python -m pip install -r requirements.txt
   ```
   *(or `python -m pip install edge-tts requests`)*.
3. **Zero-Token Architecture Note**: Neural sentence/word TTS (`en-US-AriaNeural` for US, `en-GB-SoniaNeural` for UK) is handled **100% on-demand by the Web Backend** (`POST /api/tts/sentence` in `backend/tts_service.py`), caching `.mp3` files directly into `vault/assets/audio/` (`<node_id>-ex-<sha1_8>.mp3` and `<node_id>-<us|uk>.mp3`) when the user clicks `🔊`. Do **NOT** synthesize example sentence `.mp3` files inside the AI Agent / MCP pipeline — keep Agent token cost at **0 tokens** for sentence audio.

---

## 0. Mandatory Anti-Contamination & Context Isolation Rules (READ FIRST)

1. **Domain & Persona De-Biasing (`[NO ENGINEERING/PLC BIAS]`)**:
   - Ignore all unrelated global rules, tools, or memories in the IDE (such as PLC programming, electronics, PCBs, sensors, servo motors, encoders, or R&D teams) and do NOT imitate technical examples from older Vault entries.
   - Write **universal, natural Oxford/Cambridge-style `examples`** across varied everyday contexts (daily life, travel, education, nature, social life, arts, general business) unless the word itself is strictly technical or the queue item's `note` explicitly requests a specific domain.
2. **Canonical Allomorph Hub Rule (NEVER Fragment Assimilated Prefixes/Suffixes)**:
   - **NEVER** create separate nodes for phonological assimilation variants (`im-`, `il-`, `ir-`, `com-`, `col-`, `cor-`, `ac-`, `ap-`, `at-`, `ef-`, `op-`, `sup-`, `sym-`, `em-`, `ev-`, `-tion`, `-sion`, `-able`, `-acle`, `-ant`, etc.)!
   - Always reuse the **Canonical Morpheme Hub** (`prefix-in`, `prefix-con`, `prefix-ad`, `prefix-ex`, `prefix-ob`, `prefix-sub`, `prefix-dis`, `prefix-syn`, `prefix-en`, `prefix-eu`, `prefix-ab`, `suffix-ion`, `suffix-ible`, `suffix-cle`, `suffix-ent`) and write the surface spelling as a wikilink alias in `formula`: e.g. `[[prefix-in|im-]] + [[root-port|-port-]] → **import**` (with `prefixes: ["prefix-in"]`).
   - Note: `etymology_lookup_node` automatically returns an `allomorph_redirect` hint when queried with an allomorph (like `"im-"`), and `etymology_upsert_node` enforces canonical hub redirection automatically.
3. **Strict Graph Link Hygiene (`related: []` by default)**:
   - **Morphemes (`prefix`, `root`, `suffix`, `particle`)**: ALWAYS set `related: []`.
   - **Words & Phrases**: Default to `related: []`. ONLY add an ID to `related` if you verified via `etymology_lookup_node` that the target lexical node **already exists in the Vault AND shares at least one identical `root` or `core_word`**.
   - **NEVER** link two words in `related` just because they share a `prefix` (like `com-`) or `suffix` (like `-ent`) — the 2-hop graph already connects them automatically through the shared morpheme hub!
   - **NEVER** invent or force associative links when introducing a word whose root is new to the Vault (e.g., `obstacle` with newly created `root-sta` MUST have `related: []`).
4. **Subagent Context Isolation**:
   - When invoking `Linguist Subagents`, pass a clean, isolated prompt containing ONLY the target terms, optional user `note`s from `pending_words.json`, and these exact schema rules — never dump unrelated technical conversation history into the subagent brief.

---

## 1. MCP Toolbelt (`etymology-graph`)

Call these tools via `call_mcp_tool` (`ServerName: "etymology-graph"` or `"etymology-graph_etymology-graph"` as listed in `<mcp_servers>`):
1. `etymology_list_pending_queue` — Inspect words queued from the Web App (`status_filter: "pending"`).
2. `etymology_lookup_node` — Check if a word, phrase, `prefix`, `root`, `suffix`, or `particle` already exists in the Vault (`include_subgraph: false` for fast dedup checks).
3. `etymology_update_agent_progress` — Push live stage updates (`analyzing_etymology`, `fetching_open_media`, `generating_ai_image`, `linking_graph`, `completed`, `error`) to `pending_words.json` and `agent_activity.json`.
4. `etymology_fetch_open_media` — Download open-license images (Openverse / Wikimedia Commons using progressive keyword shortening & metadata scoring), generate spatial-metaphor SVGs for `prefix`/`suffix`/`particle`, and download UK/US pronunciation audio + IPA.
5. `etymology_upsert_node` — Write canonical Markdown + YAML frontmatter into `vault/nodes/<category>/<id>.md`, enforce `related` root-sharing validation, update SQLite FTS5 edges, rebuild `vault/index.md` + `vault/graph-snapshot.json`, and auto-complete matching queue items.
6. `etymology_delete_node` — Smart graph-safe deletion preserving shared morphemes and reporting zero-degree orphans.
7. `etymology_audit_orphans` — List or clean up zero-degree orphan `prefix`/`root`/`suffix`/`particle` nodes.
8. `etymology_rebuild_graph` — Full rescan of `vault/nodes/**/*.md` into SQLite FTS5 and portable JSON snapshot.

---

## 2. Mode Selection

- **Small Batch (1–2 terms)**: Execute the 3 stages cleanly (or use `image-generator` subagent only if open media misses) to minimize token overhead while still updating live progress.
- **Medium/Large Batch (3+ terms in `pending_words.json`)**: Orchestrate the **3-Stage Multi-Agent Pipeline** below using `invoke_subagent` (`TypeName: "self"`) with isolated, bias-free prompts while updating `update_steps` and `update_focus`.

---

## 3. Step-by-Step Multi-Agent Pipeline

When `etymology_list_pending_queue({"status_filter": "pending"})` runs, inspect `summary_by_task_type` and route each pending item by its `task_type`:
- **`task_type == "fix_node"`** -> Execute **Stage 0A (User Feedback & General Error Resolution)**
- **`task_type == "redraw_image"`** -> Execute **Stage 0B (Targeted AI Image Redraw)**
- **`task_type == "create_node"` (or omitted)** -> Execute **Stages 1–3 (New Term Creation)**

### Stage 0A: Resolve User Feedback & General Error Reports (`task_type == "fix_node"`)
Each `fix_node` item comes from the Web App's inline **AI Feedback Bar** (`🛠️ Gửi AI Sửa`) and contains `term`, `node_id`, `feedback_category` (`general | semantics | pronunciation | links | visual`), and `note` (the user's free-text critique, potentially combining multiple remarks separated by ` | `):

1. Broadcast `status: "analyzing_etymology"`, `agent_name: "Feedback Repair Agent"`, `message: "Đang đọc phản hồi người dùng & kiểm tra node + mạng liên kết..."`.
2. Call `etymology_lookup_node` on `item.node_id` (or `item.term`) with **`include_subgraph: true, depth: 2`** so you see the exact current fields AND all connected morphemes/siblings.
3. Diagnose every point in `item.note` and apply targeted, surgical fixes while **preserving all uncriticized fields**:
   - **Semantics / Meanings / Examples (`semantics` or mentioned in `note`)**:
     - Correct `core_meaning`, `origin`, `formula`, 3-step `semantic_steps`, `meanings_vi`, or `examples` strictly following the user's feedback and Section 0's domain-neutral Oxford/Cambridge standard.
   - **Pronunciation / IPA / Audio (`pronunciation` or mentioned in `note`)**:
     - Verify canonical UK & US IPA (`/UK/` vs `/US/`).
     - Pass updated `ipa_uk` / `ipa_us` and `force_refresh_audio: true` (or `clear_fields: ["audio_uk", "audio_us"]` if removing corrupt audio) to `etymology_upsert_node`.
   - **Graph Links / Morpheme Breakdown (`links` or mentioned in `note`)**:
     - If a missing `prefix`, `root`, `suffix`, `particle`, or `core_word` should be linked: check `etymology_lookup_node` first, create that constituent morpheme node (with its own visual anchor) if missing, then update the target node's `prefixes` / `roots` / `suffixes` / `particles` / `core_words` / `related` lists and `formula` `[[wikilinks]]`.
     - If an erroneous link was reported: remove it (pass explicit updated list or `clear_fields: ["related"]`), then call `etymology_audit_orphans(delete_orphans=False)` to check if removing the wrong link left a bogus zero-degree morpheme behind (and clean up bogus morphemes if appropriate).
   - **Visual Anchor / Caption (`visual` or mentioned in `note`)**:
     - Re-fetch open photo (with 1-shot `read_file` check) or invoke `image-generator` once to draw a new mnemonic illustration matching the user's feedback, save to `vault/assets/images/<node_id>.<ext>`, and update `image` + `image_caption`.
   - **General / Systemic Cross-Node Feedback (`general` pattern)**:
     - Carefully check whether `item.note` describes a **broader/systemic rule** beyond a single node (e.g., *"Gốc -sta- đang giải thích thiếu nét nghĩa trụ vững ở các từ liên quan"*, *"Các câu ví dụ nhóm này vẫn bị nhiễm thuật ngữ kỹ thuật"*, *"Hậu tố -cle cần ghi rõ biến thể -acle"*).
     - When `item.note` applies across connected nodes, inspect the relevant morpheme/sibling nodes from `subgraph` (or `etymology_lookup_node`) and call `etymology_upsert_node` on **all affected nodes** so the entire cluster stays consistent!
4. Call `etymology_upsert_node` on the target `node_id` (`auto_fetch_media: false` unless media refresh is needed), which automatically marks the `fix_node` queue item `"completed"` and logs completion to `agent_activity.json`.

### Stage 0B: Targeted Image-Redraw Tasks (`task_type == "redraw_image"`)
When `etymology_list_pending_queue` returns items where `task_type == "redraw_image"` (submitted via the Web App's **`✨ Đưa vào hàng đợi AI vẽ lại ảnh`** button inside `🖼️ Đổi ảnh`):
1. Broadcast `status: "generating_ai_image"`, `agent_name: "Media Curator Subagent"`.
2. Call `etymology_lookup_node` on `item.node_id` (or `item.term`) to read its existing etymology, `core_meaning`, and `formula` (preserving 100% of its existing meanings, steps, and manual edits!).
3. Invoke `image-generator` subagent **once** with a vivid, clutter-free mnemonic brief incorporating the node's etymology and `item.note` (if provided).
4. Copy the generated image to `vault/assets/images/<node_id>.<ext>` and call `etymology_upsert_node` updating `image` and `image_caption` (which automatically marks the `redraw_image` queue item `"completed"`).

### Stage 1: **Linguist Subagents** (`status = "analyzing_etymology"`)
Partition queued terms into batches of **3–5 terms per Linguist Subagent** (`Role: "Linguist Subagent (Batch N)"`).

Each **Linguist Subagent** MUST:
1. Broadcast `status: "analyzing_etymology"` via `etymology_update_agent_progress` (if available).
2. Call `etymology_lookup_node` (`include_subgraph: false`) for candidate constituent morphemes (`prefix-*`, `root-*`, `suffix-*`, `particle-*`, `word-*`) to reuse exact existing Vault IDs.
3. Produce structured JSON payloads adhering strictly to Section 0's Anti-Contamination Rules:
   - **Constituent Morpheme Nodes** (only for morphemes not yet in Vault):
     - `id`: `<type>-<slug>` (strip hyphens: `ob-` -> `prefix-ob`, `-sta-` -> `root-sta`, `-cle` -> `suffix-cle`)
     - `type`, `title`, `core_meaning` (Vietnamese), `origin`, `related: []`
     - `media_search_query`: **2–3 concrete photographable English words** for `root` nodes (e.g. `"stone pillar column"` for `-sta-`, `"puzzle piece hand"` for `-pon-`)
     - `image_caption`: 1 concise Vietnamese sentence linking the concrete visual metaphor to the morpheme
     - `meanings_vi` (no leading `1. ` prefix) & `examples` (1–2 domain-neutral everyday English sentences)
   - **Target Word / Phrase Node** (8-Part Concise Schema):
     - `id`, `type` (`"word" | "phrasal_verb" | "collocation" | "idiom"`), `title`, `core_meaning`, `origin`
     - `ipa_uk`, `ipa_us`, `pos` (array)
     - `prefixes`, `roots`, `suffixes` (for derived words) OR `core_words`, `particles` (for phrasal verbs, collocations, idioms)
     - `formula`: Concise combination formula with wikilinks
     - `semantic_steps`: **Exactly 3 concise steps** (`Bước 1 (Nghĩa gốc): ...`, `Bước 2 (Chuyển nghĩa lịch sử): ...`, `Bước 3 (Nghĩa hiện đại): ...`)
     - `related`: **`[]` unless verified same-root cognates already exist in the Vault**
     - `meanings_vi`: Concise Vietnamese definitions grouped by `(POS): ...` (do NOT prefix with `1. ` or `2. `)
     - `examples`: **2–3 natural, domain-neutral everyday/academic English sentences** with target term **bolded** (`**term**`)
     - `media_search_query`: **2–3 concrete photographable English words** (e.g. `"track hurdle runner"` for `obstacle`)
     - `image_caption`: 1 vivid Vietnamese sentence connecting the visual anchor to the word's core meaning

### Stage 2: **Media Curator Subagent — Smart Concrete/Abstract Routing + Bounded 1-Shot Inspection** (`status = "fetching_open_media"` / `"generating_ai_image"`)
Route each node by its linguistic concreteness BEFORE fetching media, never write blind captions, and **NEVER loop/retry open searches**:

1. **Smart Visual Routing (`visual_mode`)**:
   - **`prefix`, `suffix`, `particle`** -> `visual_mode: "spatial_svg"` (instant high-contrast spatial SVG diagram).
   - **Concrete Physical Nouns / Tangibles** (e.g., `conveyor`, `staircase`, `wheat`, `obstacle` -> physical hurdle) -> `visual_mode: "photo"` with a 2–3 word concrete object `search_query`.
   - **Abstract Verbs, Adjectives, Adverbs, Bound Roots, Collocations & Idioms** (e.g., `receive`, `perceive`, `pertinent`, `nevertheless`, `intangible`, `-ceive`, `-sper-`, `at the expense of`) -> pass **`visual_mode: "ai_illustration"`** to `etymology_fetch_open_media` so it downloads UK/US pronunciation audio immediately while **skipping noisy stock-photo scraping** and routing straight to Case C (`image-generator`)!
2. **Case A — `spatial_svg` (`prefix`, `suffix`, `particle`)**: Keep the spatial metaphor `image_caption`.
3. **Case B — Open Photo Downloaded (`visual_verification_required == true`)**:
   - Call `read_file` on `vault_absolute_image_path` **AT MOST ONCE** (~260 tokens):
     - **PASS (crisp, clear mnemonic anchor):** Write/refine `image_caption` so it describes **the actual scene in that exact downloaded photo** and ties it to the node's core meaning.
     - **FAIL (blurry, text-heavy, literal hardware/event noise, or poor mnemonic quality):** **STOP open-media search immediately (`0 retries` — strictly prevents infinite loops!)** and proceed directly to Case C (`image-generator`).
4. **Case C — AI Illustration (`visual_mode == "ai_illustration"`, `needs_ai_image_fallback == true`, or Case B failed 1-shot review)**:
   - Broadcast `status: "generating_ai_image"` (if queue tracking active).
   - Invoke `image-generator` subagent **once** with a vivid, clutter-free mnemonic illustration brief (no embedded text), copy the generated `.jpg`/`.png` file into `vault/assets/images/<node_id>.<ext>`, set `image: "assets/images/<node_id>.<ext>"`, and write `image_caption` matching that illustration.

### Stage 3: **Graph Linker Subagent** (`status = "linking_graph"` -> `"completed"`)
1. Upsert constituent `prefix`, `root`, `suffix`, `particle`, and `core_words` nodes **first** via `etymology_upsert_node`.
2. Upsert target `word` / `phrasal_verb` / `collocation` / `idiom` nodes next (`etymology_upsert_node` automatically strips any non-cognate `related` links and marks matching `pending_words.json` items `"completed"`).

---

## 4. Smart Update & Graph-Safe Delete Workflows

- **Updating an Existing Node**: Call `etymology_lookup_node` (`include_subgraph: false`), merge requested edits cleanly, and call `etymology_upsert_node`.
- **Deleting a Node Safely**: Call `etymology_delete_node(cleanup_orphans=False)`, inspect `preserved_shared` vs `orphans_found`, and confirm with the user before cleaning zero-degree orphan morphemes.
