# Etymology Knowledge Graph (`v0.9` Beta) — Kho Tri Thức Từ Vựng & Từ Nguyên Tiếng Anh Dạng Đồ Thị

Hệ thống tra cứu và quản trị từ vựng – từ nguyên tiếng Anh theo mô hình **Graph Database + Portable Markdown Vault**, tách rời hoàn toàn giữa **Backend API/SQLite FTS5**, **Antigravity Plugin (MCP Server + Multi-Agent Skill)** và **Reference Web App** (sẵn sàng đồng bộ qua **Google Drive** cho Android APK / Desktop App / Docker).

- **Phiên bản hiện tại:** `v0.9` *(Beta Baseline — xem file [`VERSION`](VERSION) và lịch sử thay đổi tại [`document/change-log-version-0.9.md`](document/change-log-version-0.9.md))*
- **Quy mô kho hiện tại:** `455` Nodes, `662` Edges, `0` lỗi wikilink đứt gãy.

![EtymoGraph Knowledge Studio Preview](document/etymograph-studio-preview.jpg)

---

## 1. Cài đặt Môi trường & Khởi chạy Nhanh Web App (`Environment Setup & Edge-TTS Prerequisite`)

Trên máy mới (hoặc khi AI Agent khởi chạy lần đầu), kiểm tra và cài đặt thư viện Python (`requests` và **`edge-tts`** để đọc câu ví dụ bằng giọng Neural tự nhiên **`en-US-AndrewNeural`** / **`en-GB-SoniaNeural`**):

```powershell
python -c "import requests, edge_tts" ; if ($LASTEXITCODE -ne 0) { pip install -r requirements.txt }
```

Khởi chạy trên **máy hiện tại (`127.0.0.1:8765`)**:

```powershell
.\start-app.ps1
```

Khởi chạy mở cho **mạng LAN / Wi-Fi (`0.0.0.0:8765`)** để dùng thêm trên điện thoại/tablet:

```powershell
.\start-app-lan.ps1
```

Hoặc chạy trực tiếp bằng Python:

```powershell
python backend\api_server.py --port 8765 --open-browser
```

Hoặc chạy bằng **Docker Compose** *(xem hướng dẫn chi tiết tại [`document/DOCKER_DEPLOYMENT_GUIDE.md`](document/DOCKER_DEPLOYMENT_GUIDE.md))*:

```powershell
docker compose up -d --build
```

- **Địa chỉ Web App:** `http://127.0.0.1:8765` (hiển thị huy hiệu phiên bản `v0.9` trên thanh tiêu đề)
- **Tính năng nổi bật trên Web App (`v0.9`):**
  - **Tìm kiếm `< 4 ms`** (SQLite FTS5 + bỏ dấu tiếng Việt + khớp mờ/ngữ âm cho Voice Search + tìm theo biến thể `variants` như `im-`, `-tion`).
  - **Tra cứu Giọng nói 2 chiều & On-Demand Neural Edge-TTS Cache (0 Token AI):** Bấm `🎤` để nói từ cần tra; bấm `🔊 UK` / `🔊 US` hoặc `🔊 Nghe câu` để Backend tổng hợp giọng đọc Neural (`en-US-AndrewNeural` / `en-GB-SoniaNeural`) qua `POST /api/tts/sentence`, lưu cache `.mp3` trực tiếp vào `vault/assets/audio/` (`<node_id>-ex-<sha1_8>.mp3`). Từ lần nghe thứ 2 phát thẳng file local (sẵn sàng offline 100%; tự động fallback sang Web Speech nếu mất mạng).
  - **Thẻ Giải nghĩa 8 phần & Dải Thành tố Trực quan:** Mỗi `Prefix`, `Root`, `Suffix`, `Particle`, `Core Word` đều có thẻ hình ảnh & mô tả riêng — click để chuyển ngay tới Node đó.
  - **Chuẩn hóa Biến thể Đồng hóa Âm vị 3 Lớp (`Canonical Allomorph Hubs`):** Tự động gom các biến thể biến âm (`im-/il-/ir-` → `in-`, `com-/col-/cor-` → `con-`, `-tion/-sion` → `-ion`...) về Node Hub chuẩn bằng trường `variants` và cú pháp `[[canonical-id|surface-label]]`, giúp đồ thị mở rộng liền mạch.
  - **Đồ thị Tương tác 60 FPS & Lọc Theo Cả 6 Loại Cạnh:** Hỗ trợ chế độ `1 Bậc` / `2 Bậc` / `Toàn bộ Kho`, lọc theo **Loại Node** và lọc theo **6 Loại Cạnh** (`HAS_PREFIX`, `HAS_ROOT`, `HAS_SUFFIX`, `USES_PARTICLE`, `COMPOSED_OF_WORD`, `RELATED_TO`) kèm đếm số cạnh, chế độ **Solo 1 nhánh** (`Double-click` / `Chuột phải` / `Alt+Click`) và tự động cắt tỉa nhánh bậc 2 không còn đường kết nối từ tâm.
  - **Neo Thị Giác Thông Minh & Lưới Chọn 8 Ảnh:** Tích hợp Openverse / Wikimedia Commons / Pexels HD / Pixabay HD (tùy chọn API key), định tuyến thông minh giữa ảnh chụp thực tế & tranh minh họa AI, kèm nút `✨ Đưa vào hàng đợi AI vẽ lại ảnh`.
  - **Đồng bộ File `.md` 2 Chiều (`File Watcher`) & Xóa Thông minh (`Smart Delete`):** Sửa trên Web App (*Form Cấu Trúc* / *Raw `.md`*) hoặc bằng VS Code / Obsidian / Notepad đều cập nhật đồ thị tức thì qua SSE (`/api/events`). Khi xóa Node, hệ thống tự bảo vệ các hình vị đang dùng chung và phát hiện Node mồ côi (`degree = 0`).
  - **Hàng đợi Đa Tác Tử & Thanh Phản hồi Lỗi AI (`🛠️ Gửi AI Sửa`):** Đẩy từ mới (`create_node`), yêu cầu vẽ lại ảnh (`redraw_image`) hoặc phản hồi sửa lỗi ngữ nghĩa / IPA / liên kết / ảnh (`fix_node`) vào `vault/queue/pending_words.json` và theo dõi tiến độ trực tiếp qua SSE.

