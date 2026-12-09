"""Open-source media fetcher and mnemonic spatial-metaphor SVG generator.

Zero extra pip dependencies beyond Python 3.13 stdlib + `requests` (with `urllib` fallback).
Always sends a descriptive User-Agent required by Wikimedia Commons, Openverse, and
Free Dictionary API.
"""

from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

try:
    import requests as _requests
except ImportError:  # pragma: no cover - fallback to stdlib urllib if needed
    _requests = None

USER_AGENT = (
    "EtymologyKnowledgeGraph/1.0 "
    "(Educational Etymology Vault; https://local.etymology.vault; python-requests)"
)

DEFAULT_HEADERS = {
    "User-Agent": USER_AGENT,
    "Accept": "application/json, */*;q=0.8",
}

ABSTRACT_MORPHEME_TYPES = {"prefix", "suffix", "particle"}

UNDESIRED_IMAGE_PATTERNS = (
    "commons-logo",
    "wikimedia-logo",
    "wiktionary-logo",
    "wikibooks-logo",
    "wikisource-logo",
    "wikiquote-logo",
    "question_book",
    "disambig",
    "text_document",
    "ambox_",
    "edit-clear",
    "folder_hexagonal",
    "crystal_clear",
    "nuvola_",
    "gnome-",
    "oojs_ui",
    "symbol_support",
    "symbol_oppose",
    "padlock",
    "red_x",
    "green_check",
)


def local_slugify_node_id(node_type: str, title: str) -> str:
    """Fallback node ID builder matching `backend.vault_parser.slugify_node_id`."""
    cleaned_type = re.sub(r"[^a-z0-9_]+", "", (node_type or "word").strip().lower())
    raw = (title or "").strip().lower()
    raw = raw.strip("-–— ")
    slug = re.sub(r"[^a-z0-9]+", "-", raw).strip("-")
    if not slug:
        slug = "item"
    prefix = f"{cleaned_type}-"
    if slug.startswith(prefix):
        return slug
    return f"{cleaned_type}-{slug}"


