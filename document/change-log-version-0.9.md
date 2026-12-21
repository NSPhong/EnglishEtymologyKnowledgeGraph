# Lịch Sử Thay Đổi & Quản Lý Phiên Bản — Etymology Knowledge Graph (`v0.9`)

- **Phiên bản hiện tại:** **`0.9`** *(Beta Baseline)*
- **Ngày phát hành:** `2026-12-21`
- **File nguồn phiên bản:** `VERSION` (đồng bộ tự động tới `/api/health`, Web UI Header, MCP Server và Docker Image)

---

## 1. Quy Chuẩn Quản Lý Phiên Bản Dự Án (Versioning Standard)

Dự án áp dụng mô hình vòng đời phiên bản phân tầng từ giai đoạn **Beta (`0.9.x`)** tiến lên **Bản phát hành chính thức (`1.0`, `2.0`...)** như sơ đồ chuẩn dưới đây:

```mermaid
flowchart TD
    subgraph BETA["Beta Version (Kiểm thử & Hoàn thiện tiền phát hành)"]
        V09(["0.9 (Beta Baseline)"]) --> V091["0.9.1 (Patch / Tối ưu)"]
        V091 --> V092["0.9.2 (Patch / Sửa lỗi)"]
        V092 --> V093["0.9.3 (Patch / Ổn định)"]
    end

    V09 -. "Đạt chuẩn nghiệm thu sớm" .-> V10
    V093 ==> V10(["1.0 (Major Stable Release)"])

    V10 --> V101["1.0.1"] --> V102["1.0.2"] ==> V11(["1.1 (Minor Feature)"])
    V10 -. "Nâng cấp tính năng trực tiếp" .-> V11

    V11 --> V111["1.1.1"] ==> V20(["2.0 (Major Release)"])
    V11 -. "Nâng cấp kiến trúc lớn" .-> V20
    V10 -. "Bước nhảy thế hệ mới" .-> V20

    V20 --> V201["2.0.1"] --> V202["2.0.2"] ==> V21(["2.1 (Minor Feature)"])
    V20 -.-> V21
    V21 --> V211["2.1.1"] --> V212["2.1.2"] ==> V22(["2.2 (Minor Feature)"])
    V21 -.-> V22
```

### Bảng Quy Tắc Tăng Số Phiên Bản

| Cấp phiên bản | Định dạng | Ví dụ | Khi nào áp dụng |
| :--- | :--- | :--- | :--- |
| **Beta Milestone** | `0.9` | `0.9` | Bản hoàn thiện tính năng cốt lõi đang trong giai đoạn kiểm thử thực tế, mở rộng dữ liệu và tinh chỉnh hiệu năng trước khi phát hành chính thức `1.0`. |
| **Beta Patch** | `0.9.x` | `0.9.1`, `0.9.2`, `0.9.3` | Sửa lỗi (bugfix), tối ưu hiệu năng (như tối ưu kéo thả đồ thị 60 FPS), tinh chỉnh UX/UI hoặc quy tắc Agent trong giai đoạn Beta. |
| **Major Release** | `X.0` | `1.0`, `2.0` | **`1.0`**: Bản chính thức ổn định đầu tiên (hợp nhất vào nhánh `main`). **`2.0+`**: Thay đổi lớn về kiến trúc, nền tảng mới (ví dụ bản Android APK độc lập, đồng bộ Cloud đa thiết bị) hoặc thay đổi schema cốt lõi. |
| **Minor Release** | `X.Y` | `1.1`, `2.1`, `2.2` | Bổ sung tính năng mới, module mới, công cụ MCP mới tương thích ngược hoàn toàn với kho dữ liệu `vault/` hiện tại. |
| **Patch Release** | `X.Y.Z` | `1.0.1`, `1.0.2`, `1.1.1`, `2.0.1` | Vá lỗi, cải thiện tốc độ/bộ nhớ, cập nhật bảo mật hoặc chỉnh sửa nhỏ không làm thay đổi tập tính năng của bản `X.Y`. |

### Quy Tắc Cập Nhật File Changelog & Git Tag Cho Mọi Lần Thay Đổi

1. Cập nhật số phiên bản mới vào file `VERSION` ở thư mục gốc.
2. Đổi tên file changelog trong `document/` theo đúng phiên bản hiện hành: `document/change-log-version-<VERSION>.md` (ví dụ `change-log-version-0.9.1.md`, `change-log-version-1.0.md`).
3. **Ghi nối tiếp mục phiên bản mới lên đầu phần Lịch sử Phiên bản** (giữ nguyên toàn bộ lịch sử của các phiên bản trước ở phía dưới), phân nhóm rõ theo: `Added` (Thêm mới), `Changed` (Thay đổi), `Fixed` (Sửa lỗi), `Performance` (Hiệu năng).
4. Commit Git kèm tiền tố phiên bản và gắn thẻ Git Tag tương ứng (`git tag -a v<VERSION> -m "Release v<VERSION>: ..."`).

---

## 2. Lịch Sử Chi Tiết Các Phiên Bản (Release History)

### [Version `0.9`] — `2026-12-21` *(Beta Baseline — Mốc định danh phiên bản đầu tiên)*