---

## 2. Kết nối AI Agent (Antigravity Plugin: MCP + Multi-Agent Skill)

Dự án đi kèm sẵn gói Plugin chuẩn Antigravity tại `.agents/plugins/etymology-graph/`:
- **MCP Server (`etymology-graph`):** Cung cấp 8 công cụ (`etymology_lookup_node`, `etymology_upsert_node`, `etymology_delete_node`, `etymology_fetch_open_media`, `etymology_list_pending_queue`, `etymology_update_agent_progress`, `etymology_audit_orphans`, `etymology_rebuild_graph`).
- **Multi-Agent Skill (`etymology-tutor-graph`):** Điều phối xử lý hàng đợi theo `task_type` (`fix_node`, `redraw_image`, `create_node`) với quy tắc chống nhiễu đồ thị, trung tính ngữ cảnh và chuẩn quản lý phiên bản (`VERSION` + `document/change-log-version-<VER>.md`).

**Câu lệnh mẫu nhắn cho AI Agent trong Antigravity:**
- *"Xử lý toàn bộ các từ mới, yêu cầu vẽ lại ảnh và phản hồi sửa lỗi trong pending_words.json"*
- *"Thêm từ resilient và cụm phrasal verb bounce back vào kho tri thức Etymology"*

---

## 3. Cài đặt Biến Môi Trường cho `vault/` (Biến Nằm Ở Đâu & Cách Đổi Đường Dẫn)

Thư mục `vault/` là **Single Source of Truth** chỉ gồm file văn bản `.md`, `index.md`, `graph-snapshot.json` và `assets/{images,audio}`. File nhị phân SQLite luôn nằm riêng ở `.cache/etymology_graph.sqlite` cục bộ và tự tái tạo 100% từ `.md`, nên đặt `vault/` trên **Google Drive** sẽ không bao giờ bị lỗi xung đột khóa file.

Hiện có **2 biến môi trường chính** cho đường dẫn Vault (và **1 biến phụ** cho file SQLite) nằm ở **3 nơi** tùy theo cách bạn chạy hệ thống:

| Cách chạy | Biến nằm ở đâu | Tên biến | Mặc định |
| :--- | :--- | :--- | :--- |
| **1. Chạy trực tiếp trên Windows** (`start-app.ps1`, `start-app-lan.ps1`, `python backend\api_server.py`) | **Biến môi trường hệ điều hành** (hoặc truyền thẳng tham số dòng lệnh `--vault-dir`) — code đọc tại `backend/api_server.py` | `ETYMOLOGY_VAULT_DIR` | `<thư-mục-dự-án>\vault` |
| **2. Chạy AI Agent / MCP Server** (Antigravity Plugin) | File [`.agents/plugins/etymology-graph/mcp_config.json`](.agents/plugins/etymology-graph/mcp_config.json) → mục `mcpServers.etymology-graph.env` (code đọc tại `mcp_server/server.py`) | `ETYMOLOGY_VAULT_DIR` | `e:/.../vault` |
| **3. Chạy bằng Docker Compose** | File **`.env`** ở thư mục gốc (sao chép từ [`.env.example`](.env.example)), được [`docker-compose.yml`](docker-compose.yml) mount vào `/app/vault` | `HOST_VAULT_DIR` *(máy Host)*<br>`ETYMOLOGY_VAULT_DIR` *(cố định `/app/vault` bên trong container)* | `./vault` |