def _http_get_json(url: str, params: dict[str, Any] | None = None, timeout: float = 8.0) -> Any:
    """Perform an HTTP GET returning parsed JSON with a polite User-Agent."""
    if params:
        query_str = urllib.parse.urlencode(params)
        sep = "&" if "?" in url else "?"
        full_url = f"{url}{sep}{query_str}"
    else:
        full_url = url

    if _requests is not None:
        resp = _requests.get(full_url, headers=DEFAULT_HEADERS, timeout=(4.0, timeout))
        if resp.status_code != 200:
            return None
        return resp.json()

    req = urllib.request.Request(full_url, headers=DEFAULT_HEADERS, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            return None
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def _http_download_bytes(url: str, timeout: float = 10.0) -> tuple[bytes | None, str]:
    """Download binary content and return `(data_bytes, content_type)`."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "image/avif,image/webp,image/apng,image/svg+xml,image/*,audio/*,*/*;q=0.8",
    }
    try:
        if _requests is not None:
            resp = _requests.get(url, headers=headers, timeout=(4.0, timeout), allow_redirects=True)
            if resp.status_code != 200:
                return None, ""
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return resp.content, ctype

        req = urllib.request.Request(url, headers=headers, method="GET")
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                return None, ""
            ctype = (resp.headers.get("Content-Type") or "").split(";")[0].strip().lower()
            return resp.read(), ctype
    except Exception:
        return None, ""


def _detect_image_extension(data: bytes, content_type: str, url: str) -> str | None:
    """Validate image magic bytes and return canonical extension (`.jpg`, `.png`, `.webp`, `.svg`)."""
    if not data or len(data) <= 500:
        return None
    if content_type.startswith("text/html") or content_type.startswith("application/json"):
        return None

    head = data[:64]
    head_text = data[:512].lstrip().lower()
    if head_text.startswith(b"<!doctype html") or head_text.startswith(b"<html"):
        return None

    if head.startswith(b"\xff\xd8\xff"):
        return ".jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return ".png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return ".webp"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return ".gif"
    if b"<svg" in data[:2048].lower():
        return ".svg"

    # Fallback by content-type only if clearly image/*
    ctype_map = {
        "image/jpeg": ".jpg",
        "image/jpg": ".jpg",
        "image/png": ".png",
        "image/webp": ".webp",
        "image/svg+xml": ".svg",
        "image/gif": ".gif",
    }
    if content_type in ctype_map:
        return ctype_map[content_type]

    path_lower = urllib.parse.urlparse(url).path.lower()
    for ext in (".jpg", ".jpeg", ".png", ".webp", ".svg"):
        if path_lower.endswith(ext):
            return ".jpg" if ext == ".jpeg" else ext
    return None


def _detect_audio_extension(data: bytes, content_type: str, url: str) -> str | None:
    """Validate audio payload and return canonical extension (`.mp3`, `.ogg`, `.wav`)."""
    if not data or len(data) <= 250:
        return None
    if content_type.startswith("text/html"):
        return None
    head_text = data[:256].lstrip().lower()
    if head_text.startswith(b"<!doctype html") or head_text.startswith(b"<html"):
        return None

    if data[:4] == b"OggS":
        return ".ogg"
    if data[:3] == b"ID3" or (len(data) > 2 and data[0] == 0xFF and (data[1] & 0xE0) == 0xE0):
        return ".mp3"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return ".wav"

    path_lower = urllib.parse.urlparse(url).path.lower()
    if "ogg" in content_type or path_lower.endswith((".ogg", ".oga")):
        return ".ogg"
    if "mpeg" in content_type or "mp3" in content_type or path_lower.endswith(".mp3"):
        return ".mp3"
    if "wav" in content_type or path_lower.endswith(".wav"):
        return ".wav"
    return None


def _truncate_text(text: str, max_len: int = 58) -> str:
    clean = re.sub(r"\s+", " ", (text or "").strip())
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip() + "…"


def _classify_morpheme_motif(node_type: str, title: str, core_meaning: str) -> dict[str, Any]:
    """Select tailored high-contrast vector artwork, color palette, and keyword for a morpheme."""
    norm = re.sub(r"[^a-z]+", "", (title or "").lower())
    meaning_low = (core_meaning or "").lower()

    negation_hints = (
        "không",
        "phủ định",
        "trái ngược",
        "thiếu",
        "vô ",
        "bất ",
        "not",
        "without",
        "opposite",
        "lack",
        "non",
        "negat",
    )
    is_negation = any(h in meaning_low for h in negation_hints)

    # Palettes by node_type
    palettes = {
        "prefix": {
            "label": "PREFIX",
            "accent1": "#38BDF8",
            "accent2": "#34D399",
            "glow": "#0EA5E9",
            "badge_bg": "#0F2942",
        },
        "suffix": {
            "label": "SUFFIX",
            "accent1": "#C084FC",
            "accent2": "#F472B6",
            "glow": "#A855F7",
            "badge_bg": "#2B1644",
        },
        "particle": {
            "label": "PARTICLE",
            "accent1": "#FBBF24",
            "accent2": "#FB7185",
            "glow": "#F59E0B",
            "badge_bg": "#3B1F10",
        },
    }
    pal = dict(palettes.get(node_type, palettes["prefix"]))
    c1, c2 = pal["accent1"], pal["accent2"]

    # --- PREFIX MOTIFS ---
    if node_type == "prefix":
        if norm in {"pro", "pre", "fore", "ante", "prae"}:
            return {
                **pal,
                "keyword": "FORWARD • AHEAD",
                "art": f"""
                <!-- Rising horizon + bold forward trajectory -->
                <path d="M 130 275 Q 320 235 510 275" fill="none" stroke="{c1}" stroke-opacity="0.35" stroke-width="3" stroke-dasharray="8 8"/>
                <circle cx="435" cy="185" r="56" fill="url(#accentGrad)" opacity="0.22"/>
                <path d="M 380 235 A 62 62 0 0 1 490 235" fill="none" stroke="{c2}" stroke-width="4" stroke-linecap="round"/>
                <line x1="435" y1="142" x2="435" y2="120" stroke="{c2}" stroke-width="4" stroke-linecap="round"/>
                <line x1="482" y1="162" x2="498" y2="146" stroke="{c2}" stroke-width="4" stroke-linecap="round"/>
                <line x1="388" y1="162" x2="372" y2="146" stroke="{c2}" stroke-width="4" stroke-linecap="round"/>
                <circle cx="170" cy="235" r="14" fill="{c1}"/>
                <path d="M 188 235 L 435 235" fill="none" stroke="url(#accentGrad)" stroke-width="14" stroke-linecap="round"/>
                <path d="M 402 198 L 452 235 L 402 272" fill="none" stroke="{c2}" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }

        if norm in {"re", "retro"}:
            return {
                **pal,
                "keyword": "BACK • AGAIN",
                "art": f"""
                <!-- Dynamic return cycle loop -->
                <circle cx="320" cy="225" r="78" fill="none" stroke="{c1}" stroke-opacity="0.18" stroke-width="16"/>
                <path d="M 255 182 A 78 78 0 1 1 252 268" fill="none" stroke="url(#accentGrad)" stroke-width="14" stroke-linecap="round"/>
                <path d="M 244 226 L 246 276 L 296 268" fill="none" stroke="{c2}" stroke-width="13" stroke-linecap="round" stroke-linejoin="round"/>
                <circle cx="320" cy="225" r="16" fill="{c1}" opacity="0.85"/>
                """,
            }

        if norm in {"per", "trans", "dia"}:
            return {
                **pal,
                "keyword": "THROUGH • THOROUGHLY",
                "art": f"""
                <!-- Translucent barrier block pierced cleanly all the way through -->
                <rect x="265" y="140" width="110" height="170" rx="18" fill="{c1}" fill-opacity="0.16" stroke="{c1}" stroke-width="3.5"/>
                <line x1="295" y1="140" x2="295" y2="310" stroke="{c1}" stroke-opacity="0.25" stroke-width="2" stroke-dasharray="6 6"/>
                <line x1="345" y1="140" x2="345" y2="310" stroke="{c1}" stroke-opacity="0.25" stroke-width="2" stroke-dasharray="6 6"/>
                <path d="M 145 225 L 265 225" stroke="{c1}" stroke-width="13" stroke-linecap="round"/>
                <path d="M 265 225 L 375 225" stroke="#FFFFFF" stroke-width="11" stroke-dasharray="12 10" stroke-linecap="round"/>
                <path d="M 375 225 L 485 225" stroke="{c2}" stroke-width="13" stroke-linecap="round"/>
                <path d="M 452 190 L 498 225 L 452 260" fill="none" stroke="{c2}" stroke-width="13" stroke-linecap="round" stroke-linejoin="round"/>
                <circle cx="375" cy="225" r="10" fill="#FFFFFF"/>
                """,
            }

        if norm in {"un", "non", "dis", "mis", "anti", "contra", "counter"} or (
            norm in {"in", "im", "il", "ir", "a", "an"} and is_negation
        ):
            return {
                **pal,
                "accent1": "#F87171",
                "accent2": "#FBBF24",
                "keyword": "NOT • NEGATION",
                "art": """
                <!-- High-contrast negation shield + glowing cross slash -->
                <path d="M 320 128 L 415 162 L 415 232 C 415 282 372 318 320 335 C 268 318 225 282 225 232 L 225 162 Z"
                      fill="#EF4444" fill-opacity="0.16" stroke="#F87171" stroke-width="4"/>
                <line x1="278" y1="192" x2="362" y2="276" stroke="#FCA5A5" stroke-width="14" stroke-linecap="round"/>
                <line x1="362" y1="192" x2="278" y2="276" stroke="#FBBF24" stroke-width="14" stroke-linecap="round"/>
                """,
            }

        if norm in {"in", "im", "il", "ir", "intro", "intra", "en", "em"}:
            return {
                **pal,
                "keyword": "INTO • INSIDE",
                "art": f"""
                <!-- Open container portal with arrow entering inward -->
                <path d="M 290 148 L 455 148 L 455 302 L 290 302" fill="none" stroke="{c1}" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
                <rect x="305" y="162" width="136" height="126" rx="12" fill="{c1}" fill-opacity="0.14"/>
                <path d="M 160 225 L 368 225" stroke="url(#accentGrad)" stroke-width="14" stroke-linecap="round"/>
                <path d="M 334 190 L 380 225 L 334 260" fill="none" stroke="{c2}" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
                <circle cx="406" cy="225" r="12" fill="{c2}"/>
                """,
            }

        if norm in {"ex", "e", "ef", "ec", "out"}:
            return {
                **pal,
                "keyword": "OUT OF • FORTH",
                "art": f"""
                <!-- Container on left with dynamic burst emerging outward -->
                <path d="M 330 152 L 180 152 L 180 298 L 330 298" fill="none" stroke="{c1}" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
                <circle cx="245" cy="225" r="14" fill="{c1}" opacity="0.6"/>
                <path d="M 255 225 L 475 225" stroke="url(#accentGrad)" stroke-width="14" stroke-linecap="round"/>
                <path d="M 438 188 L 488 225 L 438 262" fill="none" stroke="{c2}" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
                <line x1="372" y1="175" x2="405" y2="152" stroke="{c2}" stroke-width="5" stroke-linecap="round"/>
                <line x1="372" y1="275" x2="405" y2="298" stroke="{c2}" stroke-width="5" stroke-linecap="round"/>
                """,
            }

        if norm in {"se", "ab", "abs", "apo"}:
            return {
                **pal,
                "keyword": "APART • AWAY",
                "art": f"""
                <!-- Diverging / separating paths from a shared origin -->
                <circle cx="170" cy="225" r="16" fill="{c1}"/>
                <path d="M 186 225 C 265 225 295 170 455 162" fill="none" stroke="{c1}" stroke-width="12" stroke-linecap="round"/>
                <path d="M 424 134 L 466 162 L 426 192" fill="none" stroke="{c1}" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/>
                <path d="M 186 225 C 265 225 295 280 455 288" fill="none" stroke="{c2}" stroke-width="12" stroke-linecap="round"/>
                <path d="M 426 258 L 466 288 L 424 316" fill="none" stroke="{c2}" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }

        if norm in {"de", "sub", "suc", "suf", "sup", "under", "cata", "infra"}:
            return {
                **pal,
                "keyword": "DOWN • BENEATH",
                "art": f"""
                <!-- Stepped descent + downward vector -->
                <path d="M 170 158 L 255 158 L 255 218 L 340 218 L 340 278 L 430 278" fill="none" stroke="{c1}" stroke-opacity="0.45" stroke-width="6" stroke-linecap="round" stroke-linejoin="round"/>
                <path d="M 235 142 L 405 282" stroke="url(#accentGrad)" stroke-width="13" stroke-linecap="round"/>
                <path d="M 358 288 L 414 290 L 402 236" fill="none" stroke="{c2}" stroke-width="13" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }

        if norm in {"con", "com", "co", "col", "cor", "syn", "sym"}:
            return {
                **pal,
                "keyword": "TOGETHER • WITH",
                "art": f"""
                <!-- Three vectors converging into a unified glowing nexus -->
                <circle cx="420" cy="225" r="36" fill="{c2}" fill-opacity="0.22" stroke="{c2}" stroke-width="6"/>
                <circle cx="420" cy="225" r="14" fill="#FFFFFF"/>
                <path d="M 165 155 L 372 208" stroke="{c1}" stroke-width="10" stroke-linecap="round"/>
                <path d="M 165 225 L 368 225" stroke="url(#accentGrad)" stroke-width="10" stroke-linecap="round"/>
                <path d="M 165 295 L 372 242" stroke="{c2}" stroke-width="10" stroke-linecap="round"/>
                """,
            }

        if norm in {"ad", "ac", "af", "ag", "al", "an", "ap", "ar", "as", "at"}:
            return {
                **pal,
                "keyword": "TOWARD • NEAR",
                "art": f"""
                <!-- Vector approaching and docking onto target ring -->
                <circle cx="445" cy="225" r="42" fill="none" stroke="{c2}" stroke-width="6"/>
                <circle cx="445" cy="225" r="16" fill="{c2}"/>
                <path d="M 155 225 L 385 225" stroke="url(#accentGrad)" stroke-width="14" stroke-linecap="round"/>
                <path d="M 350 190 L 395 225 L 350 260" fill="none" stroke="{c1}" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }

        if norm in {"inter"}:
            return {
                **pal,
                "keyword": "BETWEEN • AMONG",
                "art": f"""
                <circle cx="195" cy="225" r="46" fill="{c1}" fill-opacity="0.2" stroke="{c1}" stroke-width="6"/>
                <circle cx="445" cy="225" r="46" fill="{c2}" fill-opacity="0.2" stroke="{c2}" stroke-width="6"/>
                <path d="M 255 225 L 385 225" stroke="url(#accentGrad)" stroke-width="12" stroke-linecap="round"/>
                <path d="M 280 200 L 250 225 L 280 250" fill="none" stroke="{c1}" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>
                <path d="M 360 200 L 390 225 L 360 250" fill="none" stroke="{c2}" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }

        if norm in {"super", "sur", "supra", "over", "hyper", "ultra"}:
            return {
                **pal,
                "keyword": "ABOVE • BEYOND",
                "art": f"""
                <line x1="160" y1="275" x2="480" y2="275" stroke="{c1}" stroke-opacity="0.45" stroke-width="6" stroke-linecap="round"/>
                <path d="M 190 245 Q 320 115 450 205" fill="none" stroke="url(#accentGrad)" stroke-width="13" stroke-linecap="round"/>
                <path d="M 414 214 L 458 210 L 442 168" fill="none" stroke="{c2}" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }

    # --- PARTICLE MOTIFS ---
    if node_type == "particle":
        if norm in {"up", "upward", "upwards"}:
            return {
                **pal,
                "keyword": "ASCEND • COMPLETE",
                "art": f"""
                <line x1="200" y1="305" x2="440" y2="305" stroke="{c1}" stroke-opacity="0.4" stroke-width="6" stroke-linecap="round"/>
                <path d="M 320 290 L 320 145" stroke="url(#accentGrad)" stroke-width="15" stroke-linecap="round"/>
                <path d="M 278 185 L 320 135 L 362 185" fill="none" stroke="{c1}" stroke-width="15" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }
        if norm in {"down", "downward"}:
            return {
                **pal,
                "keyword": "DESCEND • GROUND",
                "art": f"""
                <line x1="200" y1="305" x2="440" y2="305" stroke="{c2}" stroke-opacity="0.45" stroke-width="6" stroke-linecap="round"/>
                <path d="M 320 140 L 320 282" stroke="url(#accentGrad)" stroke-width="15" stroke-linecap="round"/>
                <path d="M 278 242 L 320 292 L 362 242" fill="none" stroke="{c2}" stroke-width="15" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }
        if norm in {"off", "away"}:
            return {
                **pal,
                "keyword": "DETACH • SEPARATE",
                "art": f"""
                <rect x="165" y="255" width="135" height="32" rx="10" fill="{c1}" fill-opacity="0.28" stroke="{c1}" stroke-width="4"/>
                <circle cx="232" cy="238" r="13" fill="{c1}" opacity="0.45"/>
                <path d="M 245 232 Q 335 135 455 170" fill="none" stroke="url(#accentGrad)" stroke-width="13" stroke-linecap="round"/>
                <path d="M 422 140 L 465 173 L 418 196" fill="none" stroke="{c2}" stroke-width="13" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }
        if norm in {"out", "outside"}:
            return {
                **pal,
                "keyword": "OUTWARD • EMERGE",
                "art": f"""
                <circle cx="255" cy="225" r="64" fill="none" stroke="{c1}" stroke-width="5" stroke-dasharray="12 8"/>
                <circle cx="255" cy="225" r="14" fill="{c1}"/>
                <path d="M 268 225 L 470 225" stroke="url(#accentGrad)" stroke-width="14" stroke-linecap="round"/>
                <path d="M 432 188 L 482 225 L 432 262" fill="none" stroke="{c2}" stroke-width="14" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }
        if norm in {"at"}:
            return {
                **pal,
                "keyword": "FOCAL POINT • TARGET",
                "art": f"""
                <circle cx="320" cy="225" r="68" fill="none" stroke="{c1}" stroke-opacity="0.45" stroke-width="4"/>
                <circle cx="320" cy="225" r="38" fill="{c2}" fill-opacity="0.2" stroke="{c1}" stroke-width="5"/>
                <circle cx="320" cy="225" r="14" fill="#FFFFFF"/>
                <line x1="320" y1="135" x2="320" y2="170" stroke="{c1}" stroke-width="5" stroke-linecap="round"/>
                <line x1="320" y1="280" x2="320" y2="315" stroke="{c1}" stroke-width="5" stroke-linecap="round"/>
                <line x1="230" y1="225" x2="265" y2="225" stroke="{c1}" stroke-width="5" stroke-linecap="round"/>
                <line x1="375" y1="225" x2="410" y2="225" stroke="{c1}" stroke-width="5" stroke-linecap="round"/>
                """,
            }
        if norm in {"of", "from"}:
            return {
                **pal,
                "keyword": "ORIGIN • BELONGING",
                "art": f"""
                <circle cx="235" cy="225" r="58" fill="{c1}" fill-opacity="0.2" stroke="{c1}" stroke-width="6"/>
                <path d="M 295 225 L 405 225" stroke="url(#accentGrad)" stroke-width="10" stroke-dasharray="10 8" stroke-linecap="round"/>
                <circle cx="435" cy="225" r="26" fill="{c2}" fill-opacity="0.35" stroke="{c2}" stroke-width="6"/>
                """,
            }
        if norm in {"on", "upon"}:
            return {
                **pal,
                "keyword": "CONTACT • SURFACE",
                "art": f"""
                <rect x="190" y="255" width="260" height="30" rx="12" fill="{c1}" fill-opacity="0.25" stroke="{c1}" stroke-width="5"/>
                <circle cx="320" cy="206" r="44" fill="url(#accentGrad)" opacity="0.88"/>
                """,
            }
        if norm in {"over", "across"}:
            return {
                **pal,
                "keyword": "ARC OVER • ACROSS",
                "art": f"""
                <rect x="285" y="220" width="70" height="75" rx="12" fill="{c1}" fill-opacity="0.25" stroke="{c1}" stroke-width="4"/>
                <path d="M 175 265 Q 320 110 465 255" fill="none" stroke="url(#accentGrad)" stroke-width="13" stroke-linecap="round"/>
                <path d="M 432 258 L 472 262 L 462 222" fill="none" stroke="{c2}" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }

    # --- SUFFIX MOTIFS ---
    if node_type == "suffix":
        if norm in {"ity", "ty", "ness", "ance", "ence", "acy", "tude", "dom", "hood", "ship"}:
            return {
                **pal,
                "keyword": "STATE • ESSENCE",
                "art": f"""
                <!-- Faceted luminous essence crystal -->
                <polygon points="320,130 395,195 365,295 275,295 245,195"
                         fill="url(#accentGrad)" fill-opacity="0.28" stroke="{c1}" stroke-width="5" stroke-linejoin="round"/>
                <polyline points="245,195 320,218 395,195" fill="none" stroke="{c2}" stroke-width="3.5"/>
                <line x1="320" y1="130" x2="320" y2="295" stroke="#FFFFFF" stroke-opacity="0.55" stroke-width="3"/>
                <ellipse cx="320" cy="316" rx="75" ry="10" fill="{c1}" opacity="0.28"/>
                """,
            }
        if norm in {"est", "most"}:
            return {
                **pal,
                "keyword": "SUPERLATIVE • PEAK",
                "art": f"""
                <!-- 3-tier championship podium with star at the summit -->
                <rect x="195" y="235" width="72" height="70" rx="8" fill="{c1}" fill-opacity="0.28" stroke="{c1}" stroke-width="4"/>
                <rect x="284" y="175" width="72" height="130" rx="8" fill="url(#accentGrad)" fill-opacity="0.55" stroke="#FFFFFF" stroke-width="4"/>
                <rect x="373" y="255" width="72" height="50" rx="8" fill="{c2}" fill-opacity="0.28" stroke="{c2}" stroke-width="4"/>
                <polygon points="320,124 328,144 350,146 333,160 338,181 320,169 302,181 307,160 290,146 312,144"
                         fill="#FBBF24"/>
                """,
            }
        if norm in {"ior", "er", "more"} and ("hơn" in meaning_low or "so sánh" in meaning_low or norm == "ior"):
            return {
                **pal,
                "keyword": "COMPARATIVE • DEGREE",
                "art": f"""
                <!-- Comparative bars with ascending delta arrow -->
                <rect x="215" y="232" width="74" height="74" rx="10" fill="{c1}" fill-opacity="0.3" stroke="{c1}" stroke-width="4"/>
                <rect x="345" y="162" width="74" height="144" rx="10" fill="url(#accentGrad)" fill-opacity="0.55" stroke="{c2}" stroke-width="4"/>
                <path d="M 250 205 L 365 142" stroke="#FBBF24" stroke-width="8" stroke-linecap="round"/>
                <path d="M 338 136 L 372 138 L 356 168" fill="none" stroke="#FBBF24" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }
        if norm in {"ly", "ward", "wards", "wise"}:
            return {
                **pal,
                "keyword": "MANNER • MOTION",
                "art": f"""
                <!-- Smooth rhythmic wave arrow -->
                <path d="M 155 235 C 215 165, 275 305, 335 225 C 385 160, 425 225, 475 210"
                      fill="none" stroke="url(#accentGrad)" stroke-width="13" stroke-linecap="round"/>
                <path d="M 442 186 L 486 208 L 454 244" fill="none" stroke="{c2}" stroke-width="12" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }
        if norm in {"less"}:
            return {
                **pal,
                "keyword": "WITHOUT • EMPTY",
                "art": f"""
                <!-- Hollow dashed void circle -->
                <circle cx="320" cy="225" r="72" fill="none" stroke="{c1}" stroke-width="7" stroke-dasharray="14 12"/>
                <circle cx="320" cy="225" r="32" fill="none" stroke="{c2}" stroke-opacity="0.45" stroke-width="3" stroke-dasharray="6 8"/>
                <line x1="268" y1="277" x2="372" y2="173" stroke="{c2}" stroke-width="7" stroke-linecap="round"/>
                """,
            }
        if norm in {"ful", "ous", "ious", "ose"}:
            return {
                **pal,
                "keyword": "FULL OF • ABUNDANT",
                "art": f"""
                <circle cx="320" cy="225" r="68" fill="url(#accentGrad)" fill-opacity="0.35" stroke="{c1}" stroke-width="6"/>
                <circle cx="298" cy="212" r="14" fill="#FFFFFF" opacity="0.9"/>
                <circle cx="342" cy="204" r="11" fill="#FBBF24" opacity="0.95"/>
                <circle cx="322" cy="246" r="16" fill="{c2}" opacity="0.95"/>
                """,
            }
        if norm in {"tion", "sion", "ment", "ure", "ing"}:
            return {
                **pal,
                "keyword": "ACTION • PROCESS",
                "art": f"""
                <circle cx="320" cy="225" r="62" fill="none" stroke="url(#accentGrad)" stroke-width="12" stroke-dasharray="32 14"/>
                <circle cx="320" cy="225" r="24" fill="{c1}" fill-opacity="0.4" stroke="#FFFFFF" stroke-width="4"/>
                <path d="M 374 176 L 392 204 L 360 202" fill="none" stroke="{c2}" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>
                """,
            }
        if norm in {"ent", "ant", "ive", "ual", "al", "ic", "ical", "ary", "ory", "able", "ible"}:
            return {
                **pal,
                "keyword": "QUALITY • RELATING TO",
                "art": f"""
                <!-- Radiant aura rings around a core node -->
                <circle cx="320" cy="225" r="78" fill="none" stroke="{c1}" stroke-opacity="0.35" stroke-width="4" stroke-dasharray="10 8"/>
                <circle cx="320" cy="225" r="52" fill="{c2}" fill-opacity="0.2" stroke="{c2}" stroke-width="5"/>
                <circle cx="320" cy="225" r="24" fill="url(#accentGrad)"/>
                """,
            }

    # --- GENERIC MORPHEME CONNECTOR FALLBACK ---
    if node_type == "prefix":
        keyword = "PREFIX • MODIFIER"
        art = f"""
        <rect x="175" y="180" width="120" height="90" rx="18" fill="url(#accentGrad)" opacity="0.85"/>
        <path d="M 295 225 L 365 225" stroke="#FFFFFF" stroke-width="10" stroke-linecap="round"/>
        <rect x="365" y="180" width="110" height="90" rx="18" fill="none" stroke="{c1}" stroke-width="5" stroke-dasharray="10 8"/>
        """
    elif node_type == "suffix":
        keyword = "SUFFIX • INFLECTION"
        art = f"""
        <rect x="165" y="180" width="110" height="90" rx="18" fill="none" stroke="{c1}" stroke-width="5" stroke-dasharray="10 8"/>
        <path d="M 275 225 L 345 225" stroke="#FFFFFF" stroke-width="10" stroke-linecap="round"/>
        <rect x="345" y="180" width="120" height="90" rx="18" fill="url(#accentGrad)" opacity="0.85"/>
        """
    else:
        keyword = "SPATIAL PARTICLE"
        art = f"""
        <circle cx="235" cy="225" r="34" fill="{c1}" fill-opacity="0.28" stroke="{c1}" stroke-width="5"/>
        <path d="M 275 225 Q 325 165 385 215" fill="none" stroke="url(#accentGrad)" stroke-width="11" stroke-linecap="round"/>
        <circle cx="410" cy="225" r="22" fill="{c2}"/>
        """

    return {**pal, "keyword": keyword, "art": art}


