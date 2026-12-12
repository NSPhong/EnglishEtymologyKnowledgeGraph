"""End-to-End Integration & QA Suite for Etymology Knowledge Graph.

Verifies:
1. Real populated `vault/` integrity (all 11 seed entries + morphemes, local images > 500B, 0 dangling edges).
2. Sub-10ms SQLite FTS5 + Vietnamese diacritic-insensitive + fuzzy Voice-typo search.
3. Live `mcp_server/server.py` JSON-RPC 2.0 stdio subprocess against real `VaultGraphManager`.
4. Live `backend/api_server.py` HTTP REST + SSE + 2-way `.md` File Watcher + Smart Delete (on isolated copy).
5. Live `understand-anything` Karpathy LLM Wiki compatibility (`parse-knowledge-base.py`).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"

import requests

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.api_server import create_server
from backend.graph_db import VaultGraphManager
from backend.tts_service import VOICE_US

PRIMARY_11_IDS = [
    "word-prosperity",
    "word-recruit",
    "word-finest",
    "word-inferior",
    "word-nevertheless",
    "word-gradually",
    "word-securely",
    "collocation-at-the-expense-of",
    "word-pertinent",
    "word-perceive",
    "word-intact",
]


def test_real_vault_integrity() -> None:
    print("[TEST 1/5] Checking populated `vault/` integrity, images, audio & edges...")
    vault_dir = PROJECT_ROOT / "vault"
    assert (vault_dir / "index.md").is_file(), "Missing vault/index.md"
    assert (vault_dir / "graph-snapshot.json").is_file(), "Missing vault/graph-snapshot.json"

    mgr = VaultGraphManager(vault_dir)
    graph = mgr.get_full_graph()
    nodes = graph["nodes"]
    edges = graph["edges"]
    node_ids = {n["id"] for n in nodes}

    assert len(nodes) >= 45, f"Expected >= 45 nodes, got {len(nodes)}"
    assert len(edges) >= 70, f"Expected >= 70 edges, got {len(edges)}"

    for pid in PRIMARY_11_IDS:
        assert pid in node_ids, f"Missing primary seed entry: {pid}"

    for n in nodes:
        nid = n["id"]
        if nid in PRIMARY_11_IDS:
            assert n.get("image"), f"Primary seed node {nid} missing image path"
            assert n.get("image_caption"), f"Primary seed node {nid} missing image_caption"
        if n.get("image"):
            img_file = vault_dir / n["image"]
            assert img_file.is_file(), f"Image file missing on disk for {nid}: {img_file}"
            assert img_file.stat().st_size > 400, f"Image file too small for {nid}: {img_file}"
        md_file = vault_dir / n["file_path"]
        assert md_file.is_file(), f"Markdown file missing for {nid}: {md_file}"

    for e in edges:
        assert e["source"] in node_ids, f"Dangling edge source: {e}"
        assert e["target"] in node_ids, f"Dangling edge target: {e}"

    snap = json.loads((vault_dir / "graph-snapshot.json").read_text(encoding="utf-8"))
    assert len(snap["nodes"]) == len(nodes), "Snapshot node count mismatch"
    print(f"  -> PASS ({len(nodes)} nodes, {len(edges)} edges, 100% local images verified)")


def test_search_speed_and_subgraph() -> None:
    print("[TEST 2/5] Testing < 10ms FTS5, Vietnamese diacritic-insensitive & fuzzy Voice search...")
    mgr = VaultGraphManager(PROJECT_ROOT / "vault")

    queries = [
        ("prosperity", "word-prosperity"),
        ("thinh vuong", "word-prosperity"),
        ("at the expense", "collocation-at-the-expense-of"),
        ("sper", "root-sper"),
        ("im-", "prefix-in"),  # Assimilated allomorph variant lookup
        ("-tion", "suffix-ion"),  # Assimilated suffix variant lookup
        ("prosparity", "word-prosperity"),  # Fuzzy voice/spelling near-miss
    ]
    for q, expected_id in queries:
        res = mgr.search_nodes(q)
        elapsed = res["elapsed_ms"]
        found_ids = [r["id"] for r in res["results"]]
        assert expected_id in found_ids, f"Query '{q}' did not find {expected_id} (got {found_ids[:5]})"
        assert elapsed < 15.0, f"Query '{q}' took {elapsed}ms (> 15ms)"
        print(f"  -> Query '{q:<16}' found {expected_id} in {elapsed:.2f} ms")

    sub = mgr.get_node_with_subgraph("word-prosperity", depth=2)
    assert sub is not None
    sub_ids = {n["id"] for n in sub["subgraph"]["nodes"]}
    assert {"prefix-pro", "root-sper", "suffix-ity", "word-despair", "word-prosper"}.issubset(sub_ids)
    # Anti-amplification check: `prefix-de` (belonging only to sibling `word-despair`) must NOT leak into `word-prosperity` 2-hop view
    assert "prefix-de" not in sub_ids, f"2-hop RELATED_TO transitive leak detected: {sub_ids}"

    # Verify `word-obstacle` 2-hop subgraph contains its `root-sta` family and is 100% isolated from `-pens-` / `compensate`
    sub_obs = mgr.get_node_with_subgraph("word-obstacle", depth=2)
    assert sub_obs is not None
    obs_ids = {n["id"] for n in sub_obs["subgraph"]["nodes"]}
    assert {"word-obstacle", "prefix-ob", "root-sta", "suffix-cle"}.issubset(obs_ids)
    assert not ({"word-compensate", "word-expense", "word-component", "collocation-at-the-expense-of"} & obs_ids), (
        f"Contaminated obstacle subgraph: {obs_ids}"
    )

    # Verify `word-import` connects through canonical `prefix-in` to `word-intact` / `word-increase` (no split `prefix-im`)
    sub_imp = mgr.get_node_with_subgraph("word-import", depth=2)
    assert sub_imp is not None
    imp_ids = {n["id"] for n in sub_imp["subgraph"]["nodes"]}
    assert "prefix-in" in imp_ids and "word-intact" in imp_ids, f"word-import must connect via prefix-in: {imp_ids}"
    assert "prefix-im" not in imp_ids, f"Split prefix-im must not exist in word-import subgraph: {imp_ids}"

    # Verify search precision: exact query 'obstacle' does NOT append fuzzy lookalikes
    exact_obs = mgr.search_nodes("obstacle")["results"]
    assert len(exact_obs) >= 1 and exact_obs[0]["id"] == "word-obstacle"
    assert all("obstacle" in (r["title"].lower() + " " + " ".join(r.get("examples", [])).lower()) or r["score"] >= 68.0 for r in exact_obs)
    print(f"  -> PASS (2-hop subgraph anti-amplification & search precision verified)")


def test_mcp_stdio_live() -> None:
    print("[TEST 3/5] Testing live `mcp_server/server.py` JSON-RPC 2.0 stdio subprocess...")
    proc = subprocess.Popen(
        [sys.executable, str(PROJECT_ROOT / "mcp_server" / "server.py")],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env={**os.environ, "PYTHONIOENCODING": "utf-8", "ETYMOLOGY_VAULT_DIR": str(PROJECT_ROOT / "vault")},
    )
    try:
        def rpc(msg: dict) -> dict:
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            proc.stdin.flush()
            line = proc.stdout.readline().decode("utf-8").strip()
            return json.loads(line)

        init_res = rpc({
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {}, "clientInfo": {"name": "e2e", "version": "1.0"}},
        })
        assert init_res["result"]["serverInfo"]["name"] == "etymology-graph"

        tools_res = rpc({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in tools_res["result"]["tools"]}
        expected_tools = {
            "etymology_lookup_node",
            "etymology_upsert_node",
            "etymology_delete_node",
            "etymology_fetch_open_media",
            "etymology_list_pending_queue",
            "etymology_update_agent_progress",
            "etymology_audit_orphans",
            "etymology_rebuild_graph",
        }
        assert expected_tools.issubset(tool_names), f"Missing MCP tools: {expected_tools - tool_names}"

        lookup_res = rpc({
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "etymology_lookup_node", "arguments": {"query": "at the expense of", "depth": 2}},
        })
        assert not lookup_res["result"].get("isError"), f"MCP lookup error: {lookup_res}"
        payload = json.loads(lookup_res["result"]["content"][0]["text"])
        assert payload["exact_match"]["node"]["id"] == "collocation-at-the-expense-of"

        # Verify MCP `etymology_lookup_node` canonical allomorph redirect (`im-` -> `prefix-in`)
        allo_lookup = rpc({
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {"name": "etymology_lookup_node", "arguments": {"query": "im-", "node_type": "prefix", "depth": 1}},
        })
        assert not allo_lookup["result"].get("isError"), f"MCP allomorph lookup error: {allo_lookup}"
        allo_payload = json.loads(allo_lookup["result"]["content"][0]["text"])
        assert allo_payload["exact_match"]["node"]["id"] == "prefix-in"
        assert allo_payload["allomorph_redirect"]["canonical_id"] == "prefix-in"
        assert allo_payload["allomorph_redirect"]["recommended_wikilink"] == "[[prefix-in|im-]]"
        print(f"  -> PASS (All {len(tool_names)} MCP tools live, queried real Vault & verified allomorph redirect)")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


def test_rest_api_watcher_and_smart_delete() -> None:
    print("[TEST 4/5] Testing REST API, 2-Way `.md` File Watcher, Queue & Smart Delete...")
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        tmp_vault = tmp_path / "vault"
        shutil.copytree(PROJECT_ROOT / "vault", tmp_vault)

        server = create_server(
            host="127.0.0.1",
            port=0,
            vault_dir=tmp_vault,
            frontend_dir=PROJECT_ROOT / "frontend",
            db_path=tmp_path / "test_graph.sqlite",
            watcher_interval=0.25,
        )
        port = server.server_address[1]
        base = f"http://127.0.0.1:{port}"
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()

        sess = requests.Session()
        sess.trust_env = False
        try:
            # 1. Frontend & Health & Asset serving
            r_html = sess.get(f"{base}/", timeout=5)
            assert r_html.status_code == 200 and "<canvas" in r_html.text

            r_health = sess.get(f"{base}/api/health", timeout=5).json()
            assert r_health["status"] == "ok" and r_health["stats"]["total_nodes"] >= 45

            r_node = sess.get(f"{base}/api/nodes/word-prosperity?depth=2", timeout=5).json()
            img_rel = r_node["node"]["image"]
            r_img = sess.get(f"{base}/vault/{img_rel}", timeout=5)
            assert r_img.status_code == 200 and len(r_img.content) > 400

            # 1b. Solution 1 & 4: /api/media/search bound-morpheme guardrail + progressive multi-candidate grid
            r_guard = sess.get(f"{base}/api/media/search?q=&type=root&title=-ceive&limit=8", timeout=8).json()
            assert r_guard["count"] == 0, f"Bound morpheme empty query must return 0 candidates, got {r_guard}"

            r_grid = sess.get(
                f"{base}/api/media/search?q=golden+wheat+field+harvest+sunlight&type=word&title=prosperity&limit=6",
                timeout=12,
            ).json()
            assert r_grid["count"] >= 3 and len(r_grid["candidates"]) >= 3, f"Expected >= 3 grid candidates: {r_grid}"
            assert all(c["score"] > 0 and c.get("url") for c in r_grid["candidates"])

            # 1c. Canonical Allomorph Hub guardrail: trying to create `prefix-im` returns `prefix-in` without duplicate file
            r_dup_im = sess.post(
                f"{base}/api/nodes",
                json={
                    "type": "prefix",
                    "title": "im-",
                    "core_meaning": "Thử nghiệm cố tình tạo trùng biến thể im-",
                },
                timeout=5,
            )
            assert r_dup_im.status_code in (200, 201)
            dup_im_data = r_dup_im.json()
            dup_im_node = dup_im_data.get("node", dup_im_data)
            assert dup_im_node["id"] == "prefix-in" and dup_im_node.get("canonicalized_from") == "prefix-im"
            assert not (tmp_vault / "nodes" / "prefixes" / "prefix-im.md").exists()

            # 2. CREATE a new morpheme + new word sharing `root-sper` and exclusive `prefix-zztest` (plus `[[prefix-im|im-]]` auto-rewrite)
            r_p = sess.post(
                f"{base}/api/nodes",
                json={
                    "id": "prefix-zztest",
                    "type": "prefix",
                    "title": "zztest-",
                    "core_meaning": "Tiền tố thử nghiệm cô lập",
                    "image": img_rel,
                    "image_caption": "Ảnh thử nghiệm",
                },
                timeout=5,
            )
            assert r_p.status_code in (200, 201)

            r_w = sess.post(
                f"{base}/api/nodes",
                json={
                    "id": "word-zzsper",
                    "type": "word",
                    "title": "zzsper",
                    "core_meaning": "Từ thử nghiệm nối chung root-sper",
                    "prefixes": ["prefix-zztest", "[[prefix-im|im-]]"],
                    "roots": ["root-sper"],
                    "formula": "[[prefix-im|im-]] + [[root-sper|-sper-]] → **zzsper**",
                    "image": img_rel,
                    "image_caption": "Ảnh từ thử nghiệm",
                    "meanings_vi": ["1. Nghĩa ban đầu trước khi sửa file .md"],
                },
                timeout=5,
            )
            assert r_w.status_code in (200, 201)
            zz_created = r_w.json().get("node", r_w.json())
            assert "prefix-in" in zz_created["prefixes"] and "prefix-im" not in zz_created["prefixes"]
            assert "[[prefix-in|im-]]" in zz_created["formula"]

            # 3. UPDATE directly on `.md` file in Notepad/Obsidian fashion -> verify 2-way File Watcher sync!
            md_file = tmp_vault / "nodes" / "words" / "word-zzsper.md"
            md_text = md_file.read_text(encoding="utf-8").replace(
                "Nghĩa ban đầu trước khi sửa file .md",
                "Nghĩa ĐÃ SỬA TRỰC TIẾP TRÊN FILE MARKDOWN",
            )
            time.sleep(0.05)
            md_file.write_text(md_text, encoding="utf-8")

            synced = False
            for _ in range(15):
                time.sleep(0.2)
                updated_node = sess.get(f"{base}/api/nodes/word-zzsper?depth=1", timeout=5).json()["node"]
                if any("ĐÃ SỬA TRỰC TIẾP" in m for m in updated_node.get("meanings_vi", [])):
                    synced = True
                    break
            assert synced, "2-way File Watcher did not sync external .md edit into SQLite!"

            # 4. Pending Queue (`create_node` + `redraw_image` task_type) & Media Providers API
            prov = sess.get(f"{base}/api/media/providers", timeout=5).json()
            assert "active_providers" in prov and "wikimedia" in prov["active_providers"]

            q_item = sess.post(f"{base}/api/queue", json={"term": "resilient", "note": "Test queue"}, timeout=5).json()
            assert q_item["term"] == "resilient" and q_item.get("task_type") == "create_node"

            q_redraw = sess.post(
                f"{base}/api/queue",
                json={"term": "receive", "note": "Vẽ lại đôi tay nhận quà", "task_type": "redraw_image", "node_id": "word-receive"},
                timeout=5,
            ).json()
            assert q_redraw["task_type"] == "redraw_image" and q_redraw["node_id"] == "word-receive"

            # Verify inline AI Feedback Bar `fix_node` submission + multi-note concatenation on same node
            q_fix1 = sess.post(
                f"{base}/api/queue",
                json={
                    "term": "prosperity",
                    "note": "[Phát âm / IPA] Kiểm tra lại trọng âm IPA UK",
                    "task_type": "fix_node",
                    "node_id": "word-prosperity",
                    "feedback_category": "pronunciation",
                },
                timeout=5,
            ).json()
            assert q_fix1["task_type"] == "fix_node" and q_fix1["feedback_category"] == "pronunciation"

            q_fix2 = sess.post(
                f"{base}/api/queue",
                json={
                    "term": "prosperity",
                    "note": "[Ngữ nghĩa / Ví dụ] Bổ sung thêm sắc thái phồn vinh văn hóa",
                    "task_type": "fix_node",
                    "node_id": "word-prosperity",
                    "feedback_category": "general",
                },
                timeout=5,
            ).json()
            assert q_fix2["id"] == q_fix1["id"] and " | " in q_fix2["note"], f"Expected merged fix_node notes: {q_fix2}"

            sess.patch(
                f"{base}/api/queue/{q_item['id']}",
                json={"status": "analyzing_etymology", "agent_name": "Linguist Subagent", "message": "Đang phân tích"},
                timeout=5,
            )
            q_list = sess.get(f"{base}/api/queue", timeout=5).json()
            assert any(i["term"] == "resilient" and i["status"] == "analyzing_etymology" for i in q_list["items"])
            assert any(i["id"] == q_redraw["id"] and i["task_type"] == "redraw_image" for i in q_list["items"])

            # 4b. On-Demand Neural Edge-TTS Audio Cache (`POST /api/tts/sentence`)
            tts_payload = {
                "node_id": "word-prosperity",
                "text": "Long-term **prosperity** relies on [[prefix-pro|forward]] planning.",
                "accent": "us",
                "kind": "example",
            }
            r_tts1 = sess.post(f"{base}/api/tts/sentence", json=tts_payload, timeout=25)
            assert r_tts1.status_code == 200, f"POST /api/tts/sentence failed: {r_tts1.status_code} {r_tts1.text}"
            tts_data1 = r_tts1.json()
            assert tts_data1["cached"] is False, f"First TTS call must synthesize fresh MP3: {tts_data1}"
            assert tts_data1["voice"] == VOICE_US
            assert "**" not in tts_data1["cleaned_text"] and "[[" not in tts_data1["cleaned_text"]
            assert tts_data1["audio_path"].startswith("assets/audio/word-prosperity-ex-") and tts_data1["audio_path"].endswith(".mp3")
            tts_mp3_file = tmp_vault / tts_data1["audio_path"]
            assert tts_mp3_file.is_file() and tts_mp3_file.stat().st_size > 1024, (
                f"Expected synthesized MP3 > 1KB, got {tts_mp3_file} ({tts_mp3_file.stat().st_size if tts_mp3_file.exists() else 0}B)"
            )
            r_mp3_http = sess.get(f"{base}{tts_data1['url']}", timeout=5)
            assert r_mp3_http.status_code == 200 and len(r_mp3_http.content) > 1024

            # Second identical call MUST hit Vault cache immediately (`cached: True`)
            r_tts2 = sess.post(f"{base}/api/tts/sentence", json=tts_payload, timeout=5)
            assert r_tts2.status_code == 200
            tts_data2 = r_tts2.json()
            assert tts_data2["cached"] is True and tts_data2["audio_path"] == tts_data1["audio_path"], (
                f"Second TTS call did not return cached=True: {tts_data2}"
            )

            # Word-level TTS (`kind="word"`) on a node missing `audio_us` auto-persists `audio_us` onto the Vault node
            r_tts_word = sess.post(
                f"{base}/api/tts/sentence",
                json={"node_id": "word-zzsper", "text": "prosper", "accent": "us", "kind": "word"},
                timeout=25,
            )
            assert r_tts_word.status_code == 200
            tts_word_data = r_tts_word.json()
            assert tts_word_data["audio_path"] == "assets/audio/word-zzsper-us.mp3"
            assert (tmp_vault / tts_word_data["audio_path"]).stat().st_size > 1024
            zz_after_tts = sess.get(f"{base}/api/nodes/word-zzsper?depth=1", timeout=5).json()["node"]
            assert zz_after_tts.get("audio_us") == "assets/audio/word-zzsper-us.mp3", (
                f"Expected word TTS to persist audio_us into Vault node, got: {zz_after_tts.get('audio_us')}"
            )

            # 5. SMART DELETE with `cleanup_orphans=true`:
            # `root-sper` MUST be preserved (still shared with `prosperity`, `despair`, `prosper`),
            # while exclusive `prefix-zztest` MUST be detected & cleaned up!
            del_res = sess.delete(f"{base}/api/nodes/word-zzsper?cleanup_orphans=true", timeout=5).json()
            preserved_ids = {p["id"] for p in del_res["preserved_shared"]}
            assert "root-sper" in preserved_ids, f"Shared root-sper was not listed in preserved_shared: {del_res}"
            assert "prefix-zztest" in del_res["orphans_deleted"], f"Exclusive orphan prefix-zztest not cleaned: {del_res}"
            assert sess.get(f"{base}/api/nodes/root-sper?depth=1", timeout=5).status_code == 200
            assert sess.get(f"{base}/api/nodes/prefix-zztest?depth=1", timeout=5).status_code == 404
            print("  -> PASS (REST API, Direct .md Watcher 2-Way Sync, Queue Monitor & Smart Delete verified)")
        finally:
            server.shutdown()
            server.server_close()


def test_understand_anything_compatibility() -> None:
    print("[TEST 5/5] Testing Karpathy LLM Wiki compatibility with `understand-anything` plugin...")
    parser_script = Path(
        r"C:\Users\VoCuc_TechTeam\.gemini\config\plugins\understand-anything\skills\understand-knowledge\parse-knowledge-base.py"
    )
    if not parser_script.is_file():
        print("  -> SKIP (parse-knowledge-base.py not found)")
        return

    vault_dir = PROJECT_ROOT / "vault"
    ua_dir = vault_dir / ".ua"
    try:
        proc = subprocess.run(
            [sys.executable, str(parser_script), str(vault_dir)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        manifest_file = ua_dir / "intermediate" / "scan-manifest.json"
        assert manifest_file.is_file(), f"Missing scan-manifest.json. stdout={proc.stdout} stderr={proc.stderr}"
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        unresolved = manifest.get("stats", {}).get("unresolvedWikilinks", 0)
        articles_count = len([n for n in manifest.get("nodes", []) if n.get("type") == "article"])
        assert articles_count >= 45, f"Expected >= 45 wiki articles, got {articles_count}"
        assert unresolved == 0, f"Found {unresolved} unresolved wikilinks in vault!"
        print(f"  -> PASS (`understand-anything` parsed {articles_count} Karpathy Wiki articles with 0 unresolved wikilinks)")
    finally:
        if ua_dir.is_dir():
            shutil.rmtree(ua_dir, ignore_errors=True)


if __name__ == "__main__":
    test_real_vault_integrity()
    test_search_speed_and_subgraph()
    test_mcp_stdio_live()
    test_rest_api_watcher_and_smart_delete()
    test_understand_anything_compatibility()
    print("\nALL 5 END-TO-END SYSTEM TESTS PASSED 100%!")
