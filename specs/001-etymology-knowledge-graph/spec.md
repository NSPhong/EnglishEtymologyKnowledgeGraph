# Feature Specification: Etymology Knowledge Graph Ecosystem

- **Feature ID:** `001-etymology-knowledge-graph`
- **Status:** Approved (Master Prompt v1.2)
- **Created:** 2026-12-09

## 1. Overview & Goals
Build a Graph-Database-backed English Etymology & Vocabulary Knowledge Base upgraded from `Thiết Lập Gia Sư Etymology.md`. Words, prefixes, roots, suffixes, spatial particles, phrasal verbs, collocations, and idioms are modeled as interconnected graph nodes—each paired with a local mnemonic image and visual description—connected to an AI Agent via an Antigravity Plugin (`MCP Server + Multi-Agent Skill`) and served to a fast Reference Web App (with portable Google Drive Vault support for future Android APK and Desktop clients).

## 2. Functional Requirements (CRUD & Multi-Agent)

### FR-1: CREATE (AI Agent via MCP + Skill & Web Pending Queue)
- Reuse existing `prefix`, `root`, `suffix`, `particle`, and `word` nodes in the Vault rather than duplicating shared morphemes.
- Generate standardized 8-part etymology breakdowns:
  1. Target term + UK/US IPA + UK/US pronunciation audio
  2. Part of Speech
  3. Morpheme / Phrase Component cards (`Prefix`, `Root`, `Suffix` or `Core Words + Particle`), each linked to its own image-equipped Node
  4. 3-Step Semantic Combination Logic (Formula + Literal Origin -> Historical/Metaphorical Shift -> Modern Meaning)
  5. Interactive Graph links (`[[wikilinks]]`) to words/phrases sharing the same morphemes
  6. Numbered Vietnamese Meanings by part of speech/nuance
  7. Natural English Example Sentences with target term **bolded**
  8. Node Visual Anchor (`image` + `image_caption`)
- **Media Strategy:** Prioritize free open-source image lookup (Wikimedia Commons / Openverse + clean spatial metaphor SVGs for abstract prefixes/suffixes/particles), downloading files locally to `vault/assets/images/`, with fallback to AI image generation (`image-generator` subagent) when open sources lack a match. Download UK/US pronunciation `.mp3`/`.ogg` from Free Dictionary / Wikimedia into `vault/assets/audio/`.
- **Web Pending Queue:** Searching a missing word in the Web App offers a one-click *"Add to AI Pending Queue"* writing to `vault/queue/pending_words.json` for batch Multi-Agent processing.

### FR-2: READ (Sub-10ms Search, 2-Way Voice/Audio, Interactive Subgraph)
- SQLite FTS5 + fuzzy/phonetic lookup returning results in `< 10ms` across English terms, prefixes, roots, suffixes, and Vietnamese meanings.
- **2-Way Audio:** Microphone Speech-to-Text (Voice Search) input + UK/US audio playback (local Vault audio with Web Speech TTS fallback for words and example sentences).
- **Interactive Force-Directed Subgraph:** Displays 1–2 hop neighborhood around the active node with node thumbnail images, typed edges, filtering, zoom/pan, and single-click navigation between nodes.

### FR-3: UPDATE (UI Editor & Automatic 2-Way `.md` File Watcher Sync)
- Edit meanings, semantic steps, examples, image captions, raw Markdown, or replace/upload/re-fetch images directly from the Web App.
- Background File Watcher monitors `vault/nodes/**/*.md`, `vault/queue/pending_words.json`, and `vault/logs/agent_activity.json`, automatically syncing external `.md` edits (e.g., VS Code / Obsidian / Google Drive sync) into SQLite, `vault/index.md`, `vault/graph-snapshot.json`, and pushing live SSE updates to open Web clients.

### FR-4: DELETE (Smart Graph-Safe Deletion & Orphan Morpheme Control)
- Deleting a node removes its `.md` file, deletes incident edges, strips dead `[[wikilinks]]` from remaining `.md` files, and **preserves** any shared `prefix`/`root`/`suffix`/`particle`/`word` nodes still referenced by at least one other entry.
- Detects newly orphaned morphemes (`degree == 0`) so the user can choose whether to keep them in the morpheme library or clean them up along with unreferenced media.

### FR-5: Multi-Agent Pipeline & Dual-Layer Live Monitoring
- Decompose batch queue processing into Linguist, Media Curator, and Graph Linker subagents.
- Broadcast per-word stage transitions (`queued` -> `analyzing_etymology` -> `fetching_open_media` / `generating_ai_image` -> `linking_graph` -> `completed`) via `pending_words.json`, `agent_activity.json`, and Backend SSE to the Web App's **Queue & Live Agent Monitor**.

### FR-6: Seed Migration & Karpathy Wiki Compatibility
- Migrate all 11 entries from `Thiết Lập Gia Sư Etymology.md` (`prosperity`, `recruit`, `finest`, `inferior`, `nevertheless`, `gradually`, `securely`, `at the expense of`, `pertinent`, `perceive`, `intact`) plus their constituent prefixes, roots, suffixes, particles, and key related words with real local images and audio.
- Validate `vault/` compatibility with `understand-anything` (`/understand-knowledge` Karpathy Wiki parser).