def generate_spatial_metaphor_svg(
    vault_dir: Path | str,
    node_id: str,
    node_type: str,
    title: str,
    core_meaning: str = "",
) -> str:
    """Generate a high-contrast modern mnemonic vector diagram SVG for abstract morphemes.

    Writes `vault/assets/images/<node_id>.svg` and returns relative path `assets/images/<node_id>.svg`.
    """
    vault_path = Path(vault_dir)
    images_dir = vault_path / "assets" / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    safe_id = (node_id or "").strip() or local_slugify_node_id(node_type, title)
    motif = _classify_morpheme_motif(node_type, title, core_meaning)

    esc_title = html.escape((title or safe_id).strip())
    esc_meaning = html.escape(_truncate_text(core_meaning or motif["keyword"], 56))
    esc_label = html.escape(motif["label"])
    esc_keyword = html.escape(motif["keyword"])
    c1 = motif["accent1"]
    c2 = motif["accent2"]
    badge_bg = motif["badge_bg"]

    svg_content = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480" width="640" height="480" role="img" aria-label="{esc_title}">
  <defs>
    <linearGradient id="bgGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#090F1D"/>
      <stop offset="55%" stop-color="#111C33"/>
      <stop offset="100%" stop-color="#0B1324"/>
    </linearGradient>
    <linearGradient id="accentGrad" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{c1}"/>
      <stop offset="100%" stop-color="{c2}"/>
    </linearGradient>
    <radialGradient id="centerGlow" cx="50%" cy="47%" r="42%">
      <stop offset="0%" stop-color="{c1}" stop-opacity="0.22"/>
      <stop offset="100%" stop-color="{c1}" stop-opacity="0"/>
    </radialGradient>
  </defs>

  <!-- Canvas background -->
  <rect width="640" height="480" rx="28" fill="url(#bgGrad)"/>
  <rect x="12" y="12" width="616" height="456" rx="22" fill="none" stroke="{c1}" stroke-opacity="0.24" stroke-width="2"/>
  <circle cx="320" cy="225" r="185" fill="url(#centerGlow)"/>

  <!-- Subtle coordinate grid lines -->
  <line x1="90" y1="225" x2="550" y2="225" stroke="#94A3B8" stroke-opacity="0.10" stroke-width="1.5"/>
  <line x1="320" y1="95" x2="320" y2="345" stroke="#94A3B8" stroke-opacity="0.10" stroke-width="1.5"/>

  <!-- Top badges -->
  <rect x="36" y="34" width="128" height="36" rx="18" fill="{badge_bg}" stroke="{c1}" stroke-opacity="0.6" stroke-width="1.5"/>
  <text x="100" y="57" text-anchor="middle" fill="{c1}" font-family="Segoe UI, Inter, system-ui, sans-serif" font-size="14" font-weight="700" letter-spacing="1.5">{esc_label}</text>

  <rect x="364" y="34" width="240" height="36" rx="18" fill="#0F172A" stroke="#334155" stroke-width="1.5"/>
  <text x="484" y="57" text-anchor="middle" fill="#CBD5E1" font-family="Segoe UI, Inter, system-ui, sans-serif" font-size="13" font-weight="600" letter-spacing="1">{esc_keyword}</text>

  <!-- Tailored Spatial / Semantic Vector Illustration -->
  <g>
    {motif["art"]}
  </g>

  <!-- Morpheme Title Pill & Core Meaning -->
  <rect x="170" y="352" width="300" height="56" rx="28" fill="#0F172A" stroke="url(#accentGrad)" stroke-width="2.5"/>
  <text x="320" y="389" text-anchor="middle" fill="#F8FAFC" font-family="Segoe UI, Inter, system-ui, sans-serif" font-size="30" font-weight="800">{esc_title}</text>

  <text x="320" y="438" text-anchor="middle" fill="#94A3B8" font-family="Segoe UI, Inter, system-ui, sans-serif" font-size="16" font-weight="500">{esc_meaning}</text>
