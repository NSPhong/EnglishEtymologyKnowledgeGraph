"""Open-source media fetcher and mnemonic spatial-metaphor SVG generator.

Zero extra pip dependencies beyond Python 3.13 stdlib + `requests` (with `urllib` fallback).
Always sends a descriptive User-Agent required by Wikimedia Commons, Openverse, and
Free Dictionary API.
"""

from __future__ import annotations

import html
import json
import os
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
BOUND_MORPHEME_TYPES = {"prefix", "root", "suffix", "particle"}
FIGURATIVE_PHRASE_TYPES = {"idiom", "collocation"}
VALID_VISUAL_MODES = ("auto", "photo", "ai_illustration", "spatial_svg")
MIN_AUTO_PHOTO_SCORE = 5.5

ABSTRACT_LEXICAL_ENDINGS = (
    "ity",
    "ness",
    "hood",
    "ship",
    "ance",
    "ence",
    "ism",
    "less",
    "ly",
    "ible",
    "able",
    "ive",
    "ous",
    "ent",
    "ant",
    "ceive",
    "tain",
)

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
    "padlock-silver",
    "padlock-gold",
    "padlock-red",
    "semi-protection",
    "red_x",
    "green_check",
    "flag_of_",
    "flag-of-",
    "coat_of_arms",
    "blason_",
    "wappen_",
    "escudo_",
    "bandera_",
    "bandeira_",
    "galiza",
    "locator_map",
    "location_map",
    "pie_chart",
    "bar_chart",
    "signature_of",
    "autograph",
    "page1-",
)

QUERY_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "with",
        "and",
        "or",
        "from",
        "by",
        "into",
        "over",
        "under",
        "beside",
        "near",
        "close",
        "up",
        "view",
        "photo",
        "picture",
        "image",
        "illustration",
    }
)

