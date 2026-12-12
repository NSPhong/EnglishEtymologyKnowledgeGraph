# Hướng Dẫn Đóng Gói & Triển Khai Docker — Etymology Knowledge Graph

Tài liệu này hướng dẫn chi tiết cách đóng gói, cấu hình, triển khai (Local, Mạng LAN, Linux VPS/NAS) và vận hành hệ thống **Etymology Knowledge Graph** bằng **Docker & Docker Compose**, đồng thời giữ nguyên khả năng đồng bộ 2 chiều theo thời gian thực với **Markdown Vault (`vault/`)**, **Google Drive**, **Obsidian** và **Antigravity AI Agent (`etymology-graph` MCP)**.

---

## 1. Kiến Trúc Đóng Gói Docker

Hệ thống đã được đóng gói gọn nhẹ trên nền **`python:3.13-slim`** với các file cấu hình ở thư mục gốc dự án:

| File | Vai trò |
| :--- | :--- |
| `Dockerfile` | Đóng gói Python 3.13, `ca-certificates`, `tzdata` (`Asia/Ho_Chi_Minh`), `requests`, `edge-tts`, Backend API/SSE, Frontend SPA và `HEALTHCHECK` tự động. |
| `docker-compose.yml` | Khởi chạy dịch vụ `etymology-app` (`0.0.0.0:8765`), tự động khởi động lại (`restart: unless-stopped`) và ánh xạ tách biệt 2 Volume dữ liệu. |
| `.dockerignore` | Loại bỏ `.git`, `.cache` cục bộ, `.env`, bộ test để giảm dung lượng ngữ cảnh build và tránh xung đột file khóa SQLite. |
| `.env.example` | Mẫu cấu hình biến môi trường (cổng mạng, đường dẫn Vault/Google Drive, giọng đọc Neural TTS, API Key ảnh Pexels/Pixabay). |

### Chiến lược Tách 2 Volume Chuẩn Production (An toàn 100% cho Windows, Linux & Google Drive)

```text
Máy Host (Windows / macOS / Linux)                 Container (etymology-knowledge-graph)
┌──────────────────────────────────┐               ┌───────────────────────────────────────────┐
│ ./vault/ (hoặc Google Drive)     │ <── Bind ───> │ /app/vault                                │
│  ├── nodes/**/*.md               │   2-chiều     │  (Single Source of Truth: Markdown,       │
│  ├── assets/{images,audio}/      │   Real-time   │   Ảnh, Audio MP3/OGG, Hàng đợi AI)        │
│  ├── queue/pending_words.json    │               ├───────────────────────────────────────────┤
│  └── graph-snapshot.json         │               │ /app/.cache/etymology_graph.sqlite        │
└──────────────────────────────────┘               │  (Named Volume: etymology_graph_cache     │
                                                   │   Chạy trên Linux FS nội bộ < 2ms, không  │
                                                   │   bao giờ bị lỗi khóa SQLite WAL chéo OS) │
                                                   └───────────────────────────────────────────┘
```

- **Vì sao tách riêng `/app/.cache` ra Named Volume?**
  Thư mục `vault/` chỉ chứa file văn bản `.md`, `.json` và media tĩnh nên bind-mount trực tiếp giữa Windows/Google Drive và Linux Container an toàn tuyệt đối. Ngược lại, cơ sở dữ liệu chỉ mục **SQLite FTS5 (`WAL` mode)** được đặt trong Docker Named Volume `etymology_graph_cache` chạy trên ext4 nội bộ của Docker giúp tốc độ tìm kiếm đạt **`< 2 ms`** và loại bỏ hoàn toàn lỗi khóa file (`database is locked` / `disk I/O error`) khi chạy song song cùng MCP Server trên máy Host. Mỗi lần container khởi động, hệ thống tự động đối chiếu `mtime` & số lượng file `.md` để đồng bộ tức thì mọi thay đổi phát sinh lúc container tắt.

---