</svg>
"""
    out_path = images_dir / f"{safe_id}.svg"
    out_path.write_text(svg_content, encoding="utf-8")
    return f"assets/images/{safe_id}.svg"


def generate_placeholder_card_svg(
    vault_dir: Path | str,
    node_id: str,
    node_type: str,
    title: str,
    core_meaning: str = "",
) -> str:
    """Create a clean dark-themed visual card SVG placeholder until AI image fallback runs."""
    vault_path = Path(vault_dir)
    images_dir = vault_path / "assets" / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    safe_id = (node_id or "").strip() or local_slugify_node_id(node_type, title)
    type_colors = {
        "root": ("#F59E0B", "#EF4444", "ETYMOLOGY ROOT"),
        "word": ("#38BDF8", "#6366F1", "VOCABULARY WORD"),
        "phrasal_verb": ("#10B981", "#06B6D4", "PHRASAL VERB"),
        "collocation": ("#EC4899", "#8B5CF6", "COLLOCATION"),
        "idiom": ("#F97316", "#EC4899", "IDIOM"),
    }
    c1, c2, badge = type_colors.get(node_type, ("#38BDF8", "#818CF8", (node_type or "NODE").upper()))
    esc_title = html.escape(_truncate_text(title or safe_id, 26))
    esc_meaning = html.escape(_truncate_text(core_meaning or "Visual mnemonic anchor", 56))

    svg = f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 480" width="640" height="480" role="img" aria-label="{esc_title}">
  <defs>
    <linearGradient id="bg" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="#0B1120"/>
      <stop offset="100%" stop-color="#1E1B4B"/>
    </linearGradient>
    <linearGradient id="ring" x1="0%" y1="0%" x2="100%" y2="100%">
      <stop offset="0%" stop-color="{c1}"/>
      <stop offset="100%" stop-color="{c2}"/>
    </linearGradient>
  </defs>
  <rect width="640" height="480" rx="28" fill="url(#bg)"/>
  <rect x="14" y="14" width="612" height="452" rx="22" fill="none" stroke="url(#ring)" stroke-opacity="0.35" stroke-width="2"/>
  <circle cx="320" cy="200" r="76" fill="{c1}" fill-opacity="0.14" stroke="url(#ring)" stroke-width="5"/>
  <circle cx="290" cy="185" r="10" fill="{c1}"/>
  <circle cx="352" cy="175" r="10" fill="{c2}"/>
  <circle cx="324" cy="228" r="12" fill="#F8FAFC"/>
  <line x1="290" y1="185" x2="352" y2="175" stroke="{c1}" stroke-width="3"/>
  <line x1="352" y1="175" x2="324" y2="228" stroke="{c2}" stroke-width="3"/>
  <line x1="324" y1="228" x2="290" y2="185" stroke="#94A3B8" stroke-width="3"/>
  <text x="320" y="64" text-anchor="middle" fill="{c1}" font-family="Segoe UI, Inter, system-ui, sans-serif" font-size="14" font-weight="700" letter-spacing="2">{html.escape(badge)}</text>
  <text x="320" y="346" text-anchor="middle" fill="#F8FAFC" font-family="Segoe UI, Inter, system-ui, sans-serif" font-size="34" font-weight="800">{esc_title}</text>
  <text x="320" y="396" text-anchor="middle" fill="#CBD5E1" font-family="Segoe UI, Inter, system-ui, sans-serif" font-size="17" font-weight="500">{esc_meaning}</text>
</svg>
"""
    out_path = images_dir / f"{safe_id}.svg"
    out_path.write_text(svg, encoding="utf-8")
    return f"assets/images/{safe_id}.svg"


