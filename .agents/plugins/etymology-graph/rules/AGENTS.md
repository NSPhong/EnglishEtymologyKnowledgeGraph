# Etymology Knowledge Graph — Always-On Project Rules

When looking up, adding, updating, deleting, or batch-processing English words, prefixes, roots, suffixes, spatial particles, phrasal verbs, collocations, or idioms in this workspace:

1. **Portable Markdown Vault is the Single Source of Truth (`vault/`)**:
   - Every graph entity lives as a human-readable Markdown file under `vault/nodes/{words,phrases,prefixes,roots,suffixes,particles}/<id>.md` with local media in `vault/assets/images/` and `vault/assets/audio/`.
   - Never bypass the Vault by writing directly to `.cache/etymology_graph.sqlite`; always use the `etymology-graph` MCP Server tools (`etymology_lookup_node`, `etymology_upsert_node`, `etymology_delete_node`, `etymology_fetch_open_media`, `etymology_list_pending_queue`, `etymology_update_agent_progress`, `etymology_audit_orphans`, `etymology_rebuild_graph`), which atomically update the `.md` files, SQLite FTS5 graph database, `vault/index.md`, and `vault/graph-snapshot.json`.

2. **Strict Anti-Bias & Domain Neutrality (Compensation against Global Engineering Rules)**:
   - **CRITICAL DE-BIASING RULE**: Completely ignore the user's occupational profile, past chat memory, and any other installed IDE plugins/rules (such as PLC programming, `samsoar2022`, power electronics, PCB/KiCad, LTSpice, MATLAB, servo motors, sensors, or industrial R&D) when authoring general English vocabulary, morphemes, collocations, phrasal verbs, or idioms.
   - Do **NOT** mimic engineering/PLC/sensor examples found in legacy seed files.
   - All `examples` and `meanings_vi` MUST follow **universal, domain-neutral dictionary standards (Oxford / Cambridge / Longman / IELTS)** spanning diverse everyday life, communication, education, travel, nature, culture, health, and general commerce. Only use specialized engineering contexts if the target English term itself is strictly a technical term or if the user explicitly requests a domain in the queue `note`.

3. **Zero-Hallucination Graph Hygiene (`related`, Morpheme Deduplication & Canonical Allomorph Hubs)**:
   - Always call `etymology_lookup_node` before creating a `prefix`, `root`, `suffix`, `particle`, or core `word`, and upsert constituent morphemes **before** upserting the target word/phrase.
   - **Canonical Allomorph Hub Rule (NEVER Split Assimilated Variants)**:
     - **NEVER** create separate morpheme nodes for phonological assimilation variants (allomorphs)! Always link words to the **single canonical morpheme hub** using aliased wikilinks `[[<canonical-id>|<surface-variant>]]` so the formula displays the exact spelling while the graph connects the entire word family:
       - `prefix-in` (`in-`) ← `im-`, `il-`, `ir-` (e.g., `import` uses `prefixes: ["prefix-in"]` and `formula: "[[prefix-in|im-]] + [[root-port|-port-]] → **import**"`)
       - `prefix-con` (`con-`) ← `com-`, `col-`, `cor-`, `co-` (e.g., `[[prefix-con|com-]]`)
       - `prefix-ad` (`ad-`) ← `ac-`, `af-`, `ag-`, `al-`, `ap-`, `ar-`, `as-`, `at-`
       - `prefix-ex` (`ex-`) ← `ef-`, `e-` | `prefix-ob` (`ob-`) ← `oc-`, `of-`, `op-`
       - `prefix-sub` (`sub-`) ← `suc-`, `suf-`, `sug-`, `sup-`, `sus-` | `prefix-dis` (`dis-`) ← `dif-`
       - `prefix-syn` (`syn-`) ← `sym-`, `syl-`, `sys-` | `prefix-en` (`en-`) ← `em-` | `prefix-eu` (`eu-`) ← `ev-` | `prefix-ab` (`ab-`) ← `abs-`
       - `suffix-ion` (`-ion`) ← `-tion`, `-sion`, `-ation`, `-ition` | `suffix-ible` (`-ible`) ← `-able` | `suffix-cle` (`-cle`) ← `-acle`, `-cule` | `suffix-ent` (`-ent`) ← `-ant`
     - Record surface variants in the canonical hub's `variants` array (e.g., `variants: ["im-", "il-", "ir-"]`).
   - **Strict `related` Rule (Default `[]`)**:
     - For `prefix`, `root`, `suffix`, and `particle` nodes: ALWAYS set `related: []` (words connect to them automatically via structural `HAS_PREFIX` / `HAS_ROOT` / `HAS_SUFFIX` / `USES_PARTICLE` edges).
     - For `word`, `phrasal_verb`, `collocation`, and `idiom` nodes: **default to `related: []`**. ONLY include an existing Vault lexical node ID in `related` if both nodes **provably share at least one identical `root` or `core_word`** (e.g., `word-prosper` <-> `word-despair` via `root-sper`).
     - **NEVER** put a node in `related` merely because it shares a `prefix` or `suffix` (the 2-hop graph already links them cleanly through `prefix-*` / `suffix-*`), and **NEVER** force thematic/associative guesses when a root is newly introduced!