NON_PHOTO_METADATA_HINTS = (
    "flag of",
    "coat of arms",
    "political party",
    "locator map",
    "municipality",
    "pie chart",
    "bar chart",
    "spreadsheet",
    "fresco",
    "allegory",
    "engraving",
    "lithograph",
    "poster",
    "advertisement",
    "book cover",
    "title page",
    "newspaper",
    "postage stamp",
    "emblem",
    "autograph",
    "scanned page",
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


def _strip_html_tags(raw: str) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<[^>]+>", " ", str(raw))
    cleaned = html.unescape(cleaned)
    return re.sub(r"\s+", " ", cleaned).strip()


def _extract_content_tokens(query: str) -> list[str]:
    tokens = re.findall(r"[a-z0-9]+", (query or "").lower())
    content = [t for t in tokens if len(t) >= 2 and t not in QUERY_STOPWORDS]
    return content if content else [t for t in tokens if len(t) >= 2]


def _build_progressive_queries(raw_query: str) -> list[str]:
    """Shorten overly long 4-7 word queries into high-recall 3-word & 2-word visual cores."""
    clean_q = re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", " ", (raw_query or "").strip())).strip()
    if not clean_q:
        return []

    content = _extract_content_tokens(clean_q)
    # Deduplicate tokens while keeping order
    unique_tokens: list[str] = []
    for tok in content:
        if tok not in unique_tokens:
            unique_tokens.append(tok)

    variants: list[str] = []

    def _add(q_str: str) -> None:
        s = q_str.strip()
        if s and s.lower() not in {v.lower() for v in variants}:
            variants.append(s)

    if len(unique_tokens) <= 3:
        _add(clean_q)
        if len(unique_tokens) == 3:
            _add(f"{unique_tokens[0]} {unique_tokens[1]}")
            _add(f"{unique_tokens[1]} {unique_tokens[2]}")
        elif len(unique_tokens) == 2:
            _add(f"{unique_tokens[0]} {unique_tokens[1]}")
    else:
        # Long 4+ token queries fail Wikimedia's strict AND matching if tried verbatim first.
        # Lead with 3-word concrete visual cores, then 2-word core pairs, then full query.
        _add(" ".join(unique_tokens[:3]))
        if len(unique_tokens) >= 4:
            _add(f"{unique_tokens[0]} {unique_tokens[1]} {unique_tokens[3]}")
            _add(f"{unique_tokens[1]} {unique_tokens[2]} {unique_tokens[3]}")
        _add(f"{unique_tokens[0]} {unique_tokens[1]}")
        _add(f"{unique_tokens[1]} {unique_tokens[2]}")
        _add(f"{unique_tokens[0]} {unique_tokens[2]}")
        _add(" ".join(unique_tokens[:4]))

    return variants


def _score_image_candidate(cand: dict[str, Any], target_tokens: list[str]) -> float:
    """Score a candidate by metadata keyword match, dimensions, aspect ratio, and photo quality."""
    title_text = str(cand.get("title") or "").lower()
    # Strip Wikimedia 'File:' prefix and extension noise
    title_clean = re.sub(r"^file:", "", title_text)
    title_clean = re.sub(r"\.[a-z0-9]{2,4}$", "", title_clean)
    title_clean = re.sub(r"[_\-]+", " ", title_clean)

    desc_text = str(cand.get("description") or "").lower()
    cats_text = str(cand.get("categories") or "").lower()
    combined_meta = f"{title_clean} {desc_text} {cats_text}"

    if _is_undesired_image_name(title_text) or _is_undesired_image_name(str(cand.get("url") or "")):
        return -100.0

    # Dimension & extreme banner aspect-ratio checks
    w = int(cand.get("width") or 0)
    h = int(cand.get("height") or 0)
    if w and h:
        if w < 220 or h < 160:
            return -50.0
        ratio = w / max(h, 1)
        if ratio > 3.4 or ratio < 0.3:
            return -40.0

    score = 0.0
    matched_count = 0
    if target_tokens:
        for tok in target_tokens:
            # Prefix/stem tolerant match (e.g. 'harvest' matches 'harvesting', 'hand' matches 'hands')
            stem = tok[:-1] if (len(tok) >= 5 and tok.endswith("s")) else tok
            pat = rf"\b{re.escape(stem)}[a-z]*\b"
            in_title = bool(re.search(pat, title_clean))
            in_meta = bool(re.search(pat, desc_text)) or bool(re.search(pat, cats_text))
            if in_title or in_meta:
                matched_count += 1
                if in_title:
                    score += 3.2
                if in_meta:
                    score += 1.6

        if matched_count == 0:
            return -20.0
        score += (matched_count / len(target_tokens)) * 3.0
    else:
        score += 1.0

    # Penalize flags, allegories, charts, coats of arms, stamps unless explicitly requested
    query_join = " ".join(target_tokens)
    for hint in NON_PHOTO_METADATA_HINTS:
        if hint in combined_meta and hint not in query_join:
            score -= 4.0

    # Resolution & photographic format bonus
    if w >= 500 and h >= 340:
        score += 1.2
    if w and h and 0.72 <= (w / max(h, 1)) <= 1.85:
        score += 0.8
    url_low = str(cand.get("url") or "").lower()
    if any(ext in url_low for ext in (".jpg", ".jpeg", ".webp")):
        score += 0.7
    if str(cand.get("source") or "").lower() in ("pexels", "pixabay"):
        score += 3.0

    return round(score, 2)


def _media_keys_cache_file() -> Path:
    return Path(__file__).resolve().parent.parent / ".cache" / "media_api_keys.json"


def get_media_provider_keys() -> dict[str, str]:
    """Load optional free stock API keys (Pexels / Pixabay) from env or gitignored `.cache/media_api_keys.json`."""
    saved: dict[str, Any] = {}
    cfg_file = _media_keys_cache_file()
    if cfg_file.is_file():
        try:
            parsed = json.loads(cfg_file.read_text(encoding="utf-8"))
            if isinstance(parsed, dict):
                saved = parsed
        except Exception:
            pass

    pexels_key = (os.environ.get("PEXELS_API_KEY") or str(saved.get("pexels_api_key") or "")).strip()
    pixabay_key = (os.environ.get("PIXABAY_API_KEY") or str(saved.get("pixabay_api_key") or "")).strip()
    return {
        "pexels_api_key": pexels_key,
        "pixabay_api_key": pixabay_key,
    }


def get_media_provider_status() -> dict[str, Any]:
    """Return non-sensitive status of configured stock photo providers."""
    keys = get_media_provider_keys()
    has_pexels = bool(keys["pexels_api_key"])
    has_pixabay = bool(keys["pixabay_api_key"])
    active = []
    if has_pexels:
        active.append("pexels")
    if has_pixabay:
        active.append("pixabay")
    active.extend(["openverse", "wikimedia"])
    return {
        "pexels_configured": has_pexels,
        "pixabay_configured": has_pixabay,
        "active_providers": active,
    }


def save_media_provider_keys(
    pexels_api_key: str | None = None,
    pixabay_api_key: str | None = None,
) -> dict[str, Any]:
    """Persist Pexels / Pixabay API keys locally in gitignored `.cache/media_api_keys.json`."""
    current = get_media_provider_keys()
    if pexels_api_key is not None:
        current["pexels_api_key"] = str(pexels_api_key).strip()
    if pixabay_api_key is not None:
        current["pixabay_api_key"] = str(pixabay_api_key).strip()

    cfg_file = _media_keys_cache_file()
    cfg_file.parent.mkdir(parents=True, exist_ok=True)
    cfg_file.write_text(json.dumps(current, indent=2) + "\n", encoding="utf-8")
    return get_media_provider_status()


def _search_pexels_candidates(query: str, api_key: str, per_query_limit: int = 6) -> list[dict[str, Any]]:
    """Query Pexels HD Stock Photo API when a free API key is configured."""
    if not api_key:
        return []
    candidates: list[dict[str, Any]] = []
    headers = {
        "User-Agent": USER_AGENT,
        "Authorization": api_key,
        "Accept": "application/json",
    }
    url = f"https://api.pexels.com/v1/search?{urllib.parse.urlencode({'query': query, 'per_page': per_query_limit, 'orientation': 'landscape'})}"
    try:
        if _requests is not None:
            resp = _requests.get(url, headers=headers, timeout=(4.0, 8.0))
            data = resp.json() if resp.status_code == 200 else None
        else:
            req = urllib.request.Request(url, headers=headers, method="GET")
            with urllib.request.urlopen(req, timeout=8.0) as resp:
                data = json.loads(resp.read().decode("utf-8", errors="replace")) if resp.status == 200 else None
    except Exception:
        data = None

    if not isinstance(data, dict):
        return candidates

    for item in data.get("photos") or []:
        if not isinstance(item, dict):
            continue
        src = item.get("src") if isinstance(item.get("src"), dict) else {}
        dl_url = str(src.get("large") or src.get("medium") or src.get("original") or "")
        thumb = str(src.get("medium") or src.get("small") or dl_url)
        if not dl_url:
            continue
        alt_text = _strip_html_tags(str(item.get("alt") or "")) or query
        photographer = str(item.get("photographer") or "Pexels")
        candidates.append(
            {
                "url": dl_url,
                "thumb_url": thumb,
                "original_url": str(src.get("original") or dl_url),
                "source": "pexels",
                "title": alt_text[:140],
                "raw_title": alt_text,
                "description": f"{alt_text} (Photo by {photographer})",
                "categories": alt_text,
                "license": "Pexels Free License",
                "width": int(item.get("width") or 800),
                "height": int(item.get("height") or 600),
                "matched_query": query,
            }
        )
    return candidates


def _search_pixabay_candidates(query: str, api_key: str, per_query_limit: int = 6) -> list[dict[str, Any]]:
    """Query Pixabay HD Stock Photo API when a free API key is configured."""
    if not api_key:
        return []
    candidates: list[dict[str, Any]] = []
    try:
        data = _http_get_json(
            "https://pixabay.com/api/",
            params={
                "key": api_key,
                "q": query,
                "image_type": "photo",
                "orientation": "horizontal",
                "safesearch": "true",
                "per_page": max(3, per_query_limit),
            },
        )
    except Exception:
        data = None

    if not isinstance(data, dict):
        return candidates

    for item in data.get("hits") or []:
        if not isinstance(item, dict):
            continue
        dl_url = str(item.get("webformatURL") or item.get("largeImageURL") or "")
        thumb = str(item.get("webformatURL") or item.get("previewURL") or dl_url)
        if not dl_url:
            continue
        tags = _strip_html_tags(str(item.get("tags") or "")) or query
        candidates.append(
            {
                "url": dl_url,
                "thumb_url": thumb,
                "original_url": str(item.get("largeImageURL") or dl_url),
                "source": "pixabay",
                "title": tags[:140],
                "raw_title": tags,
                "description": tags,
                "categories": tags,
                "license": "Pixabay Content License",
                "width": int(item.get("webformatWidth") or item.get("imageWidth") or 640),
                "height": int(item.get("webformatHeight") or item.get("imageHeight") or 480),
                "matched_query": query,
            }
        )
    return candidates


def _search_wikimedia_candidates(query: str, per_query_limit: int = 8) -> list[dict[str, Any]]:
    """Query Wikimedia Commons API for compact 640px thumbnails with rich metadata."""
    candidates: list[dict[str, Any]] = []
    api_url = "https://commons.wikimedia.org/w/api.php"
    search_variants = [f"{query} filetype:bitmap", f"{query} filetype:bitmap|drawing"]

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
                    "gsrlimit": per_query_limit,
                    "prop": "imageinfo",
                    "iiprop": "url|mime|size|extmetadata",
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
            thumb_url = str(info.get("thumburl") or info.get("url") or "")
            orig_url = str(info.get("url") or thumb_url)
            if not thumb_url or _is_undesired_image_name(thumb_url):
                continue

            width = int(info.get("thumbwidth") or info.get("width") or 0)
            height = int(info.get("thumbheight") or info.get("height") or 0)
            extmeta = info.get("extmetadata") if isinstance(info.get("extmetadata"), dict) else {}
            license_short = _strip_html_tags((extmeta.get("LicenseShortName") or {}).get("value") or "") or "Wikimedia"
            desc_val = _strip_html_tags((extmeta.get("ImageDescription") or {}).get("value") or "")
            obj_name = _strip_html_tags((extmeta.get("ObjectName") or {}).get("value") or "")
            categories = _strip_html_tags((extmeta.get("Categories") or {}).get("value") or "")
            clean_display_title = obj_name or re.sub(r"\.[a-zA-Z0-9]{2,4}$", "", re.sub(r"^File:", "", page_title)).replace("_", " ")

            candidates.append(
                {
                    "url": thumb_url,
                    "thumb_url": thumb_url,
                    "original_url": orig_url,
                    "source": "wikimedia",
                    "title": clean_display_title[:140],
                    "raw_title": page_title,
                    "description": desc_val[:220],
                    "categories": categories[:250],
                    "license": license_short,
                    "width": width,
                    "height": height,
                    "matched_query": query,
                }
            )
    return candidates


def _search_openverse_candidates(query: str, per_query_limit: int = 8) -> list[dict[str, Any]]:
    """Query Openverse API for open-license images with metadata & dimensions."""
    candidates: list[dict[str, Any]] = []
    try:
        data = _http_get_json(
            "https://api.openverse.org/v1/images/",
            params={"q": query, "page_size": per_query_limit},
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
        chosen_url = orig or thumb
        preview_url = thumb or orig
        if not chosen_url or _is_undesired_image_name(chosen_url):
            continue
        title = _strip_html_tags(str(item.get("title") or ""))
        lic = str(item.get("license") or "openverse").upper()
        width = int(item.get("width") or 0)
        height = int(item.get("height") or 0)
        raw_tags = item.get("tags") or []
        tag_names = " ".join(
            str(t.get("name") or "") for t in raw_tags if isinstance(t, dict) and t.get("name")
        )

        candidates.append(
            {
                "url": chosen_url,
                "thumb_url": preview_url,
                "original_url": orig or chosen_url,
                "source": "openverse",
                "title": (title or query)[:140],
                "raw_title": title,
                "description": tag_names[:220],
                "categories": tag_names[:220],
                "license": lic,
                "width": width,
                "height": height,
                "matched_query": query,
            }
        )
    return candidates


def search_open_image_candidates(
    query: str,
    node_type: str = "word",
    title: str = "",
    limit: int = 8,
) -> dict[str, Any]:
    """Search, filter, and rank open-license image candidates (used by both auto-fetch & Web UI Picker).

    Enforces Solution 1 guardrails:
    1. Progressive keyword shortening (3-word -> 2-word visual cores) so 5-6 word queries don't return 0 hits.
    2. Strict prohibition against bound-morpheme raw-title fallback (`-ceive` never searches `'ceive'`).
    3. Metadata relevance scoring & non-photo noise rejection (flags, charts, allegories, tiny icons).
    """
    norm_type = (node_type or "word").strip().lower()
    raw_title = (title or "").strip()
    is_bound_morpheme = (
        norm_type in BOUND_MORPHEME_TYPES
        or raw_title.startswith("-")
        or raw_title.endswith("-")
    )

    explicit_query = (query or "").strip()
    clean_title = re.sub(r"^[-–]+|[-–]+$", "", raw_title).strip()

    if explicit_query:
        base_query = explicit_query
    elif not is_bound_morpheme and clean_title:
        base_query = clean_title
    else:
        return {
            "query": explicit_query,
            "queries_tried": [],
            "count": 0,
            "candidates": [],
        }

    progressive_queries = _build_progressive_queries(base_query)
    target_tokens = _extract_content_tokens(base_query)
    provider_keys = get_media_provider_keys()
    provider_status = get_media_provider_status()

    seen_urls: set[str] = set()
    seen_titles: set[str] = set()
    scored_pool: list[dict[str, Any]] = []
    queries_tried: list[str] = []

    for sub_q in progressive_queries:
        queries_tried.append(sub_q)
        batch: list[dict[str, Any]] = []
        if provider_keys["pexels_api_key"]:
            batch.extend(_search_pexels_candidates(sub_q, provider_keys["pexels_api_key"], per_query_limit=max(6, limit)))
        if provider_keys["pixabay_api_key"]:
            batch.extend(_search_pixabay_candidates(sub_q, provider_keys["pixabay_api_key"], per_query_limit=max(6, limit)))
        batch.extend(_search_openverse_candidates(sub_q, per_query_limit=max(6, limit)))
        batch.extend(_search_wikimedia_candidates(sub_q, per_query_limit=max(8, limit)))

        for cand in batch:
            norm_u = str(cand.get("url") or "").split("?")[0].lower()
            norm_t = re.sub(r"\s+", " ", str(cand.get("raw_title") or cand.get("title") or "").lower()).strip()
            if not norm_u or norm_u in seen_urls:
                continue
            if norm_t and len(norm_t) > 5 and norm_t in seen_titles:
                continue

            sc = _score_image_candidate(cand, target_tokens)
            if sc <= 0.0:
                continue

            seen_urls.add(norm_u)
            if norm_t:
                seen_titles.add(norm_t)
            enriched = dict(cand)
            enriched["score"] = sc
            scored_pool.append(enriched)

        # Once we have enough strong candidates (>= limit), stop sending extra sub-queries
        strong = [c for c in scored_pool if c["score"] >= 3.5]
        if len(strong) >= limit:
            break

    scored_pool.sort(key=lambda c: c["score"], reverse=True)
    top_candidates = scored_pool[: max(1, limit)]

    return {
        "query": base_query,
        "queries_tried": queries_tried,
        "active_providers": provider_status["active_providers"],
        "pexels_configured": provider_status["pexels_configured"],
        "pixabay_configured": provider_status["pixabay_configured"],
        "count": len(top_candidates),
        "candidates": top_candidates,
    }


def classify_visual_routing(
    node_type: str,
    title: str = "",
    pos: list[str] | None = None,
    search_query: str = "",
    visual_mode: str = "auto",
    prefer_photo: bool = False,
) -> tuple[str, str]:
    """Determine optimal visual strategy (`'spatial_svg' | 'photo' | 'ai_illustration'`) & reason.

    Solution 2 Smart Routing Rules:
    1. Explicit overrides (`visual_mode` in `{'spatial_svg', 'photo', 'ai_illustration'}`) win directly.
    2. `prefix`, `suffix`, `particle` -> `'spatial_svg'` (unless `prefer_photo=True`).
    3. Figurative `idiom` / `collocation` -> `'ai_illustration'` (open stock photos fail on idioms).
    4. Bound `root` or abstract `Verb` / `Adjective` / `Adverb` without a distinct concrete multi-word
       physical object `search_query` -> `'ai_illustration'` (avoids literal Flickr noise like radio
       'receivers' or ceremony snapshots for 'receive', 'perceive', 'pertinent', 'nevertheless').
    5. Concrete nouns & explicit physical object queries -> `'photo'` (with `MIN_AUTO_PHOTO_SCORE` gate).
    """
    mode = (visual_mode or "auto").strip().lower()
    norm_type = (node_type or "word").strip().lower()
    raw_title = (title or "").strip()
    clean_title = re.sub(r"^[-–]+|[-–]+$", "", raw_title).strip().lower()
    clean_q = (search_query or "").strip().lower()

    if mode == "spatial_svg":
        return "spatial_svg", "Explicit spatial_svg visual_mode requested"
    if mode == "ai_illustration":
        return "ai_illustration", "Explicit ai_illustration visual_mode requested"
    if mode == "photo":
        return "photo", "Explicit photo visual_mode requested"

    if norm_type in ABSTRACT_MORPHEME_TYPES and not prefer_photo:
        return "spatial_svg", f"Abstract morpheme ({norm_type}) mapped to tailored spatial SVG"

    if norm_type in FIGURATIVE_PHRASE_TYPES and not prefer_photo:
        return "ai_illustration", f"Figurative {norm_type} routed directly to AI mnemonic illustration"

    has_distinct_concrete_query = bool(
        clean_q
        and clean_q != clean_title
        and len(_extract_content_tokens(clean_q)) >= 2
    )

    if norm_type == "root" and not has_distinct_concrete_query and not prefer_photo:
        return "ai_illustration", "Bound etymological root without concrete object query routed to AI illustration"

    pos_joined = " ".join(str(p).lower() for p in (pos or []))
    has_noun_pos = "noun" in pos_joined
    is_non_noun_pos = bool(pos_joined) and not has_noun_pos and any(
        k in pos_joined for k in ("verb", "adjective", "adverb", "conjunction", "preposition", "phrasal")
    )
    looks_abstract_morphology = bool(
        clean_title
        and len(clean_title) >= 6
        and any(clean_title.endswith(end) for end in ABSTRACT_LEXICAL_ENDINGS)
    )

    if (is_non_noun_pos or looks_abstract_morphology) and not has_distinct_concrete_query and not prefer_photo:
        return (
            "ai_illustration",
            "Abstract verb/adjective/adverb/derived term without concrete noun query routed directly to AI illustration",
        )

    return "photo", "Concrete term or physical visual query routed to open-photo search"


def fetch_open_image(
    vault_dir: Path | str,
    node_id: str,
    node_type: str,
    title: str,
    search_query: str = "",
    core_meaning: str = "",
    prefer_photo: bool = False,
    create_placeholder: bool = False,
    pos: list[str] | None = None,
    visual_mode: str = "auto",
) -> dict[str, Any]:
    """Fetch or generate a local visual anchor image for a graph node using Solution 2 Smart Routing."""
    vault_path = Path(vault_dir)
    images_dir = vault_path / "assets" / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    safe_id = (node_id or "").strip() or local_slugify_node_id(node_type, title)
    norm_type = (node_type or "word").strip().lower()

    route, route_reason = classify_visual_routing(
        node_type=norm_type,
        title=title,
        pos=pos,
        search_query=search_query,
        visual_mode=visual_mode,
        prefer_photo=prefer_photo,
    )

    if route == "spatial_svg":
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
            "visual_route": route,
            "routing_reason": route_reason,
            "needs_ai_image_fallback": False,
            "license": "CC0-Self-Generated-SVG",
        }

    if route == "ai_illustration":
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
            "source": "routed_to_ai",
            "visual_route": route,
            "routing_reason": route_reason,
            "needs_ai_image_fallback": True,
            "target_ai_image_path": f"assets/images/{safe_id}.png",
        }

    search_res = search_open_image_candidates(
        query=search_query,
        node_type=norm_type,
        title=title,
        limit=8,
    )
    min_score = 0.1 if (visual_mode == "photo" or prefer_photo) else MIN_AUTO_PHOTO_SCORE
    candidates = [c for c in search_res["candidates"] if float(c.get("score") or 0.0) >= min_score]

    for cand in candidates:
        # Try primary URL, then thumb_url backup if original URL times out/403s
        urls_to_try = [cand["url"]]
        if cand.get("thumb_url") and cand["thumb_url"] not in urls_to_try:
            urls_to_try.append(cand["thumb_url"])

        for dl_url in urls_to_try:
            raw_bytes, ctype = _http_download_bytes(dl_url)
            if not raw_bytes:
                continue
            ext = _detect_image_extension(raw_bytes, ctype, dl_url)
            if not ext:
                continue

            # Remove any stale previous image file with a different extension for this node_id
            for old_file in images_dir.glob(f"{safe_id}.*"):
                if old_file.suffix.lower() != ext.lower():
                    try:
                        old_file.unlink()
                    except OSError:
                        pass

            out_file = images_dir / f"{safe_id}{ext}"
            out_file.write_bytes(raw_bytes)
            if out_file.stat().st_size > 500:
                return {
                    "success": True,
                    "image_path": f"assets/images/{safe_id}{ext}",
                    "source": cand["source"],
                    "visual_route": route,
                    "routing_reason": route_reason,
                    "matched_title": cand.get("title", ""),
                    "matched_query": cand.get("matched_query", ""),
                    "score": cand.get("score", 0.0),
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
        "visual_route": route,
        "routing_reason": "No open photo met MIN_AUTO_PHOTO_SCORE threshold — fallback to AI illustration",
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
    pos: list[str] | None = None,
    visual_mode: str = "auto",
) -> dict[str, Any]:
    """Combined open image (with concrete-vs-abstract smart routing) + UK/US audio fetcher."""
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
        pos=pos,
        visual_mode=visual_mode,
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
        "visual_route": img_info.get("visual_route", "auto"),
        "routing_reason": img_info.get("routing_reason", ""),
        "matched_title": img_info.get("matched_title", ""),
        "needs_ai_image_fallback": img_info["needs_ai_image_fallback"],
        "target_ai_image_path": img_info.get("target_ai_image_path", f"assets/images/{safe_id}.png"),
        "license": img_info.get("license", ""),
        **audio_info,
    }