def _is_undesired_image_name(name_or_url: str) -> bool:
    low = (name_or_url or "").lower()
    if low.endswith((".pdf", ".djvu", ".tif", ".tiff", ".ogg", ".ogv", ".webm", ".mp3", ".wav", ".stl")):
        return True
    return any(pat in low for pat in UNDESIRED_IMAGE_PATTERNS)


def _search_wikimedia_candidates(query: str) -> list[dict[str, str]]:
    """Query Wikimedia Commons API for compact 640px thumbnails."""
    candidates: list[dict[str, str]] = []
    api_url = "https://commons.wikimedia.org/w/api.php"
    search_variants = [f"{query} filetype:bitmap|drawing", query]

    for gsr in search_variants:
        if candidates:
            break
        try:
            data = _http_get_json(
                api_url,
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrnamespace": 6,
                    "gsrsearch": gsr,
                    "gsrlimit": 6,
                    "prop": "imageinfo",
                    "iiprop": "url|mime|extmetadata",
                    "iiurlwidth": 640,
                    "format": "json",
                },
            )
        except Exception:
            data = None

        if not isinstance(data, dict):
            continue
        pages = data.get("query", {}).get("pages", {})
        if not isinstance(pages, dict):
            continue

        sorted_pages = sorted(pages.values(), key=lambda p: p.get("index", 999))
        for page in sorted_pages:
            page_title = str(page.get("title") or "")
            if _is_undesired_image_name(page_title):
                continue
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            mime = str(info.get("mime") or "").lower()
            if not mime.startswith("image/") or "tiff" in mime:
                continue
            img_url = str(info.get("thumburl") or info.get("url") or "")
            if not img_url or _is_undesired_image_name(img_url):
                continue
            extmeta = info.get("extmetadata") or {}
            license_short = (
                (extmeta.get("LicenseShortName") or {}).get("value")
                if isinstance(extmeta, dict)
                else ""
            ) or "Wikimedia Commons"
            candidates.append(
                {
                    "url": img_url,
                    "source": "wikimedia",
                    "title": page_title,
                    "license": str(license_short),
                }
            )
    return candidates