> **Lưu ý:** Khi chạy Python trực tiếp trên máy (không qua Docker), `backend/api_server.py` **không tự đọc file `.env`** mà đọc biến môi trường của Windows/PowerShell hoặc cờ `--vault-dir`.

### Cách 1: Chạy trực tiếp bằng PowerShell / Windows

- **Đổi tạm thời cho 1 phiên PowerShell:**
  ```powershell
  $env:ETYMOLOGY_VAULT_DIR = "G:\My Drive\EtymologyVault"
  .\start-app.ps1
  ```
- **Hoặc truyền tham số dòng lệnh (ưu tiên cao hơn biến môi trường):**
  ```powershell
  python backend\api_server.py --vault-dir "G:\My Drive\EtymologyVault" --port 8765 --open-browser
  ```
- **Đặt cố định trên Windows (mở PowerShell mới là tự nhận):**
  1. Nhấn `Win`, tìm **"Edit the system environment variables"** → bấm **Environment Variables...**
  2. Trong mục **User variables**, bấm **New...**
  3. **Variable name:** `ETYMOLOGY_VAULT_DIR`
  4. **Variable value:** `G:\My Drive\EtymologyVault`
  5. Bấm **OK** và mở lại cửa sổ PowerShell / IDE.

### Cách 2: Đồng bộ AI Agent (MCP Server) trỏ cùng Vault

Mở file [`.agents/plugins/etymology-graph/mcp_config.json`](.agents/plugins/etymology-graph/mcp_config.json) và sửa giá trị `ETYMOLOGY_VAULT_DIR` cho trùng khớp với đường dẫn Web App đang dùng (dùng dấu `/` xuôi):

```json
"env": {
  "PYTHONIOENCODING": "utf-8",
  "ETYMOLOGY_VAULT_DIR": "G:/My Drive/EtymologyVault"
}
```

### Cách 3: Chạy bằng Docker Compose

Sao chép `.env.example` thành `.env` tại thư mục gốc dự án rồi sửa dòng `HOST_VAULT_DIR`:

```powershell
Copy-Item .env.example .env
```

Trong file `.env`:

```env
HOST_VAULT_DIR=G:/My Drive/EtymologyVault
ETYMOLOGY_PORT=8765
ETYMOLOGY_VOICE_US=en-US-AndrewNeural
ETYMOLOGY_VOICE_UK=en-GB-SoniaNeural
```

Sau đó áp dụng lại container:

```powershell
docker compose up -d
```

### Các biến môi trường tùy chọn khác

- `ETYMOLOGY_DB_PATH`: Đường dẫn tùy chỉnh cho file chỉ mục SQLite (mặc định `<thư-mục-cha-của-vault>/.cache/etymology_graph.sqlite`; trong Docker cố định ở named volume `/app/.cache/etymology_graph.sqlite`).
- `ETYMOLOGY_HOST` (`127.0.0.1`), `ETYMOLOGY_PORT` (`8765`), `ETYMOLOGY_WATCHER_INTERVAL` (`1.0`).
- `ETYMOLOGY_VOICE_US` (`en-US-AndrewNeural`), `ETYMOLOGY_VOICE_UK` (`en-GB-SoniaNeural`).
- `PEXELS_API_KEY`, `PIXABAY_API_KEY`: API key ảnh Stock HD miễn phí (có thể nhập trực tiếp trên Web App).

---

## 4. Đồng bộ Google Drive, Android APK & `understand-anything`

- **Dành cho App Android APK tương lai:** APK chỉ cần đọc file `vault/graph-snapshot.json` cùng thư mục `vault/assets/` đồng bộ từ Google Drive là có ngay toàn bộ đồ thị, giải nghĩa, ảnh và âm thanh offline.
- **Tương thích `understand-anything`:** Thư mục `vault/` tuân thủ 100% chuẩn **Karpathy LLM Wiki** (`index.md` + `[[wikilinks]]`), có thể chạy trực tiếp với `/understand-knowledge vault`.

---

## 5. Tài liệu Dự án & Kiểm thử Tự động

- **Lịch sử phiên bản & quy chuẩn versioning:** [`document/change-log-version-0.9.md`](document/change-log-version-0.9.md)
- **Hướng dẫn triển khai Docker / LAN / VPS / HTTPS:** [`document/DOCKER_DEPLOYMENT_GUIDE.md`](document/DOCKER_DEPLOYMENT_GUIDE.md)
- **Chạy bộ kiểm thử E2E (5/5):**

```powershell
python tests\test_system_e2e.py
```
