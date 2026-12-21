"""Multithreaded HTTP REST + Server-Sent Events (SSE) API Server (`port 8765`).

Serves:
  - `/api/*` JSON REST & `/api/events` SSE live stream
  - `/vault/assets/*` local images and UK/US audio (with HTTP Byte-Range support)
  - `/` & static `frontend/*` Web App assets

Zero external web framework dependencies (uses Python 3.13 `http.server.ThreadingHTTPServer`).
"""

from __future__ import annotations

import argparse
import base64
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import importlib
import json
import mimetypes
import os
from pathlib import Path
import queue
import re
import signal
import sys
import threading
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse
import webbrowser

try:
    import requests
except ImportError:  # pragma: no cover
    requests = None  # type: ignore[assignment]

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend import get_app_version
from backend.graph_db import VaultGraphManager
from backend.tts_service import synthesize_and_cache_tts
from backend.watcher import VaultFileWatcher

DEFAULT_VAULT_DIR = PROJECT_ROOT / "vault"
DEFAULT_FRONTEND_DIR = PROJECT_ROOT / "frontend"

USER_AGENT = (
    "EtymologyKnowledgeGraph/1.0 "
    "(https://127.0.0.1:8765; educational offline-first etymology dictionary) PythonRequests"
)

# Register common modern web media MIME types explicitly for Windows
mimetypes.add_type("application/javascript", ".js")
mimetypes.add_type("application/javascript", ".mjs")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("audio/mpeg", ".mp3")
mimetypes.add_type("audio/ogg", ".ogg")

MIME_TO_EXT: dict[str, str] = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/svg+xml": "svg",
    "image/gif": "gif",
}