def _search_openverse_candidates(query: str) -> list[dict[str, str]]:
    """Query Openverse API for open-license images."""
    candidates: list[dict[str, str]] = []
    try:
        data = _http_get_json(
            "https://api.openverse.org/v1/images/",
            params={"q": query, "page_size": 5},
        )
    except Exception:
        data = None

    if not isinstance(data, dict):
        return candidates

    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        thumb = str(item.get("thumbnail") or "")
        orig = str(item.get("url") or "")
        title = str(item.get("title") or "")
        lic = str(item.get("license") or "openverse")
        for chosen in (orig, thumb):
            if chosen and not _is_undesired_image_name(chosen):
                candidates.append(
                    {
                        "url": chosen,
                        "source": "openverse",
                        "title": title,
                        "license": lic,
                    }
                )
    return candidates


def fetch_open_image(
    vault_dir: Path | str,
    node_id: str,
    node_type: str,
    title: str,
    search_query: str = "",
    core_meaning: str = "",
    prefer_photo: bool = False,
    create_placeholder: bool = False,
) -> dict[str, Any]:
    """Fetch or generate a local visual anchor image for a graph node.

    - For `prefix`, `suffix`, `particle` (when `prefer_photo=False`), generates a rich
      tailored spatial-metaphor SVG diagram immediately.
    - For `root`, `word`, `phrasal_verb`, `collocation`, `idiom` (or `prefer_photo=True`),
      searches Openverse & Wikimedia Commons, downloads the best match to
      `vault/assets/images/<node_id>.<ext>`, verifies size > 500 bytes, and falls back
      to signaling `needs_ai_image_fallback=True` if no match is available.
    """
    vault_path = Path(vault_dir)
    images_dir = vault_path / "assets" / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    safe_id = (node_id or "").strip() or local_slugify_node_id(node_type, title)
    norm_type = (node_type or "word").strip().lower()

    if norm_type in ABSTRACT_MORPHEME_TYPES and not prefer_photo:
        rel_svg = generate_spatial_metaphor_svg(
            vault_dir=vault_path,
            node_id=safe_id,
            node_type=norm_type,
            title=title,
            core_meaning=core_meaning,
        )
        return {
            "success": True,
            "image_path": rel_svg,
            "source": "spatial_svg",
            "needs_ai_image_fallback": False,
            "license": "CC0-Self-Generated-SVG",
        }

    effective_query = (search_query or "").strip() or re.sub(r"^[-–]+|[-–]+$", "", (title or "").strip())
    if not effective_query:
        effective_query = safe_id

    # Query Openverse and Wikimedia Commons
    candidates: list[dict[str, str]] = []
    candidates.extend(_search_openverse_candidates(effective_query))
    candidates.extend(_search_wikimedia_candidates(effective_query))

    # If search_query had multiple words and nothing matched, try title alone as backup
    clean_title = re.sub(r"^[-–]+|[-–]+$", "", (title or "").strip())
    if not candidates and clean_title and clean_title.lower() != effective_query.lower():
        candidates.extend(_search_wikimedia_candidates(clean_title))
        candidates.extend(_search_openverse_candidates(clean_title))

    for cand in candidates:
        raw_bytes, ctype = _http_download_bytes(cand["url"])
        if not raw_bytes:
            continue
        ext = _detect_image_extension(raw_bytes, ctype, cand["url"])
        if not ext:
            continue

        # Remove any stale placeholder SVG if we just downloaded a real raster image
        if ext != ".svg":
            stale_svg = images_dir / f"{safe_id}.svg"
            if stale_svg.exists():
                try:
                    stale_svg.unlink()
                except OSError:
                    pass

        out_file = images_dir / f"{safe_id}{ext}"
        out_file.write_bytes(raw_bytes)
        if out_file.stat().st_size > 500:
            return {
                "success": True,
                "image_path": f"assets/images/{safe_id}{ext}",
                "source": cand["source"],
                "needs_ai_image_fallback": False,
                "license": cand.get("license", ""),
            }

    placeholder_path = ""
    if create_placeholder:
        placeholder_path = generate_placeholder_card_svg(
            vault_dir=vault_path,
            node_id=safe_id,
            node_type=norm_type,
            title=title,
            core_meaning=core_meaning,
        )

    return {
        "success": False,
        "image_path": placeholder_path,
        "source": "none",
        "needs_ai_image_fallback": True,
        "target_ai_image_path": f"assets/images/{safe_id}.png",
    }


