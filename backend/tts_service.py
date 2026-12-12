"""On-Demand Edge-TTS Neural Audio Synthesizer & Vault MP3 Cache (`backend/tts_service.py`).

Decoupled completely from `mcp_server/` and the AI Agent vocabulary pipeline so newly
added words cost 0 extra Agent tokens while delivering natural `en-US-AriaNeural` and
`en-GB-SoniaNeural` `.mp3` files cached inside `vault/assets/audio/` for instant replay
and offline Android APK portability.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
from pathlib import Path
import re
import threading
from typing import Any

VOICE_US = os.environ.get("ETYMOLOGY_VOICE_US", "en-US-AndrewNeural").strip() or "en-US-AndrewNeural"
VOICE_UK = os.environ.get("ETYMOLOGY_VOICE_UK", "en-GB-SoniaNeural").strip() or "en-GB-SoniaNeural"

_GLOBAL_LOCK = threading.Lock()
_PATH_LOCKS: dict[str, threading.Lock] = {}


def _get_path_lock(file_key: str) -> threading.Lock:
    with _GLOBAL_LOCK:
        lock = _PATH_LOCKS.get(file_key)
        if lock is None:
            lock = threading.Lock()
            _PATH_LOCKS[file_key] = lock
        return lock


def is_edge_tts_available() -> bool:
    """Return True if `edge_tts` is importable in the active Python environment."""
    try:
        import edge_tts  # noqa: F401

        return True
    except ImportError:
        return False


def clean_text_for_tts(raw_text: str, is_morpheme: bool = False) -> str:
    """Strip Markdown bold/italic/code, `[[id|label]]` wikilinks, and morpheme hyphens."""
    text = str(raw_text or "").strip()
    if not text:
        return ""

    # Convert [[node-id|label]] -> label
    text = re.sub(r"\[\[([^\]|]+)\|([^\]]+)\]\]", r"\2", text)

    # Convert bare [[node-id]] -> readable title without type prefix
    def _bare_wikilink(match: re.Match[str]) -> str:
        inner = match.group(1).strip()
        return re.sub(
            r"^(?:word|prefix|root|suffix|particle|phrasal_verb|collocation|idiom)-",
            "",
            inner,
        ).replace("-", " ")

    text = re.sub(r"\[\[([^\]]+)\]\]", _bare_wikilink, text)

    # Strip bold, italic, inline code, and leading list bullets
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"^\s*[-•]\s+", "", text)

    if is_morpheme:
        text = re.sub(r"^[-–—\s]+|[-–—\s]+$", "", text)

    return re.sub(r"\s+", " ", text).strip()


async def _run_edge_tts_save(text: str, voice: str, dest_path: Path) -> None:
    import edge_tts

    communicate = edge_tts.Communicate(text=text, voice=voice)
    await communicate.save(str(dest_path))


def synthesize_and_cache_tts(
    vault_dir: Path | str,
    node_id: str,
    text: str,
    accent: str = "us",
    kind: str = "example",
    is_morpheme: bool = False,
) -> dict[str, Any]:
    """Return cached `.mp3` in `vault/assets/audio/` or synthesize once via `edge-tts`.

    Naming conventions:
      - `kind == "example"`: `assets/audio/<node_id>-ex-<sha1_8chars>.mp3`
      - `kind == "word"`:    `assets/audio/<node_id>-<us|uk>.mp3`
    """
    norm_accent = "uk" if str(accent or "us").strip().lower() == "uk" else "us"
    norm_kind = "word" if str(kind or "example").strip().lower() == "word" else "example"
    voice = VOICE_UK if norm_accent == "uk" else VOICE_US

    cleaned = clean_text_for_tts(text, is_morpheme=is_morpheme)
    if not cleaned:
        raise ValueError("TTS text is empty after cleaning markdown formatting.")

    safe_nid = re.sub(r"[^a-zA-Z0-9_-]+", "-", str(node_id or "general").strip()).strip("-") or "general"
    vault_path = Path(vault_dir).resolve()
    audio_dir = vault_path / "assets" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    if norm_kind == "word":
        filename = f"{safe_nid}-{norm_accent}.mp3"
    else:
        hash_payload = cleaned if norm_accent == "us" else f"{norm_accent}:{cleaned}"
        sha1_8 = hashlib.sha1(hash_payload.encode("utf-8")).hexdigest()[:8]
        filename = f"{safe_nid}-ex-{sha1_8}.mp3"

    rel_audio_path = f"assets/audio/{filename}"
    out_file = audio_dir / filename
    url = f"/vault/{rel_audio_path}"

    file_lock = _get_path_lock(str(out_file).lower())
    with file_lock:
        if out_file.is_file() and out_file.stat().st_size > 500:
            return {
                "audio_path": rel_audio_path,
                "url": url,
                "cached": True,
                "voice": voice,
                "accent": norm_accent,
                "kind": norm_kind,
                "cleaned_text": cleaned,
            }

        if not is_edge_tts_available():
            raise RuntimeError(
                "edge-tts package is not installed in Python. Run: pip install -r requirements.txt"
            )

        tmp_file = audio_dir / f".{filename}.{threading.get_ident()}.tmp.mp3"
        try:
            asyncio.run(_run_edge_tts_save(cleaned, voice, tmp_file))
            if not tmp_file.is_file() or tmp_file.stat().st_size <= 500:
                raise RuntimeError("edge-tts produced an empty or invalid audio file.")
            os.replace(tmp_file, out_file)
        finally:
            if tmp_file.exists():
                try:
                    tmp_file.unlink()
                except OSError:
                    pass

    return {
        "audio_path": rel_audio_path,
        "url": url,
        "cached": False,
        "voice": voice,
        "accent": norm_accent,
        "kind": norm_kind,
        "cleaned_text": cleaned,
    }