class SSEBroker:
    """Thread-safe pub/sub broker managing live `/api/events` SSE client queues."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._clients: set[queue.Queue[tuple[str, Any] | None]] = set()
        self._closed = False

    def subscribe(self) -> queue.Queue[tuple[str, Any] | None]:
        q: queue.Queue[tuple[str, Any] | None] = queue.Queue(maxsize=256)
        with self._lock:
            if self._closed:
                q.put_nowait(None)
            else:
                self._clients.add(q)
        return q

    def unsubscribe(self, q: queue.Queue[tuple[str, Any] | None]) -> None:
        with self._lock:
            self._clients.discard(q)

    def broadcast(self, event_type: str, payload: Any) -> None:
        with self._lock:
            if self._closed:
                return
            clients = list(self._clients)
        for q in clients:
            try:
                q.put_nowait((event_type, payload))
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait((event_type, payload))
                except Exception:
                    pass

    def close(self) -> None:
        with self._lock:
            self._closed = True
            clients = list(self._clients)
            self._clients.clear()
        for q in clients:
            try:
                q.put_nowait(None)
            except Exception:
                pass


def _infer_image_ext(content_type: str, url_or_name: str = "") -> str:
    ct_base = (content_type or "").split(";", 1)[0].strip().lower()
    if ct_base in MIME_TO_EXT:
        return MIME_TO_EXT[ct_base]
    lower_url = url_or_name.split("?", 1)[0].lower()
    for ext in ("svg", "png", "webp", "gif", "jpg", "jpeg"):
        if lower_url.endswith(f".{ext}"):
            return "jpg" if ext == "jpeg" else ext
    return "jpg"


def _cleanup_previous_node_images(dest_dir: Path, node_id: str, keep_filename: str) -> None:
    for old_file in dest_dir.glob(f"{node_id}.*"):
        if old_file.name.lower() != keep_filename.lower():
            try:
                old_file.unlink()
            except OSError:
                pass


def _save_data_url_image(data_url: str, dest_dir: Path, node_id: str) -> str:
    match = re.match(r"^data:([^;,]+)?(?:;charset=[^;,]+)?;base64,(.+)$", data_url.strip(), re.DOTALL)
    if not match:
        raise ValueError("Invalid image_data_url; expected base64 data URL")
    mime = (match.group(1) or "image/png").strip().lower()
    b64_payload = match.group(2).strip()
    raw_bytes = base64.b64decode(b64_payload)
    if not raw_bytes:
        raise ValueError("Decoded image is empty")
    ext = _infer_image_ext(mime)
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{node_id}.{ext}"
    (dest_dir / filename).write_bytes(raw_bytes)
    _cleanup_previous_node_images(dest_dir, node_id, filename)
    return f"assets/images/{filename}"


def _download_remote_image(image_url: str, dest_dir: Path, node_id: str) -> str:
    if requests is None:
        raise RuntimeError("requests package is unavailable for remote image download")
    resp = requests.get(
        image_url.strip(),
        headers={"User-Agent": USER_AGENT},
        timeout=20,
    )
    resp.raise_for_status()
    if not resp.content:
        raise ValueError("Downloaded image content is empty")
    ext = _infer_image_ext(resp.headers.get("Content-Type", ""), image_url)
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{node_id}.{ext}"
    (dest_dir / filename).write_bytes(resp.content)
    _cleanup_previous_node_images(dest_dir, node_id, filename)
    return f"assets/images/{filename}"


def _fetch_open_source_image(
    node: dict[str, Any],
    search_query: str,
    vault_dir: Path,
) -> tuple[str, str]:
    """Fetch an open-license image via `mcp_server.media_fetcher` if available, else Wikimedia Commons API."""
    query = search_query.strip() or node["title"]
    node_id = node["id"]

    # 1. Try delegating to sibling `mcp_server.media_fetcher` module if present
    try:
        mf = importlib.import_module("mcp_server.media_fetcher")
        if hasattr(mf, "fetch_open_image"):
            res = mf.fetch_open_image(
                vault_dir=vault_dir,
                node_id=node_id,
                node_type=node["type"],
                title=node["title"],
                search_query=query,
                core_meaning=node.get("core_meaning") or "",
                prefer_photo=node["type"] not in ("prefix", "suffix", "particle"),
            )
            img_rel = (res.get("image_path") or res.get("image") or "") if isinstance(res, dict) else ""
            if img_rel:
                return str(img_rel), str(res.get("image_caption") or res.get("caption") or "")
        elif hasattr(mf, "fetch_node_media"):
            res = mf.fetch_node_media(
                vault_dir=vault_dir,
                node_id=node_id,
                node_type=node["type"],
                title=node["title"],
                search_query=query,
                core_meaning=node.get("core_meaning") or "",
                fetch_audio=False,
            )
            img_rel = (res.get("image_path") or res.get("image") or "") if isinstance(res, dict) else ""
            if img_rel:
                return str(img_rel), str(res.get("image_caption") or "")
    except Exception:
        pass

    # 2. Built-in Wikimedia Commons API search fallback
    if requests is None:
        raise RuntimeError("requests library is not available for Wikimedia search")

    api_url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "generator": "search",
        "gsrnamespace": "6",
        "gsrsearch": f"{query} filetype:bitmap|drawing",
        "gsrlimit": "6",
        "prop": "imageinfo",
        "iiprop": "url|mime|extmetadata",
        "iiurlwidth": "800",
        "format": "json",
    }
    resp = requests.get(api_url, params=params, headers={"User-Agent": USER_AGENT}, timeout=15)
    resp.raise_for_status()
    payload = resp.json()
    pages = (payload.get("query") or {}).get("pages") or {}
    if not pages:
        raise LookupError(f"No open-license image found on Wikimedia Commons for '{query}'")

    for _, page in sorted(pages.items(), key=lambda kv: kv[1].get("index", 999)):
        infos = page.get("imageinfo") or []
        if not infos:
            continue
        info = infos[0]
        dl_url = info.get("thumburl") or info.get("url")
        if not dl_url:
            continue
        rel_img = _download_remote_image(dl_url, vault_dir / "assets" / "images", node_id)
        ext_meta = info.get("extmetadata") or {}
        desc_html = ((ext_meta.get("ImageDescription") or {}).get("value") or "").strip()
        clean_desc = re.sub(r"<[^>]+>", "", desc_html).strip()
        if len(clean_desc) > 220:
            clean_desc = clean_desc[:217] + "..."
        return rel_img, clean_desc

    raise LookupError(f"No downloadable Wikimedia image found for '{query}'")


class EtymologyHTTPServer(ThreadingHTTPServer):
    """ThreadingHTTPServer carrying `VaultGraphManager`, `VaultFileWatcher`, and `SSEBroker`."""

    daemon_threads = True
    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        vault_dir: Path | str = DEFAULT_VAULT_DIR,
        frontend_dir: Path | str = DEFAULT_FRONTEND_DIR,
        db_path: Path | str | None = None,
        start_watcher: bool = True,
        watcher_interval: float = 1.0,
    ) -> None:
        self.vault_dir = Path(vault_dir).resolve()
        self.frontend_dir = Path(frontend_dir).resolve()
        self.sse_broker = SSEBroker()
        self.manager = VaultGraphManager(vault_dir=self.vault_dir, db_path=db_path)
        self.manager.add_event_listener(self.sse_broker.broadcast)
        self.watcher = VaultFileWatcher(
            manager=self.manager,
            poll_interval=watcher_interval,
        )
        super().__init__(server_address, EtymologyRequestHandler)
        if start_watcher:
            self.watcher.start()

    def server_close(self) -> None:
        try:
            self.sse_broker.close()
        except Exception:
            pass
        try:
            self.watcher.stop(timeout=2.0)
        except Exception:
            pass
        try:
            self.manager.close()
        except Exception:
            pass
        super().server_close()


class EtymologyRequestHandler(BaseHTTPRequestHandler):
    """HTTP/1.1 handler for REST `/api/*`, SSE `/api/events`, `/vault/assets/*`, and `frontend/*`."""

    protocol_version = "HTTP/1.1"

    @property
    def app_server(self) -> EtymologyHTTPServer:
        return self.server  # type: ignore[return-value]

    def log_message(self, fmt: str, *args: Any) -> None:
        # Keep console logs concise; suppress high-frequency SSE or asset noise if needed
        sys.stderr.write(f"[API] {self.address_string()} - {fmt % args}\n")

    # ------------------------------------------------------------------
    # Response & Request Helpers
    # ------------------------------------------------------------------

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type, Accept, Cache-Control, Range")

    def _send_json(self, data: Any, status: int = HTTPStatus.OK) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(int(status))
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_error_json(self, message: str, status: int = HTTPStatus.BAD_REQUEST, **extra: Any) -> None:
        payload: dict[str, Any] = {"error": message, "status": int(status)}
        payload.update(extra)
        self._send_json(payload, status=status)

    def _read_json_body(self) -> dict[str, Any]:
        length_str = self.headers.get("Content-Length", "0").strip()
        try:
            length = int(length_str)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        if not raw:
            return {}
        parsed = json.loads(raw.decode("utf-8"))
        if not isinstance(parsed, dict):
            raise ValueError("JSON request body must be an object")
        return parsed

    def _serve_static_file(self, file_path: Path, base_dir: Path, cache_control: str = "no-cache") -> None:
        try:
            resolved = file_path.resolve()
            resolved.relative_to(base_dir.resolve())
        except ValueError:
            self._send_error_json("Forbidden path", HTTPStatus.FORBIDDEN)
            return

        if not resolved.is_file():
            self._send_error_json("File not found", HTTPStatus.NOT_FOUND, path=file_path.name)
            return

        ctype, _ = mimetypes.guess_type(str(resolved))
        if not ctype:
            ctype = "application/octet-stream"
        if ctype.startswith(("text/", "application/javascript", "application/json")):
            ctype = f"{ctype}; charset=utf-8"

        file_size = resolved.stat().st_size
        range_header = self.headers.get("Range", "").strip()

        if range_header.startswith("bytes=") and file_size > 0:
            m = re.match(r"^bytes=(\d*)-(\d*)$", range_header)
            if m:
                start_s, end_s = m.group(1), m.group(2)
                start = int(start_s) if start_s else 0
                end = int(end_s) if end_s else file_size - 1
                start = max(0, min(start, file_size - 1))
                end = max(start, min(end, file_size - 1))
                chunk_len = end - start + 1
                with resolved.open("rb") as fh:
                    fh.seek(start)
                    data = fh.read(chunk_len)
                self.send_response(HTTPStatus.PARTIAL_CONTENT)
                self._send_cors_headers()
                self.send_header("Content-Type", ctype)
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Range", f"bytes {start}-{end}/{file_size}")
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", cache_control)
                self.end_headers()
                self.wfile.write(data)
                return

        data = resolved.read_bytes()
        self.send_response(HTTPStatus.OK)
        self._send_cors_headers()
        self.send_header("Content-Type", ctype)
        self.send_header("Accept-Ranges", "bytes")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", cache_control)
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------------------------
    # HTTP Verb Dispatchers
    # ------------------------------------------------------------------

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        manager = self.app_server.manager

        try:
            if path == "/api/health":
                self._send_json(
                    {
                        "status": "ok",
                        "version": get_app_version(),
                        "stats": manager.get_stats(),
                    }
                )
                return

            if path == "/api/graph":
                self._send_json(manager.get_full_graph())
                return

            if path == "/api/search":
                q = (qs.get("q") or [""])[0]
                ntype = (qs.get("type") or [None])[0]
                try:
                    limit = int((qs.get("limit") or ["25"])[0])
                except ValueError:
                    limit = 25
                self._send_json(manager.search_nodes(query=q, node_type=ntype, limit=limit))
                return

            if path == "/api/media/providers":
                mf = importlib.import_module("mcp_server.media_fetcher")
                self._send_json(mf.get_media_provider_status())
                return

            if path == "/api/media/search":
                q = (qs.get("q") or [""])[0].strip()
                ntype = (qs.get("type") or ["word"])[0].strip()
                title = (qs.get("title") or [""])[0].strip()
                try:
                    limit = min(12, max(1, int((qs.get("limit") or ["8"])[0])))
                except ValueError:
                    limit = 8
                mf = importlib.import_module("mcp_server.media_fetcher")
                res = mf.search_open_image_candidates(
                    query=q,
                    node_type=ntype,
                    title=title,
                    limit=limit,
                )
                self._send_json(res)
                return

            if path.startswith("/api/nodes/"):
                node_id = unquote(path[len("/api/nodes/") :]).strip("/")
                if not node_id:
                    self._send_error_json("Missing node id", HTTPStatus.BAD_REQUEST)
                    return
                try:
                    depth = int((qs.get("depth") or ["2"])[0])
                except ValueError:
                    depth = 2
                result = manager.get_node_with_subgraph(node_id, depth=depth)
                if result is None:
                    self._send_error_json("Node not found", HTTPStatus.NOT_FOUND, id=node_id)
                else:
                    self._send_json(result)
                return

            if path == "/api/orphans":
                self._send_json({"orphans": manager.audit_orphans()})
                return

            if path == "/api/queue":
                self._send_json(
                    {
                        "items": manager.list_queue(),
                        "activity": manager.get_agent_activity(60),
                    }
                )
                return

            if path == "/api/events":
                self._handle_sse_stream()
                return

            if path.startswith("/api/"):
                self._send_error_json(f"Unknown API endpoint: {path}", HTTPStatus.NOT_FOUND)
                return

            # Serve /vault/graph-snapshot.json, /vault/index.md, and /vault/assets/<subpath>
            if path in ("/vault/graph-snapshot.json", "/vault/index.md"):
                fname = path.split("/")[-1]
                self._serve_static_file(self.app_server.vault_dir / fname, self.app_server.vault_dir)
                return

            if path.startswith("/vault/assets/"):
                subpath = unquote(path[len("/vault/assets/") :]).lstrip("/")
                assets_root = self.app_server.vault_dir / "assets"
                self._serve_static_file(assets_root / subpath, assets_root, cache_control="public, max-age=300")
                return

            if path.startswith("/assets/"):
                subpath = unquote(path[len("/assets/") :]).lstrip("/")
                assets_root = self.app_server.vault_dir / "assets"
                self._serve_static_file(assets_root / subpath, assets_root, cache_control="public, max-age=300")
                return

            # Serve frontend/* static files
            frontend_root = self.app_server.frontend_dir
            rel = unquote(path).lstrip("/")
            if not rel:
                rel = "index.html"
            candidate = frontend_root / rel
            if candidate.is_dir():
                candidate = candidate / "index.html"

            if not candidate.is_file() and rel == "index.html":
                fallback_html = (
                    "<!doctype html><html><head><meta charset='utf-8'>"
                    "<title>Etymology Knowledge Graph API</title></head>"
                    "<body><h1>Etymology Knowledge Graph Backend Running</h1>"
                    "<p>API Health: <a href='/api/health'>/api/health</a></p></body></html>"
                ).encode("utf-8")
                self.send_response(HTTPStatus.OK)
                self._send_cors_headers()
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(fallback_html)))
                self.end_headers()
                self.wfile.write(fallback_html)
                return

            self._serve_static_file(candidate, frontend_root, cache_control="no-cache")
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_POST(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        manager = self.app_server.manager

        try:
            if path == "/api/nodes":
                body = self._read_json_body()
                created = manager.upsert_node(body)
                self._send_json(created, status=HTTPStatus.OK)
                return

            if path.startswith("/api/nodes/") and path.endswith("/media"):
                node_id = unquote(path[len("/api/nodes/") : -len("/media")]).strip("/")
                existing = manager.get_node(node_id)
                if existing is None:
                    self._send_error_json("Node not found", HTTPStatus.NOT_FOUND, id=node_id)
                    return

                body = self._read_json_body()
                updates: dict[str, Any] = {}
                images_dir = self.app_server.vault_dir / "assets" / "images"

                if body.get("image_data_url"):
                    updates["image"] = _save_data_url_image(
                        str(body["image_data_url"]), images_dir, existing["id"]
                    )
                elif body.get("image_url"):
                    updates["image"] = _download_remote_image(
                        str(body["image_url"]), images_dir, existing["id"]
                    )
                elif body.get("open_search_query"):
                    rel_img, auto_caption = _fetch_open_source_image(
                        node=existing,
                        search_query=str(body["open_search_query"]),
                        vault_dir=self.app_server.vault_dir,
                    )
                    updates["image"] = rel_img
                    if auto_caption and "image_caption" not in body and not existing.get("image_caption"):
                        updates["image_caption"] = auto_caption

                if "image_caption" in body and body["image_caption"] is not None:
                    updates["image_caption"] = str(body["image_caption"]).strip()

                merged = dict(existing)
                merged.update(updates)
                updated_node = manager.upsert_node(merged)
                self._send_json(
                    {
                        **updated_node,
                        "status": "ok",
                        "node": updated_node,
                    }
                )
                return

            if path == "/api/media/providers":
                body = self._read_json_body()
                mf = importlib.import_module("mcp_server.media_fetcher")
                status = mf.save_media_provider_keys(
                    pexels_api_key=body.get("pexels_api_key"),
                    pixabay_api_key=body.get("pixabay_api_key"),
                )
                self._send_json({"status": "ok", **status}, status=HTTPStatus.OK)
                return

            if path == "/api/queue":
                body = self._read_json_body()
                term = str(body.get("term") or "").strip()
                if not term:
                    self._send_error_json("Field 'term' is required", HTTPStatus.BAD_REQUEST)
                    return
                note = str(body.get("note") or "")
                source = str(body.get("source") or "web")
                task_type = str(body.get("task_type") or "create_node")
                node_id = str(body.get("node_id") or "").strip() or None
                feedback_category = str(body.get("feedback_category") or "").strip()
                item = manager.enqueue_word(
                    term=term,
                    note=note,
                    source=source,
                    task_type=task_type,
                    node_id=node_id,
                    feedback_category=feedback_category,
                )
                self._send_json(item, status=HTTPStatus.OK)
                return

            if path == "/api/tts/sentence":
                body = self._read_json_body()
                raw_text = str(body.get("text") or "").strip()
                if not raw_text:
                    self._send_error_json("Field 'text' is required", HTTPStatus.BAD_REQUEST)
                    return
                raw_node_id = str(body.get("node_id") or "").strip()
                accent = "uk" if str(body.get("accent") or "us").strip().lower() == "uk" else "us"
                kind = "word" if str(body.get("kind") or "example").strip().lower() == "word" else "example"

                existing_node = manager.get_node(raw_node_id) if raw_node_id else None
                resolved_nid = existing_node["id"] if existing_node else (raw_node_id or "general")
                is_morpheme = bool(
                    existing_node and existing_node.get("type") in ("prefix", "root", "suffix")
                )

                tts_res = synthesize_and_cache_tts(
                    vault_dir=self.app_server.vault_dir,
                    node_id=resolved_nid,
                    text=raw_text,
                    accent=accent,
                    kind=kind,
                    is_morpheme=is_morpheme,
                )

                # When synthesizing missing word/phrase pronunciation (`kind="word"`),
                # persist `audio_us` / `audio_uk` back into the Vault node for offline/APK reuse.
                node_updated = False
                if kind == "word" and existing_node is not None:
                    audio_field = f"audio_{accent}"
                    if existing_node.get(audio_field) != tts_res["audio_path"]:
                        patched = dict(existing_node)
                        patched[audio_field] = tts_res["audio_path"]
                        manager.upsert_node(patched)
                        node_updated = True

                self._send_json({**tts_res, "node_updated": node_updated}, status=HTTPStatus.OK)
                return

            if path == "/api/resync":
                res = manager.sync_all_from_vault()
                self._send_json(res, status=HTTPStatus.OK)
                return

            self._send_error_json(f"Unknown POST endpoint: {path}", HTTPStatus.NOT_FOUND)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except LookupError as exc:
            self._send_error_json(str(exc), HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PUT(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        manager = self.app_server.manager

        try:
            if path.startswith("/api/nodes/"):
                node_id = unquote(path[len("/api/nodes/") :]).strip("/")
                if not node_id:
                    self._send_error_json("Missing node id", HTTPStatus.BAD_REQUEST)
                    return
                body = self._read_json_body()
                is_raw_mode = body.get("mode") == "raw" or (
                    "raw_markdown" in body and len(set(body.keys()) - {"raw_markdown", "mode", "id"}) == 0
                )
                if "raw_markdown" in body and is_raw_mode:
                    updated = manager.update_raw_markdown(node_id, str(body["raw_markdown"]))
                else:
                    existing = manager.get_node(node_id) or {}
                    merged = dict(existing)
                    merged.update({k: v for k, v in body.items() if k not in ("raw_markdown", "mode")})
                    if not merged.get("id"):
                        merged["id"] = existing.get("id") or node_id
                    updated = manager.upsert_node(merged)
                self._send_json(updated, status=HTTPStatus.OK)
                return

            self._send_error_json(f"Unknown PUT endpoint: {path}", HTTPStatus.NOT_FOUND)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_PATCH(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        manager = self.app_server.manager

        try:
            if path.startswith("/api/queue/"):
                id_or_term = unquote(path[len("/api/queue/") :]).strip("/")
                if not id_or_term:
                    self._send_error_json("Missing queue id or term", HTTPStatus.BAD_REQUEST)
                    return
                body = self._read_json_body()
                updated = manager.update_queue_status(
                    item_id_or_term=id_or_term,
                    status=str(body.get("status") or "queued"),
                    agent_name=str(body.get("agent_name") or "Etymology Agent"),
                    message=str(body.get("message") or ""),
                    node_id=body.get("node_id"),
                )
                self._send_json(updated, status=HTTPStatus.OK)
                return

            self._send_error_json(f"Unknown PATCH endpoint: {path}", HTTPStatus.NOT_FOUND)
        except (ValueError, json.JSONDecodeError) as exc:
            self._send_error_json(str(exc), HTTPStatus.BAD_REQUEST)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    def do_DELETE(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        manager = self.app_server.manager

        try:
            if path.startswith("/api/nodes/"):
                node_id = unquote(path[len("/api/nodes/") :]).strip("/")
                if not node_id:
                    self._send_error_json("Missing node id", HTTPStatus.BAD_REQUEST)
                    return
                cleanup_raw = (qs.get("cleanup_orphans") or ["false"])[0].strip().lower()
                cleanup = cleanup_raw in ("true", "1", "yes")
                res = manager.delete_node(node_id, cleanup_orphans=cleanup)
                self._send_json(res, status=HTTPStatus.OK)
                return

            if path.startswith("/api/queue/"):
                item_id = unquote(path[len("/api/queue/") :]).strip("/")
                removed = manager.remove_queue_item(item_id)
                self._send_json({"id": item_id, "removed": removed}, status=HTTPStatus.OK)
                return

            self._send_error_json(f"Unknown DELETE endpoint: {path}", HTTPStatus.NOT_FOUND)
        except KeyError as exc:
            self._send_error_json(str(exc), HTTPStatus.NOT_FOUND)
        except Exception as exc:
            self._send_error_json(str(exc), HTTPStatus.INTERNAL_SERVER_ERROR)

    # ------------------------------------------------------------------
    # Server-Sent Events (`/api/events`)
    # ------------------------------------------------------------------

    def _write_sse_chunk(self, raw_bytes: bytes) -> None:
        header = f"{len(raw_bytes):x}\r\n".encode("ascii")
        self.wfile.write(header + raw_bytes + b"\r\n")
        self.wfile.flush()

    def _handle_sse_stream(self) -> None:
        self.close_connection = True
        self.send_response(HTTPStatus.OK)
        self._send_cors_headers()
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache, no-transform")
        self.send_header("Connection", "keep-alive")
        self.send_header("Transfer-Encoding", "chunked")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()

        broker = self.app_server.sse_broker
        client_q = broker.subscribe()
        try:
            init_data = json.dumps(
                {"type": "connected", "payload": {"stats": self.app_server.manager.get_stats()}},
                ensure_ascii=False,
            )
            self._write_sse_chunk(f"event: update\ndata: {init_data}\n\n".encode("utf-8"))

            while True:
                try:
                    msg = client_q.get(timeout=15.0)
                except queue.Empty:
                    self._write_sse_chunk(b": heartbeat\n\n")
                    continue

                if msg is None:
                    self.wfile.write(b"0\r\n\r\n")
                    self.wfile.flush()
                    break

                event_type, payload = msg
                wire = json.dumps({"type": event_type, "payload": payload}, ensure_ascii=False)
                self._write_sse_chunk(f"event: update\ndata: {wire}\n\n".encode("utf-8"))
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            broker.unsubscribe(client_q)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    vault_dir: Path | str = DEFAULT_VAULT_DIR,
    frontend_dir: Path | str = DEFAULT_FRONTEND_DIR,
    db_path: Path | str | None = None,
    start_watcher: bool = True,
    watcher_interval: float = 1.0,
) -> EtymologyHTTPServer:
    """Instantiate an `EtymologyHTTPServer` ready for `serve_forever()`."""
    return EtymologyHTTPServer(
        server_address=(host, port),
        vault_dir=vault_dir,
        frontend_dir=frontend_dir,
        db_path=db_path,
        start_watcher=start_watcher,
        watcher_interval=watcher_interval,
    )


def main(argv: list[str] | None = None) -> None:
    default_host = os.environ.get("ETYMOLOGY_HOST", "127.0.0.1").strip() or "127.0.0.1"
    default_port = int(os.environ.get("ETYMOLOGY_PORT", "8765").strip() or "8765")
    default_vault = os.environ.get("ETYMOLOGY_VAULT_DIR", "").strip() or str(DEFAULT_VAULT_DIR)
    default_frontend = os.environ.get("ETYMOLOGY_FRONTEND_DIR", "").strip() or str(DEFAULT_FRONTEND_DIR)
    default_db = os.environ.get("ETYMOLOGY_DB_PATH", "").strip()
    default_interval = float(os.environ.get("ETYMOLOGY_WATCHER_INTERVAL", "1.0").strip() or "1.0")

    parser = argparse.ArgumentParser(description="Etymology Knowledge Graph HTTP + SSE Server")
    parser.add_argument("--host", default=default_host, help="Bind address (default: ETYMOLOGY_HOST or 127.0.0.1)")
    parser.add_argument("--port", type=int, default=default_port, help="Bind port (default: ETYMOLOGY_PORT or 8765)")
    parser.add_argument("--vault-dir", default=default_vault, help="Path to vault/ directory")
    parser.add_argument("--frontend-dir", default=default_frontend, help="Path to frontend/ directory")
    parser.add_argument("--db-path", default=default_db, help="Optional path to SQLite FTS5 cache file")
    parser.add_argument("--watcher-interval", type=float, default=default_interval, help="Vault poll interval (seconds)")
    parser.add_argument("--open-browser", action="store_true", help="Open Web UI in default browser on startup")
    parser.add_argument("--no-watcher", action="store_true", help="Disable background VaultFileWatcher")
    args = parser.parse_args(argv)

    server = create_server(
        host=args.host,
        port=args.port,
        vault_dir=Path(args.vault_dir),
        frontend_dir=Path(args.frontend_dir),
        db_path=Path(args.db_path) if args.db_path else None,
        start_watcher=not args.no_watcher,
        watcher_interval=args.watcher_interval,
    )
    actual_host, actual_port = server.server_address[:2]
    url = f"http://{actual_host}:{actual_port}"
    stats = server.manager.get_stats()
    print(
        f"[Etymology Graph Server v{get_app_version()}] Listening on {url} | "
        f"Vault: {server.vault_dir} ({stats['total_nodes']} nodes, {stats['total_edges']} edges)",
        flush=True,
    )

    if args.open_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()

    def _handle_sigterm(signum: int, _frame: Any) -> None:
        print(f"\n[Etymology Graph Server] Received signal {signum}, shutting down cleanly...", flush=True)
        threading.Thread(target=server.shutdown, daemon=True).start()

    try:
        signal.signal(signal.SIGTERM, _handle_sigterm)
    except (AttributeError, ValueError):
        pass

    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n[Etymology Graph Server] Shutting down...", flush=True)
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