## 2. Điều Kiện Tiên Quyết

1. **Đã cài đặt Docker & Docker Compose:**
   - **Windows / macOS:** Cài đặt và **mở ứng dụng Docker Desktop** (đợi biểu tượng cá voi ở khay hệ thống báo *Engine running*).
   - **Linux (Ubuntu / Debian VPS):** Cài `docker-ce` và `docker-compose-plugin`.
   - Kiểm tra nhanh trên Terminal / PowerShell:
     ```powershell
     docker --version
     docker compose version
     docker info
     ```
2. **Kiểm tra xung đột cổng `8765`:**
   - Nếu bạn đang chạy bản Python trực tiếp trên máy Host qua `start-app.ps1` hoặc `start-app-lan.ps1` ở cổng `8765`, hãy tắt cửa sổ PowerShell đó trước khi bật Docker trên cùng cổng `8765` *(hoặc đổi cổng Docker sang `8766` trong file `.env`)*.

---

## 3. Triển Khai Nhanh (Quick Start)

Mở **PowerShell** (trên Windows) hoặc **Terminal** (trên Linux/macOS) tại thư mục gốc của dự án:

### Bước 1: (Tùy chọn) Tạo file cấu hình `.env`
Nếu dùng cấu hình mặc định (cổng `8765`, thư mục `./vault`, giọng Mỹ `en-US-AndrewNeural` & giọng Anh `en-GB-SoniaNeural`), bạn có thể bỏ qua bước này. Nếu muốn tùy biến:

```powershell
Copy-Item .env.example .env
```

### Bước 2: Build Image và Khởi chạy Container chạy ngầm

```powershell
docker compose up -d --build
```

### Bước 3: Kiểm tra trạng thái & Healthcheck

```powershell
docker compose ps
docker compose logs -f --tail=30
```

Khi thấy dòng log:
```text
[Etymology Graph Server] Listening on http://0.0.0.0:8765 | Vault: /app/vault (... nodes, ... edges)
```
và cột `STATUS` của `docker compose ps` hiển thị **`Up ... (healthy)`**, hệ thống đã sẵn sàng!

- **Truy cập trên máy hiện tại:** `http://127.0.0.1:8765`
- **Truy cập từ Điện thoại / Tablet / Máy khác cùng Wi-Fi (LAN):** `http://<IP-LAN-CỦA-MÁY-CHỦ>:8765` *(ví dụ `http://192.168.100.191:8765`)*
- **Kiểm tra API Health JSON:** `http://127.0.0.1:8765/api/health`

> **Lưu ý mở tường lửa khi truy cập qua LAN trên Windows:**
> Nếu điện thoại cùng Wi-Fi không vào được cổng `8765`, chạy 1 lần lệnh PowerShell (quyền Administrator):
> ```powershell
> New-NetFirewallRule -DisplayName "Etymology Graph Docker (8765)" -Direction Inbound -Protocol TCP -LocalPort 8765 -Action Allow
> ```

---

## 4. Bảng Tham Chiếu Biến Môi Trường (`.env`)

Mọi tham số dưới đây có thể đặt trong file `.env` cạnh `docker-compose.yml`:

| Biến môi trường | Mặc định | Ý nghĩa |
| :--- | :--- | :--- |
| `ETYMOLOGY_PORT` | `8765` | Cổng TCP mở ra máy Host / mạng LAN (`http://127.0.0.1:<PORT>`). |
| `HOST_VAULT_DIR` | `./vault` | Đường dẫn thư mục Vault trên máy Host. Có thể trỏ thẳng tới thư mục đồng bộ Google Drive (VD: `G:/My Drive/EtymologyVault`). |
| `TZ` | `Asia/Ho_Chi_Minh` | Múi giờ chuẩn cho trường `updated_at` và lịch sử hoạt động AI Agent. |
| `ETYMOLOGY_WATCHER_INTERVAL` | `1.0` | Chu kỳ quét đồng bộ file `.md` và `pending_words.json` (tính bằng giây). |
| `ETYMOLOGY_VOICE_US` | `en-US-AndrewNeural` | Giọng đọc Neural tiếng Anh-Mỹ cho câu ví dụ & từ vựng thiếu audio (có thể đổi sang `en-US-AriaNeural`, `en-US-JennyNeural`, `en-US-GuyNeural`...). |
| `ETYMOLOGY_VOICE_UK` | `en-GB-SoniaNeural` | Giọng đọc Neural tiếng Anh-Anh (`en-GB-SoniaNeural`, `en-GB-RyanNeural`...). |
| `PEXELS_API_KEY` | *(trống)* | API Key miễn phí của Pexels HD Stock (cũng có thể nhập trực tiếp trên giao diện Web App). |
| `PIXABAY_API_KEY` | *(trống)* | API Key miễn phí của Pixabay HD Stock. |

Sau khi sửa file `.env`, áp dụng ngay bằng lệnh:
```powershell
docker compose up -d
```

---

## 5. Vận Hành Kết Hợp: Docker Web App (24/7) + Antigravity AI Agent

Kiến trúc này cho phép bạn chạy Web App liên tục trong Docker (phục vụ cả máy tính lẫn điện thoại qua Wi-Fi) mà **không cần tắt/bật lại container khi dùng AI Agent**:

1. **Trên Điện thoại / Trình duyệt Web (kết nối vào Docker cổng `8765`):**
   - Bạn tra từ mới chưa có trong kho -> bấm **➕ Thêm vào Hàng đợi AI**.
   - Hoặc phát hiện từ cần tinh chỉnh -> nhập vào thanh **🛠️ Gửi AI Sửa** (hoặc **✨ Đưa vào hàng đợi AI vẽ lại ảnh**).
   - Container ghi trực tiếp yêu cầu vào `./vault/queue/pending_words.json` trên máy Host; các câu ví dụ bạn bấm **🔊 Nghe câu** được tổng hợp `.mp3` lưu thẳng vào `./vault/assets/audio/`.
2. **Trong Antigravity IDE trên máy Host:**
   - Nhắn AI Agent: *"Xử lý các mục đang chờ trong hàng đợi Etymology Vault"*.
   - MCP Server `etymology-graph` trên máy Host tạo/cập nhật file `.md` và ảnh trong `./vault/`.
3. **Tự động cập nhật tức thì (Zero-Restart):**
   - `VaultFileWatcher` bên trong Docker container phát hiện file `.md` mới sau `1 giây`, tự động nạp vào SQLite FTS5 của container và đẩy sự kiện **SSE (`/api/events`)** tới mọi trình duyệt đang mở để vẽ lại đồ thị ngay lập tức!

---

## 6. Triển Khai Sang Máy Chủ Khác / Linux VPS / NAS

### Cách A — Triển khai qua Git (Khuyên dùng cho Linux VPS / Home Server)

```bash
git clone <URL_REPO_CUA_BAN> etymology-graph
cd etymology-graph
# Nếu thư mục vault được đồng bộ riêng, copy hoặc mount vào ./vault
cp .env.example .env
docker compose up -d --build
```

### Cách B — Triển khai Offline bằng File Ảnh `.tar` (Không cần build lại trên máy đích)

1. **Trên máy phát triển (sau khi đã `docker compose build`):**
   ```powershell
   docker save -o etymology-knowledge-graph.tar etymology-knowledge-graph:latest
   ```
2. **Copy 3 thành phần sang máy đích:**
   - File `etymology-knowledge-graph.tar`
   - File `docker-compose.yml` (và `.env` nếu có)
   - Thư mục dữ liệu `vault/`
3. **Trên máy đích:**
   ```bash
   docker load -i etymology-knowledge-graph.tar
   docker compose up -d --no-build
   ```

### Cách C — Đặt sau Reverse Proxy HTTPS (Caddy / Nginx) khi Public qua Tên miền hoặc dùng Micro `🎤` trên Di động