def _lookup_wikimedia_pronunciation_urls(word: str) -> dict[str, list[str]]:
    """Fallback lookup on Wikimedia Commons for UK & US `.ogg`/`.mp3` pronunciation files."""
    found: dict[str, list[str]] = {"uk": [], "us": []}
    clean = word.strip().lower()
    if not clean or " " in clean:
        return found

    exact_titles = [
        f"File:En-uk-{clean}.ogg",
        f"File:En-gb-{clean}.ogg",
        f"File:En-gb-x-rp-{clean}.ogg",
        f"File:En-us-{clean}.ogg",
        f"File:En-au-{clean}.ogg",
        f"File:En-{clean}.ogg",
    ]
    try:
        data = _http_get_json(
            "https://commons.wikimedia.org/w/api.php",
            params={
                "action": "query",
                "titles": "|".join(exact_titles),
                "prop": "imageinfo",
                "iiprop": "url|mime",
                "format": "json",
            },
        )
    except Exception:
        data = None

    if isinstance(data, dict):
        pages = data.get("query", {}).get("pages", {})
        if isinstance(pages, dict):
            for page in pages.values():
                if not isinstance(page, dict) or "missing" in page:
                    continue
                ptitle = str(page.get("title") or "").lower()
                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                url = str(infos[0].get("url") or "")
                if not url:
                    continue
                if any(k in ptitle for k in ("en-uk-", "en-gb-")):
                    found["uk"].append(url)
                elif any(k in ptitle for k in ("en-us-", "en-au-", f"file:en-{clean}.")):
                    found["us"].append(url)
    return found


