# Etymology Knowledge Graph — Kho Tri Thức Từ Vựng & Từ Nguyên Tiếng Anh Dạng Đồ Thị

Hệ thống tra cứu và quản trị từ vựng – từ nguyên tiếng Anh theo mô hình **Graph Database + Portable Markdown Vault**, tách rời hoàn toàn giữa **Backend API/SQLite FTS5**, **Antigravity Plugin (MCP Server + Multi-Agent Skill)** và **Reference Web App** (sẵn sàng đồng bộ qua **Google Drive** cho Android APK / Desktop App trong tương lai).

---

## 1. Cài đặt Môi trường & Khởi chạy Nhanh Web App (`Environment Setup & Edge-TTS Prerequisite`)

Trên máy mới (hoặc khi AI Agent khởi chạy lần đầu), kiểm tra và cài đặt thư viện Python (`requests` và **`edge-tts`** để đọc câu ví dụ bằng giọng Neural tự nhiên **`en-US-AriaNeural`** / **`en-GB-SoniaNeural`**):

```powershell
python -c "import requests, edge_tts" ; if ($LASTEXITCODE -ne 0) { pip install -r requirements.txt }
```

Sau đó khởi chạy trực tiếp file PowerShell ở thư mục gốc:

```powershell
.\start-app.ps1
```

Hoặc chạy bằng Python:

```powershell
python backend\api_server.py --port 8765 --open-browser
```

- **Địa chỉ Web App:** `http://127.0.0.1:8765`
- **Tính năng nổi bật trên Web App:**
  - **Tìm kiếm `< 2 ms`** (SQLite FTS5 + bỏ dấu tiếng Việt + khớp mờ/ngữ âm cho Voice Search).
  - **Tra cứu Giọng nói 2 chiều & On-Demand Neural Edge-TTS Cache (0 Token AI):** Bấm `🎤` để nói từ tiếng Anh cần tra; bấm `🔊 UK` / `🔊 US` để nghe phát âm từ vựng và bấm `🔊` cạnh từng câu ví dụ để Backend tự động tổng hợp giọng đọc Neural (`en-US-AriaNeural` / `en-GB-SoniaNeural`) qua `POST /api/tts/sentence`, lưu cache file `.mp3` trực tiếp vào `vault/assets/audio/` (`<node_id>-ex-<sha1_8>.mp3`). Từ lần nghe thứ 2 trở đi phát thẳng file `.mp3` local (sẵn sàng offline 100% cho Google Drive & Android APK; tự động fallback sang Web Speech ưu tiên giọng `Aria/Natural -> Google` nếu mất mạng).
  - **Thẻ Giải nghĩa 8 phần & Dải Thành tố Trực quan:** Mỗi `Prefix`, `Root`, `Suffix`, `Particle`, `Core Word` đều có thẻ hình ảnh & mô tả riêng — click để chuyển ngay tới Node đó.
  - **Đồ thị Tương tác 60 FPS (Canvas Force-Directed Graph):** Hiển thị ảnh thu nhỏ ngay bên trong từng Node với vòng sáng phân màu theo loại Node (`Word`, `Prefix`, `Root`, `Suffix`, `Particle`, `Collocation`, `Phrasal Verb`, `Idiom`), chế độ `1 Bậc` / `2 Bậc` / `Toàn bộ Kho`, click chuyển Node tức thì.
  - **Đồng bộ File `.md` 2 Chiều (`File Watcher`):** Sửa trực tiếp trên Web App (chế độ *Form Cấu Trúc* hoặc *Raw `.md`*) **hoặc** mở sửa file `.md` trong `vault/nodes/` bằng VS Code / Obsidian / Notepad — đồ thị tự động cập nhật theo thời gian thực qua SSE.
  - **Xóa Thông minh (`Smart Delete`):** Gỡ cạnh và dọn sạch `[[wikilinks]]`, bảo toàn các `Prefix / Root / Suffix` đang dùng chung với từ khác, đồng thời phát hiện/dọn các Node hình vị mồ côi (`degree = 0`).
  - **Hàng đợi Đa Tác Tử & Live Agent Monitor (`🤖 Hàng đợi AI`):** Đẩy từ chưa có vào `vault/queue/pending_words.json` và theo dõi tiến độ từng Subagent trực tiếp qua SSE.

---

## 2. Kết nối AI Agent (Antigravity Plugin: MCP + Multi-Agent Skill)

Dự án đi kèm sẵn gói Plugin chuẩn Antigravity tại `.agents/plugins/etymology-graph/`:
- **MCP Server (`etymology-graph`):** Cung cấp 8 công cụ (`etymology_lookup_node`, `etymology_upsert_node`, `etymology_delete_node`, `etymology_fetch_open_media`, `etymology_list_pending_queue`, `etymology_update_agent_progress`, `etymology_audit_orphans`, `etymology_rebuild_graph`).
- **Multi-Agent Skill (`etymology-tutor-graph`):** Điều phối 3 nhóm Subagent (**Linguist Subagents**, **Media Curator Subagent** ưu tiên Wikimedia/Openverse + fallback `image-generator`, và **Graph Linker Subagent**) để nạp từ mới hoặc xử lý hàng loạt từ trong `vault/queue/pending_words.json`.

**Câu lệnh mẫu nhắn cho AI Agent trong Antigravity:**
- *"Xử lý toàn bộ các từ đang chờ trong hàng đợi pending_words.json của Etymology Vault"*
- *"Thêm từ resilient và cụm phrasal verb bounce back vào kho tri thức Etymology"*

---

## 3. Đồng bộ Google Drive & Định hướng Android APK / Understand Anything

- **Đặt Vault trên Google Drive:** Thư mục `vault/` là **Single Source of Truth** chỉ gồm file văn bản `.md`, `index.md`, `graph-snapshot.json` và `assets/{images,audio}` (file nhị phân SQLite nằm riêng ở `.cache/etymology_graph.sqlite` cục bộ và tự tái tạo 100% từ `.md`, nên không bao giờ bị lỗi xung đột khóa file trên Google Drive). Bạn có thể trỏ tới thư mục Google Drive bất kỳ qua biến môi trường `ETYMOLOGY_VAULT_DIR` hoặc tham số `--vault-dir "G:\My Drive\EtymologyVault"`.
- **Dành cho App Android APK tương lai:** APK chỉ cần đọc file `vault/graph-snapshot.json` cùng thư mục `vault/assets/` đồng bộ từ Google Drive là có ngay toàn bộ đồ thị, giải nghĩa, ảnh và âm thanh offline.
- **Tương thích `understand-anything`:** Thư mục `vault/` tuân thủ 100% chuẩn **Karpathy LLM Wiki** (`index.md` + `[[wikilinks]]`), có thể chạy trực tiếp với `/understand-knowledge vault`.

---

## 4. Chạy Kiểm thử Tự động

```powershell
python tests\test_system_e2e.py
```