#### Added (Tính năng & Kiến trúc cốt lõi)
- **Kho Tri Thức Từ Nguyên Portable Markdown Vault (`vault/`) + SQLite FTS5 (`< 4 ms`):**
  - Chuẩn hóa mô hình dữ liệu đồ thị gồm 8 loại Node (`word`, `prefix`, `root`, `suffix`, `particle`, `phrasal_verb`, `collocation`, `idiom`) và 6 loại Cạnh quan hệ (`HAS_PREFIX`, `HAS_ROOT`, `HAS_SUFFIX`, `USES_PARTICLE`, `COMPOSED_OF_WORD`, `RELATED_TO`).
  - Tách biệt hoàn toàn dữ liệu nguồn `.md` trong `vault/` (tương thích 100% chuẩn Karpathy LLM Wiki & Obsidian, đồng bộ an toàn qua Google Drive) với bộ chỉ mục tìm kiếm cục bộ `.cache/etymology_graph.sqlite` (hỗ trợ tìm tiếng Việt không dấu và khớp mờ/ngữ âm cho Voice Search).
  - Quy mô kho tri thức hiện tại đạt **455 Nodes, 662 Edges** với `0` lỗi wikilink đứt gãy.
- **Hệ Sinh Thái AI Agent & MCP Server (`etymology-graph` — 8 Tools):**
  - Cung cấp 8 công cụ MCP (`etymology_lookup_node`, `etymology_upsert_node`, `etymology_delete_node`, `etymology_fetch_open_media`, `etymology_list_pending_queue`, `etymology_update_agent_progress`, `etymology_audit_orphans`, `etymology_rebuild_graph`) và Multi-Agent Skill `etymology-tutor-graph`.
  - Đồng bộ 2 chiều thời gian thực giữa chỉnh sửa file `.md` bên ngoài, MCP Server và giao diện Web App qua `VaultFileWatcher` + luồng **Server-Sent Events (`/api/events`)**.
- **Neo Thị Giác Thông Minh & Thanh Phản Hồi Lỗi AI Trực Tiếp:**
  - Giao thức kiểm duyệt ảnh **Bounded 1-Shot Visual Inspection** (xem ảnh thật trước khi viết mô tả, tự động chuyển sang AI vẽ minh họa cho khái niệm trừu tượng, tích hợp tìm kiếm lưới 8 ảnh Openverse / Wikimedia / Pexels HD / Pixabay HD và nút `✨ Đưa vào hàng đợi AI vẽ lại ảnh`).
  - Thanh phản hồi lỗi trực tiếp trên thẻ từ (`🛠️ Gửi AI Sửa` — `task_type: "fix_node"`) cho phép người dùng ghi nhận lỗi ngữ nghĩa, phát âm/IPA, liên kết đồ thị hoặc hình ảnh vào hàng đợi để AI Agent tự động sửa chính xác.
- **On-Demand Neural Edge-TTS Audio Cache (`0 Token AI`):**
  - Endpoint `POST /api/tts/sentence` tổng hợp giọng đọc Neural tự nhiên (`en-US-AndrewNeural` / `en-GB-SoniaNeural`) theo yêu cầu và lưu cache `.mp3` trực tiếp vào `vault/assets/audio/` phục vụ phát lại tức thì và dùng offline, kèm bộ xếp hạng giọng đọc Web Speech dự phòng khi mất mạng.
- **Bộ Lọc Đồ Thị Theo Cả 6 Loại Cạnh Quan Hệ & Cắt Tỉa Nhánh Bậc 2:**
  - Thanh công cụ đồ thị hỗ trợ lọc độc lập theo **Loại Node** và **6 Loại Cạnh** (`Prefix`, `Root`, `Suffix`, `Particle`, `Core Word`, `Related`) kèm huy hiệu đếm số cạnh, chế độ Solo 1 nhánh (`Double-click` / `Chuột phải` / `Alt+Click`) và tự động ẩn các nhánh từ bậc 2 không còn đường kết nối từ tâm.
- **Đóng Gói Docker & Hỗ Trợ Mạng Nội Bộ (LAN):**
  - Đóng gói hoàn chỉnh với `Dockerfile`, `docker-compose.yml` (kiến trúc tách 2 Volume `vault` + `etymology_graph_cache`, xử lý tín hiệu `SIGTERM`), script `start-app-lan.ps1` và tài liệu hướng dẫn tại `document/DOCKER_DEPLOYMENT_GUIDE.md`.
- **Quản Lý Phiên Bản Tập Trung:**
  - Thiết lập file `VERSION` (`0.9`), hiển thị trực tiếp huy hiệu phiên bản `v0.9` trên thanh tiêu đề Web App, `/api/health` và log khởi động Server.

#### Fixed & Guardrails (Chống nhiễu & Chuẩn hóa Đồ thị)
- **4 Lớp Chống Nhiễu Đồ Thị & Trung Tính Ngữ Cảnh:** Khóa chặt liên kết `related` chỉ cho phép nối các từ thực sự chia sẻ chung `root` hoặc `core_word`, ngăn khuếch đại đồ thị bậc 2 qua cạnh ngang và loại bỏ thiên lệch ngữ cảnh kỹ thuật trong câu ví dụ từ vựng phổ thông.
- **Chuẩn Hóa Biến Thể Đồng Hóa Âm Vị 3 Lớp (Canonical Allomorph Mapping):** Tự động quy tụ các biến thể biến âm (`im-/il-/ir-` → `in-`, `com-/col-/cor-` → `con-`, `ac-/at-/ap-` → `ad-`, `-tion/-sion` → `-ion`, `-able` → `-ible`...) về một Node Hub chuẩn duy nhất với trường `variants` và cú pháp `[[canonical-id|surface-label]]`.

#### Known Issues (Dự kiến xử lý ở `0.9.1`)
- Tối ưu hiệu năng 60 FPS khi kéo thả Node trên đồ thị quy mô lớn (`455+ nodes`, ảnh gốc độ phân giải cao): loại bỏ `ctx.shadowBlur` theo từng frame, pre-bake sprite ảnh tròn `96×96 px`, cache `measureText`/`canvasRect`, dùng `CanvasPattern` cho nền chấm và bổ sung giới hạn khoảng cách lực đẩy + Viewport Culling trong `frontend/js/graph-engine.js`.