def fetch_pronunciation_audio(
    vault_dir: Path | str,
    node_id: str,
    word_title: str,
) -> dict[str, str]:
    """Fetch UK & US pronunciation audio files and IPA from Free Dictionary API + Wikimedia.

    Saves audio locally to `vault/assets/audio/<node_id>-uk.<ext>` and
    `vault/assets/audio/<node_id>-us.<ext>`.
    Returns `{"audio_uk": "...", "audio_us": "...", "ipa_uk": "...", "ipa_us": "..."}`.
    """
    vault_path = Path(vault_dir)
    audio_dir = vault_path / "assets" / "audio"
    audio_dir.mkdir(parents=True, exist_ok=True)

    result = {
        "audio_uk": "",
        "audio_us": "",
        "ipa_uk": "",
        "ipa_us": "",
    }

    clean_word = re.sub(r"^[-–\s]+|[-–\s]+$", "", (word_title or "").strip())
    if not clean_word:
        return result

    safe_id = (node_id or "").strip() or local_slugify_node_id("word", clean_word)
    encoded_word = urllib.parse.quote(clean_word.lower())

    urls_uk: list[str] = []
    urls_us: list[str] = []
    fallback_urls: list[str] = []
    untagged_ipas: list[str] = []
    fallback_ipa = ""

    try:
        entries = _http_get_json(f"https://api.dictionaryapi.dev/api/v2/entries/en/{encoded_word}")
    except Exception:
        entries = None

    if isinstance(entries, list):
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            top_phonetic = str(entry.get("phonetic") or "").strip()
            if top_phonetic and not fallback_ipa:
                fallback_ipa = top_phonetic

            for ph in entry.get("phonetics") or []:
                if not isinstance(ph, dict):
                    continue
                ipa_text = str(ph.get("text") or "").strip()
                audio_url = str(ph.get("audio") or "").strip()
                if audio_url.startswith("//"):
                    audio_url = "https:" + audio_url

                if ipa_text and not fallback_ipa:
                    fallback_ipa = ipa_text

                low_url = audio_url.lower()
                if audio_url:
                    if any(tag in low_url for tag in ("-uk.", "_uk.", "-gb.", "_gb_", "/uk/")):
                        if audio_url not in urls_uk:
                            urls_uk.append(audio_url)
                        if ipa_text and not result["ipa_uk"]:
                            result["ipa_uk"] = ipa_text
                    elif any(tag in low_url for tag in ("-us.", "_us.", "_us_", "/us/", "-au.")):
                        if audio_url not in urls_us:
                            urls_us.append(audio_url)
                        if ipa_text and not result["ipa_us"]:
                            result["ipa_us"] = ipa_text
                    else:
                        if audio_url not in fallback_urls:
                            fallback_urls.append(audio_url)
                        if ipa_text and ipa_text not in untagged_ipas:
                            untagged_ipas.append(ipa_text)
                elif ipa_text and ipa_text not in untagged_ipas:
                    untagged_ipas.append(ipa_text)

    for ipa_cand in untagged_ipas:
        if not result["ipa_uk"] and ipa_cand != result["ipa_us"]:
            result["ipa_uk"] = ipa_cand
        elif not result["ipa_us"] and ipa_cand != result["ipa_uk"]:
            result["ipa_us"] = ipa_cand

    if not result["ipa_uk"] and fallback_ipa:
        result["ipa_uk"] = fallback_ipa
    if not result["ipa_us"] and fallback_ipa:
        result["ipa_us"] = fallback_ipa

    # Always append Wikimedia Commons `.ogg` URLs as resilient backup candidates
    wiki_audio = _lookup_wikimedia_pronunciation_urls(clean_word)
    for u in wiki_audio["uk"]:
        if u not in urls_uk:
            urls_uk.append(u)
    for u in wiki_audio["us"]:
        if u not in urls_us:
            urls_us.append(u)

    if not urls_us and fallback_urls:
        urls_us.extend(fallback_urls)
    elif not urls_uk and fallback_urls:
        urls_uk.extend(fallback_urls)

    for region, candidate_urls in (("uk", urls_uk), ("us", urls_us)):
        for src_url in candidate_urls:
            audio_bytes, ctype = _http_download_bytes(src_url)
            if not audio_bytes:
                continue
            ext = _detect_audio_extension(audio_bytes, ctype, src_url)
            if not ext:
                continue
            out_path = audio_dir / f"{safe_id}-{region}{ext}"
            out_path.write_bytes(audio_bytes)
            result[f"audio_{region}"] = f"assets/audio/{safe_id}-{region}{ext}"
            break

    return result


def fetch_node_media(
    vault_dir: Path | str,
    node_id: str,
    node_type: str,
    title: str,
    search_query: str = "",
    core_meaning: str = "",
    fetch_audio: bool = True,
    prefer_photo: bool = False,
    create_placeholder: bool = False,
) -> dict[str, Any]:
    """Combined open image + UK/US pronunciation audio fetcher for MCP tools."""
    safe_id = (node_id or "").strip() or local_slugify_node_id(node_type, title)
    norm_type = (node_type or "word").strip().lower()

    img_info = fetch_open_image(
        vault_dir=vault_dir,
        node_id=safe_id,
        node_type=norm_type,
        title=title,
        search_query=search_query,
        core_meaning=core_meaning,
        prefer_photo=prefer_photo,
        create_placeholder=create_placeholder,
    )

    audio_info = {"audio_uk": "", "audio_us": "", "ipa_uk": "", "ipa_us": ""}
    if fetch_audio and norm_type not in ABSTRACT_MORPHEME_TYPES and norm_type != "root":
        audio_info = fetch_pronunciation_audio(
            vault_dir=vault_dir,
            node_id=safe_id,
            word_title=title,
        )
    elif fetch_audio and norm_type in (*ABSTRACT_MORPHEME_TYPES, "root"):
        # Optional: only fetch audio if explicitly requested for single words, skip hyphenated morphemes
        stripped = (title or "").strip()
        if stripped and not stripped.startswith("-") and not stripped.endswith("-"):
            audio_info = fetch_pronunciation_audio(
                vault_dir=vault_dir,
                node_id=safe_id,
                word_title=stripped,
            )

    return {
        "node_id": safe_id,
        "node_type": norm_type,
        "title": title,
        "image_success": img_info["success"],
        "image_path": img_info["image_path"],
        "image_source": img_info["source"],
        "needs_ai_image_fallback": img_info["needs_ai_image_fallback"],
        "target_ai_image_path": img_info.get("target_ai_image_path", f"assets/images/{safe_id}.png"),
        "license": img_info.get("license", ""),
        **audio_info,
    }