> Trình duyệt hiện đại (Chrome/Safari iOS/Android) yêu cầu kết nối **HTTPS** (hoặc `127.0.0.1`) để cấp quyền Microphone cho nút tìm kiếm giọng nói `🎤`. Khi dùng Reverse Proxy, cần **tắt proxy buffering** để luồng thời gian thực SSE `/api/events` không bị nghẽn:

**Ví dụ cấu hình Caddy (`Caddyfile` — tự động cấp SSL):**
```caddyfile
etymology.example.com {
    reverse_proxy 127.0.0.1:8765 {
        flush_interval -1
    }
}
```

**Ví dụ cấu hình Nginx:**
```nginx
server {
    listen 443 ssl http2;
    server_name etymology.example.com;

    location /api/events {
        proxy_pass http://127.0.0.1:8765/api/events;
        proxy_http_version 1.1;
        proxy_set_header Connection "";
        proxy_set_header Host $host;
        proxy_buffering off;
        proxy_cache off;
        proxy_read_timeout 3600s;
    }

    location / {
        proxy_pass http://127.0.0.1:8765;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        client_max_body_size 25M;
    }
}
```

---

## 7. Các Lệnh Quản Trị, Sao Lưu & Xử Lý Sự Cố

### Các lệnh vận hành thường ngày

```powershell
# Xem log hoạt động thời gian thực
docker compose logs -f

# Khởi động lại nhanh container (< 1 giây nhờ xử lý tín hiệu SIGTERM)
docker compose restart

# Tạm dừng / Bật lại container
docker compose stop
docker compose start

# Gỡ container (GIỮ NGUYÊN 100% dữ liệu ./vault và cache volume)
docker compose down

# Cập nhật code mới sau khi git pull
docker compose up -d --build
```

### Sao lưu (Backup) & Làm mới chỉ mục SQLite

- **Sao lưu toàn bộ tri thức:** Bạn **chỉ cần sao lưu duy nhất thư mục `vault/`** (hoặc đặt `vault/` trên Google Drive). Toàn bộ CSDL đồ thị SQLite FTS5 đều có thể tái tạo 100% từ các file `.md` trong `vault/`.
- **Ép đồng bộ / Rebuild lại toàn bộ chỉ mục SQLite trong Container:**
  ```powershell
  Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8765/api/vault/rebuild"
  ```
  *(Hoặc trên Linux: `curl -X POST http://127.0.0.1:8765/api/vault/rebuild`)*.

### Xử lý sự cố thường gặp (Troubleshooting)

1. **Lỗi `open //./pipe/dockerDesktopLinuxEngine: The system cannot find the file specified` (trên Windows):**
   - Nguyên nhân: Ứng dụng **Docker Desktop** chưa được bật trên Windows.
   - Cách xử lý: Mở **Docker Desktop** từ Start Menu, đợi trạng thái báo *Engine running* rồi chạy lại `docker compose up -d --build`.
2. **Lỗi `Bind for 0.0.0.0:8765 failed: port is already allocated`:**
   - Nguyên nhân: Cổng `8765` đang được sử dụng bởi tiến trình `python backend/api_server.py` (từ `start-app.ps1` / `start-app-lan.ps1`) hoặc một container khác.
   - Cách xử lý: Đóng cửa sổ PowerShell đang chạy server cũ, hoặc tạo file `.env` đặt `ETYMOLOGY_PORT=8766` rồi chạy `docker compose up -d`.
3. **Tính năng đọc câu ví dụ (`🔊 Nghe câu`) báo lỗi mạng lần đầu tiên:**
   - Các câu đã từng bấm nghe (đã có file `.mp3` trong `vault/assets/audio/`) sẽ phát **offline 100%** trong container. Với câu mới chưa có file `.mp3`, container cần kết nối Internet ra ngoài (`HTTPS/443`) để `edge-tts` tải file giọng đọc Neural về lưu vĩnh viễn vào `vault/assets/audio/`.
