# Project Constitution — Etymology Knowledge Graph

## Core Architectural Principles

1. **Markdown Vault as Single Source of Truth (Google Drive & Multi-Device Safe)**
   - Every knowledge node (`prefix`, `root`, `suffix`, `particle`, `word`, `phrasal_verb`, `collocation`, `idiom`) lives as an atomic Markdown file (`vault/nodes/<category>/<id>.md`) with YAML Frontmatter and `[[wikilinks]]`, cataloged in `vault/index.md` (Karpathy LLM Wiki standard, compatible with `understand-anything`).
   - Binary SQLite index files live in local `.cache/` and are 100% rebuildable from `vault/`; a lightweight `vault/graph-snapshot.json` is exported for instant offline loading by future Android APK / Desktop clients.

2. **Decoupled Backend & Multi-Frontend Readiness**
   - The Graph Engine exposes a clean REST + SSE API completely decoupled from the Reference Web App so Android APK, Desktop App, and MCP AI Agents share one canonical data contract.

3. **Mandatory Visual Memory Anchor per Node (Open Media First, AI Image Fallback)**
   - Every node MUST include one local image (`assets/images/...`) and one `image_caption` explaining the visual mnemonic connection to the node's core meaning.
   - Media acquisition prioritizes fast, free open-source repositories (Wikimedia Commons / Openverse / Unsplash / spatial SVG metaphors for prefixes & suffixes) and falls back to AI image generation only when open media lacks an accurate match.

4. **Concise 3-Step Semantic Logic & Zero Prose Duplication**
   - Entries contain full linguistic rigor (IPA UK/US, Audio UK/US, Part of Speech, Morpheme/Particle Breakdown, 3-Step Semantic Combination Logic, Vietnamese Meanings, Bolded English Examples) while eliminating repetitive "related words" prose paragraphs in favor of live Interactive Graph traversal.

5. **Two-Way Sync & Graph-Safe Smart Deletion**
   - Edits made either in the Web UI or directly inside `.md` files automatically synchronize with the SQLite Graph DB via a File Watcher.
   - Deleting a node removes its incident edges and cleans inbound `[[wikilinks]]` while preserving shared `prefix`/`root`/`suffix`/`particle`/`word` nodes (`degree > 0`) and auditing orphan morphemes (`degree == 0`).

6. **Multi-Agent Pipeline & Dual-Layer Real-Time Observability**
   - Batch vocabulary creation decomposes across specialized Subagents (Linguist, Media Curator, Graph Linker) whose live progress is observable both in Antigravity IDE Subagent cards and in the Web App's SSE-powered Queue & Agent Monitor.