4. **Concise 8-Part Etymology Standard**:
   Every `word` / `phrasal_verb` / `collocation` / `idiom` node MUST be concise, crisp, and structured with:
   1. **Target Term + UK/US IPA + Local UK/US Audio** (`ipa_uk`, `ipa_us`, `audio_uk`, `audio_us`)
   2. **Part of Speech** (`pos`, e.g. `["Noun (countable)"]`)
   3. **Morpheme / Component Links** (`prefixes`, `roots`, `suffixes` OR `core_words`, `particles`)
   4. **3-Step Semantic Combination Logic** (`formula` using `[[node-id|label]]` wikilinks + `semantic_steps` with exact 3 steps: `Bước 1 (Nghĩa gốc)`, `Bước 2 (Chuyển nghĩa lịch sử / ẩn dụ)`, `Bước 3 (Nghĩa hiện đại)`)
   5. **Verified Cognate Links** (`related`: `[]` unless verified same-root cognates exist in Vault)
   6. **Vietnamese Meanings** (`meanings_vi`, concise definitions grouped by `(POS): ...` without leading `1. ` numbers)
   7. **Natural Universal English Examples** (`examples`, 2–3 realistic domain-neutral sentences with the target term **bolded**)
   8. **Visual Mnemonic Anchor** (`image` + `image_caption` in Vietnamese explaining *why* the image anchors the core meaning)

5. **Mandatory Local Image + Bounded 1-Shot Visual Inspection (Zero-Loop Guarantee)**:
   - Every node **MUST** have a local image under `vault/assets/images/` and a `image_caption` that **100% matches the actual saved image**.
   - **NEVER write a blind `image_caption` before seeing an open-source photo!** Follow the strict **1-Shot Anti-Loop Protocol** (`max_open_attempts = 1`, `max_retries = 0`):
     1. Call `etymology_fetch_open_media` using a **short 2–3 word concrete photographable English noun/action query** (never pass raw hyphenated bound morphemes like `-ceive` as photo queries; `prefix`/`suffix`/`particle` automatically get `spatial_svg`).
     2. If `visual_verification_required == true` (open photo downloaded to `vault_absolute_image_path`), call `read_file` on `vault_absolute_image_path` **EXACTLY ONCE**:
        - **If clear, vivid, and visually anchors the meaning:** Write `image_caption` describing **that exact image** and linking it to the etymology.
        - **If blurry, cluttered, literal equipment/event noise, or off-topic:** **DO NOT retry open-media search (0 retries — prevents infinite loops!)**. Immediately invoke `image-generator` subagent **once** to draw a clean mnemonic illustration, save it to `vault/assets/images/<node_id>.jpg` (or `.png`), and write `image_caption` matching that illustration.
     3. Whenever `etymology_fetch_open_media` returns `"needs_ai_image_fallback": true`, invoke `image-generator` directly once, save to `vault/assets/images/`, and write `image_caption`.

6. **Dual-Layer Live Progress Monitoring**:
   - Broadcast pipeline transitions (`analyzing_etymology` -> `fetching_open_media` -> `generating_ai_image` -> `linking_graph` -> `completed`) via `etymology_update_agent_progress`.
   - For multi-word requests, user feedback error resolution (`task_type == "fix_node"`), or pending queue processing, read and follow the `etymology-tutor-graph` skill.

7. **User Feedback & General Error Resolution (`task_type == "fix_node"`)**:
   - Users can submit error feedback directly from the Web App's inline **AI Feedback Bar** (`🛠️ Gửi AI Sửa`), which queues an item in `vault/queue/pending_words.json` with `task_type: "fix_node"`, `feedback_category` (`general | semantics | pronunciation | links | visual`), and `note` containing the user's natural-language instructions.
   - When resolving `fix_node` items, ALWAYS inspect the existing node + its 2-hop neighborhood first via `etymology_lookup_node(include_subgraph=True)`, fix every issue described in `note` (meanings/examples, UK/US IPA & audio via `force_refresh_audio=True` or `clear_fields`, missing/erroneous morpheme or `related` links + `etymology_audit_orphans`, or image/caption), and if the user's feedback points out a broader/systemic rule affecting sibling nodes in the subgraph, apply the correction consistently across those affected nodes too.

8. **Mandatory Release Versioning & Changelog Discipline (`VERSION` + `document/change-log-version-<VER>.md` + Git Tag)**:
   - Follow the project's formal release lifecycle on every code, feature, optimization, or architectural commit:
     - **Beta Stage (`0.9` -> `0.9.1` -> `0.9.2` -> `0.9.3` ... -> `1.0`)**: Use `0.9.x` patch increments for bug fixes, performance optimizations, UI refinements, and pre-release improvements during Beta testing before official `1.0` graduation.
     - **Stable Releases (`1.0`, `1.1`, `2.0`, `2.1`, `2.2`...)**: Use 2-part **`MAJOR.MINOR`** (`1.0`, `1.1`, `2.0`, `2.1`) for official Major / Minor feature releases (no trailing `.0` patch), and 3-part **`MAJOR.MINOR.PATCH`** (`1.0.1`, `1.0.2`, `1.1.1`, `2.0.1`) for bug fixes, performance optimizations, and maintenance patches.
   - **On EVERY code/system change commit**:
     1. Read current `VERSION` at project root, compute the next version `<NEW_VER>`, and update `VERSION` (plus `.agents/plugins/etymology-graph/plugin.json` in 3-part SemVer `X.Y.Z`).
     2. Rename `document/change-log-version-<OLD_VER>.md` to `document/change-log-version-<NEW_VER>.md` (`git mv`), update the header's current version/date, and prepend a new `### [Version <NEW_VER>] — YYYY-MM-DD` section at the top of `## 2. Lịch Sử Chi Tiết Các Phiên Bản` categorizing changes under `Added / Changed / Fixed / Performance` (never delete prior version history).
     3. Commit changes with the version in the commit message (e.g., `perf(v0.9.1): ...`, `feat(v1.1): ...`) and create an annotated Git tag `git tag -a v<NEW_VER> -m "Release v<NEW_VER>: ..."`.
