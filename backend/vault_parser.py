"""Markdown + YAML frontmatter + [[wikilink]] parser and renderer for the Etymology Vault.

Pure Python 3.13 standard library implementation (no PyYAML required).
Resilient to hand-edited Markdown files from VS Code, Notepad, or Obsidian,
and 100% compatible with Karpathy-pattern LLM wiki tools (`understand-knowledge`).
"""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any
import unicodedata

from .allomorphs import (
    canonicalize_morpheme_id,
    merge_canonical_variants,
    rewrite_allomorph_wikilinks,
)

VALID_NODE_TYPES: tuple[str, ...] = (
    "word",
    "prefix",
    "root",
    "suffix",
    "particle",
    "phrasal_verb",
    "collocation",
    "idiom",
)

PHRASE_TYPES: frozenset[str] = frozenset({"phrasal_verb", "collocation", "idiom"})
MORPHEME_TYPES: frozenset[str] = frozenset({"prefix", "root", "suffix", "particle"})

NODE_TYPE_FOLDERS: dict[str, str] = {
    "word": "nodes/words",
    "prefix": "nodes/prefixes",
    "root": "nodes/roots",
    "suffix": "nodes/suffixes",
    "particle": "nodes/particles",
    "phrasal_verb": "nodes/phrases",
    "collocation": "nodes/phrases",
    "idiom": "nodes/phrases",
}

FOLDER_DEFAULT_TYPE: dict[str, str] = {
    "words": "word",
    "prefixes": "prefix",
    "roots": "root",
    "suffixes": "suffix",
    "particles": "particle",
    "phrases": "collocation",
}

LINK_LIST_DEFAULT_TYPES: dict[str, str] = {
    "prefixes": "prefix",
    "roots": "root",
    "suffixes": "suffix",
    "particles": "particle",
    "core_words": "word",
    "related": "word",
}

FRONTMATTER_RE = re.compile(r"\A\ufeff?---[ \t]*\r?\n(.*?)\r?\n---[ \t]*(?:\r?\n|\Z)", re.DOTALL)
WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]+))?\]\]")
HEADING_H1_RE = re.compile(r"^#[ \t]+(.+?)[ \t]*$", re.MULTILINE)
HEADING_H2_RE = re.compile(r"^##[ \t]+(.+?)[ \t]*$", re.MULTILINE)
MD_IMAGE_RE = re.compile(r"!\[([^\]]*)\]\(([^)]+)\)")
FORMULA_PREFIX_RE = re.compile(
    r"^(?:[-*+]\s+)?(?:\*\*)?(?:công\s*thức|formula)\s*:?\s*(?:\*\*)?\s*:?\s*(.+)$",
    re.IGNORECASE,
)
LIST_MARKER_RE = re.compile(r"^(?:[-*+]|[0-9]+[.)])\s+")
CORE_MEANING_LINE_RE = re.compile(
    r"^(?:>\s*)?(?:[-*+]\s+)?\*\*(?:Core\s+Meaning|Nghĩa\s+cốt\s+lõi)\s*:?\*\*\s*:?\s*(.+)$",
    re.IGNORECASE,
)


def now_iso() -> str:
    """Return current local timestamp in ISO-8601 format with timezone offset."""
    return datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")


def normalize_node_type(node_type: str | None, fallback: str = "word") -> str:
    """Normalize a node type string into one of VALID_NODE_TYPES."""
    if not node_type:
        return fallback
    cleaned = str(node_type).strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "words": "word",
        "prefixes": "prefix",
        "roots": "root",
        "suffixes": "suffix",
        "particles": "particle",
        "phrase": "collocation",
        "phrases": "collocation",
        "phrasal": "phrasal_verb",
        "phrasalverb": "phrasal_verb",
        "idioms": "idiom",
        "collocations": "collocation",
    }
    cleaned = aliases.get(cleaned, cleaned)
    return cleaned if cleaned in VALID_NODE_TYPES else fallback


def _ascii_slug(text: str) -> str:
    """Convert arbitrary text into a clean lowercase ASCII hyphenated slug."""
    raw = str(text or "").strip()
    # Transliterate Vietnamese đ/Đ before NFKD decomposition
    raw = raw.replace("đ", "d").replace("Đ", "d")
    decomposed = unicodedata.normalize("NFKD", raw)
    ascii_text = decomposed.encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_text).strip("-")
    return slug


def infer_type_from_id(candidate_id: str) -> str | None:
    """Return the node type if candidate_id begins with `<valid_type>-`."""
    lowered = candidate_id.strip().lower()
    # Check longest prefixes first (e.g. phrasal_verb-)
    for ntype in sorted(VALID_NODE_TYPES, key=len, reverse=True):
        if lowered.startswith(f"{ntype}-") and len(lowered) > len(ntype) + 1:
            return ntype
    return None


def slugify_node_id(node_type: str, title: str) -> str:
    """Normalize a `(node_type, title)` pair into a canonical `<type>-<slug>` ID.

    Examples:
        slugify_node_id("root", "-sper-") -> "root-sper"
        slugify_node_id("prefix", "pro-") -> "prefix-pro"
        slugify_node_id("suffix", "-ity") -> "suffix-ity"
        slugify_node_id("collocation", "at ... of") -> "collocation-at-of"
        slugify_node_id("word", "word-prosperity") -> "word-prosperity"
    """
    ntype = normalize_node_type(node_type)
    raw = str(title or "").strip()

    # Unwrap wikilink if passed inadvertently
    wl_match = WIKILINK_RE.search(raw)
    if wl_match:
        raw = wl_match.group(1).strip()

    # Strip path segments / .md suffix if a path was passed
    if "/" in raw or "\\" in raw or raw.lower().endswith(".md"):
        raw = Path(raw.replace("\\", "/")).stem

    raw_lower = raw.lower()
    prefix_token = f"{ntype}-"
    alt_prefix_token = f"{ntype.replace('_', '-')}-"
    if raw_lower.startswith(prefix_token) and len(raw_lower) > len(prefix_token):
        raw = raw[len(prefix_token) :]
    elif raw_lower.startswith(alt_prefix_token) and len(raw_lower) > len(alt_prefix_token):
        raw = raw[len(alt_prefix_token) :]

    slug = _ascii_slug(raw) or "untitled"
    return f"{ntype}-{slug}"


def get_node_relative_path(node_type: str, node_id: str) -> str:
    """Return vault-relative POSIX path for a node's Markdown file."""
    ntype = normalize_node_type(node_type)
    folder = NODE_TYPE_FOLDERS[ntype]
    return f"{folder}/{node_id}.md"


def normalize_asset_path(path_str: Any) -> str:
    """Normalize vault asset paths to `assets/...` POSIX strings."""
    if not path_str:
        return ""
    val = str(path_str).strip().replace("\\", "/")
    if val.startswith(("http://", "https://", "data:")):
        return val
    # Strip leading relative traversals like ../../assets/... or /vault/assets/...
    while val.startswith("../") or val.startswith("./"):
        val = val.split("/", 1)[1]
    val = val.lstrip("/")
    if val.startswith("vault/"):
        val = val[len("vault/") :]
    return val


def normalize_link_target(raw_item: Any, default_type: str = "word") -> str:
    """Normalize a frontmatter or JSON link item into a clean node ID.

    Handles:
      - `"[[prefix-pro|pro-]]"` -> `"prefix-pro"`
      - `"[[nodes/roots/root-sper|-sper-]]"` -> `"root-sper"`
      - `"prefix-pro"` -> `"prefix-pro"`
      - `"pro-"` (with default_type="prefix") -> `"prefix-pro"`
    """
    if raw_item is None:
        return ""
    text = str(raw_item).strip()
    if not text:
        return ""

    wl = WIKILINK_RE.search(text)
    if wl:
        text = wl.group(1).strip()

    if "/" in text or "\\" in text or text.lower().endswith(".md"):
        text = Path(text.replace("\\", "/")).stem

    inferred = infer_type_from_id(text)
    if inferred:
        return canonicalize_morpheme_id(slugify_node_id(inferred, text))
    return canonicalize_morpheme_id(slugify_node_id(default_type, text))


def extract_wikilink_ids(text: str, default_type: str = "word") -> list[str]:
    """Extract all `[[target|alias]]` / `[[target]]` targets from text as normalized node IDs."""
    if not text:
        return []
    seen: set[str] = set()
    ordered: list[str] = []
    for match in WIKILINK_RE.finditer(text):
        raw_target = match.group(1).strip()
        if not raw_target or raw_target.startswith("-"):
            # Note: if someone wrote [[-sper-]], still handle morpheme gracefully if possible,
            # otherwise normalize_link_target strips hyphens cleanly.
            pass
        nid = normalize_link_target(raw_target, default_type=default_type)
        if nid and nid not in seen:
            seen.add(nid)
            ordered.append(nid)
    return ordered


# ---------------------------------------------------------------------------
# Custom YAML Frontmatter Parser & Serializer (Zero external dependencies)
# ---------------------------------------------------------------------------


def _unquote_yaml_scalar(raw: str) -> Any:
    """Parse a single YAML scalar token (quoted string, bool, null, number, or plain string)."""
    s = raw.strip()
    if not s:
        return ""

    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        try:
            return json.loads(s)
        except json.JSONDecodeError:
            inner = s[1:-1]
            return (
                inner.replace('\\"', '"')
                .replace("\\n", "\n")
                .replace("\\t", "\t")
                .replace("\\\\", "\\")
            )

    if len(s) >= 2 and s[0] == "'" and s[-1] == "'":
        return s[1:-1].replace("''", "'")

    # Strip trailing unquoted YAML comment if preceded by whitespace
    comment_idx = None
    in_single = False
    in_double = False
    escape = False
    for idx, ch in enumerate(s):
        if escape:
            escape = False
            continue
        if ch == "\\" and in_double:
            escape = True
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
        elif ch == "'" and not in_double:
            in_single = not in_single
        elif ch == "#" and not in_single and not in_double and idx > 0 and s[idx - 1].isspace():
            comment_idx = idx
            break
    if comment_idx is not None:
        s = s[:comment_idx].rstrip()

    low = s.lower()
    if low in ("null", "~"):
        return None
    if low == "true":
        return True
    if low == "false":
        return False
    return s


def _parse_inline_yaml_list(raw: str) -> list[Any]:
    """Parse an inline YAML/JSON array `[a, "b, c", [[id|alias]]]` respecting quotes and brackets."""
    s = raw.strip()
    if not (s.startswith("[") and s.endswith("]")):
        return []
    # Fast path for valid JSON lists
    try:
        parsed = json.loads(s)
        if isinstance(parsed, list):
            return parsed
    except json.JSONDecodeError:
        pass

    inner = s[1:-1].strip()
    if not inner:
        return []

    items: list[Any] = []
    buf: list[str] = []
    in_single = False
    in_double = False
    escape = False
    bracket_depth = 0

    for ch in inner:
        if escape:
            buf.append(ch)
            escape = False
            continue
        if ch == "\\" and in_double:
            buf.append(ch)
            escape = True
            continue
        if ch == '"' and not in_single:
            in_double = not in_double
            buf.append(ch)
            continue
        if ch == "'" and not in_double:
            in_single = not in_single
            buf.append(ch)
            continue
        if not in_single and not in_double:
            if ch == "[":
                bracket_depth += 1
                buf.append(ch)
                continue
            if ch == "]":
                bracket_depth = max(0, bracket_depth - 1)
                buf.append(ch)
                continue
            if ch == "," and bracket_depth == 0:
                token = "".join(buf).strip()
                if token:
                    items.append(_unquote_yaml_scalar(token))
                buf = []
                continue
        buf.append(ch)

    tail = "".join(buf).strip()
    if tail:
        items.append(_unquote_yaml_scalar(tail))
    return items


def parse_yaml_frontmatter(markdown_text: str) -> tuple[dict[str, Any], str]:
    """Extract `(frontmatter_dict, markdown_body)` from a Markdown document."""
    match = FRONTMATTER_RE.match(markdown_text or "")
    if not match:
        return {}, (markdown_text or "").lstrip("\ufeff")

    yaml_block = match.group(1)
    body = markdown_text[match.end() :]
    lines = yaml_block.splitlines()
    data: dict[str, Any] = {}

    i = 0
    n = len(lines)
    while i < n:
        line = lines[i]
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue

        # Top-level key: value
        key_match = re.match(r"^([A-Za-z0-9_-]+)\s*:(.*)$", line)
        if not key_match:
            i += 1
            continue

        key = key_match.group(1).strip()
        rest = key_match.group(2).strip()

        # Block scalar (`|` or `>`)
        if rest in ("|", "|-", "|+", ">", ">-", ">+"):
            fold = rest.startswith(">")
            block_lines: list[str] = []
            i += 1
            base_indent: int | None = None
            while i < n:
                bline = lines[i]
                if not bline.strip():
                    block_lines.append("")
                    i += 1
                    continue
                indent = len(bline) - len(bline.lstrip(" "))
                if indent == 0 and re.match(r"^[A-Za-z0-9_-]+\s*:", bline):
                    break
                if base_indent is None:
                    base_indent = indent
                block_lines.append(bline[min(indent, base_indent) :])
                i += 1
            while block_lines and block_lines[-1] == "":
                block_lines.pop()
            data[key] = (" ".join(s.strip() for s in block_lines) if fold else "\n".join(block_lines)).strip()
            continue

        # Empty value -> check for following multi-line `- item` list
        if rest == "":
            list_items: list[Any] = []
            j = i + 1
            while j < n:
                next_line = lines[j]
                next_stripped = next_line.strip()
                if not next_stripped or next_stripped.startswith("#"):
                    j += 1
                    continue
                item_match = re.match(r"^\s*-\s*(.*)$", next_line)
                if item_match:
                    val_str = item_match.group(1).strip()
                    list_items.append(_unquote_yaml_scalar(val_str))
                    j += 1
                else:
                    break
            if j > i + 1 and list_items:
                data[key] = list_items
                i = j
            else:
                data[key] = ""
                i += 1
            continue

        # Inline list `[...]`
        if rest.startswith("[") and rest.endswith("]"):
            data[key] = _parse_inline_yaml_list(rest)
            i += 1
            continue

        # Multi-line bracketed list `[ ... \n ... ]`
        if rest.startswith("[") and not rest.endswith("]"):
            combined = [rest]
            i += 1
            while i < n:
                combined.append(lines[i].strip())
                if lines[i].rstrip().endswith("]"):
                    i += 1
                    break
                i += 1
            data[key] = _parse_inline_yaml_list(" ".join(combined))
            continue

        data[key] = _unquote_yaml_scalar(rest)
        i += 1

    return data, body


def _dump_yaml_scalar(value: Any) -> str:
    """Serialize a scalar value as single-line valid YAML 1.2 (UTF-8 preserved)."""
    if value is None:
        return '""'
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    return json.dumps(str(value), ensure_ascii=False)


def _dump_yaml_list(items: list[Any]) -> str:
    """Serialize a list on a single line as JSON-compatible YAML array."""
    clean_items = [str(x) for x in items if x is not None and str(x).strip() != ""]
    return json.dumps(clean_items, ensure_ascii=False)


# ---------------------------------------------------------------------------
# Markdown Section Parsing & Rendering
# ---------------------------------------------------------------------------


def _ensure_str_list(val: Any) -> list[str]:
    if val is None:
        return []
    if isinstance(val, list):
        return [str(x).strip() for x in val if x is not None and str(x).strip()]
    if isinstance(val, str):
        s = val.strip()
        if not s:
            return []
        if s.startswith("[") and s.endswith("]"):
            return [str(x).strip() for x in _parse_inline_yaml_list(s) if str(x).strip()]
        return [s]
    return [str(val).strip()]


def _normalize_link_list(val: Any, field_name: str) -> list[str]:
    default_type = LINK_LIST_DEFAULT_TYPES.get(field_name, "word")
    raw_list = _ensure_str_list(val)
    result: list[str] = []
    seen: set[str] = set()
    for item in raw_list:
        nid = normalize_link_target(item, default_type=default_type)
        if nid and nid not in seen:
            seen.add(nid)
            result.append(nid)
    return result


def _classify_section(heading_text: str) -> str:
    h = heading_text.strip().lower()
    if any(k in h for k in ("logic hình thành", "semantic combination", "etymology logic", "công thức")):
        return "logic"
    if any(k in h for k in ("nghĩa tiếng việt", "vietnamese meaning", "ý nghĩa", "meanings")):
        return "meanings"
    if any(k in h for k in ("câu ví dụ", "example sentence", "examples", "ví dụ")):
        return "examples"
    return "other"


def _parse_body_sections(body: str) -> dict[str, Any]:
    """Extract H1 title, fallback core_meaning/image, formula, semantic_steps, meanings_vi, examples, and wikilinks."""
    h1_match = HEADING_H1_RE.search(body)
    h1_title = h1_match.group(1).strip() if h1_match else ""

    # Split body into preamble (before first H2) and H2 sections
    h2_matches = list(HEADING_H2_RE.finditer(body))
    preamble = body[: h2_matches[0].start()] if h2_matches else body

    fallback_core_meaning = ""
    for line in preamble.splitlines():
        cm = CORE_MEANING_LINE_RE.match(line.strip())
        if cm:
            val = cm.group(1).strip()
            # If line also appended `| **Origin:** ...`, strip the pipe suffix
            if " | **" in val:
                val = val.split(" | **", 1)[0].strip()
            fallback_core_meaning = val
            break

    fallback_image = ""
    fallback_caption = ""
    img_match = MD_IMAGE_RE.search(preamble)
    if img_match:
        fallback_caption = img_match.group(1).strip()
        fallback_image = normalize_asset_path(img_match.group(2).strip())

    # Check italic caption line directly beneath image if present
    for line in preamble.splitlines():
        s = line.strip()
        if len(s) > 2 and s.startswith("*") and s.endswith("*") and not s.startswith("**"):
            fallback_caption = s[1:-1].strip()
            break

    formula = ""
    semantic_steps: list[str] = []
    meanings_vi: list[str] = []
    examples: list[str] = []
    extra_sections: list[str] = []

    for idx, match in enumerate(h2_matches):
        heading = match.group(1).strip()
        start = match.end()
        end = h2_matches[idx + 1].start() if idx + 1 < len(h2_matches) else len(body)
        content = body[start:end].strip()
        sec_kind = _classify_section(heading)

        if sec_kind == "logic":
            for raw_line in content.splitlines():
                s = raw_line.strip()
                if not s:
                    continue
                fm_match = FORMULA_PREFIX_RE.match(s)
                if fm_match and not formula:
                    formula = fm_match.group(1).strip()
                else:
                    cleaned = LIST_MARKER_RE.sub("", s).strip()
                    if cleaned:
                        semantic_steps.append(cleaned)
        elif sec_kind == "meanings":
            for raw_line in content.splitlines():
                s = raw_line.strip()
                if not s:
                    continue
                cleaned = LIST_MARKER_RE.sub("", s).strip()
                if cleaned:
                    meanings_vi.append(cleaned)
        elif sec_kind == "examples":
            for raw_line in content.splitlines():
                s = raw_line.strip()
                if not s:
                    continue
                cleaned = LIST_MARKER_RE.sub("", s).strip()
                if cleaned:
                    examples.append(cleaned)
        else:
            extra_sections.append(f"## {heading}\n{content}".strip())

    return {
        "h1_title": h1_title,
        "fallback_core_meaning": fallback_core_meaning,
        "fallback_image": fallback_image,
        "fallback_caption": fallback_caption,
        "formula": formula,
        "semantic_steps": semantic_steps,
        "meanings_vi": meanings_vi,
        "examples": examples,
        "extra_sections": extra_sections,
        "body_wikilinks": extract_wikilink_ids(body),
    }


def parse_markdown_text(
    raw_markdown: str,
    rel_file_path: str = "",
    fallback_stem: str = "",
) -> dict[str, Any]:
    """Parse raw Markdown content into a Canonical Node dict."""
    fm, body = parse_yaml_frontmatter(raw_markdown)
    parsed_body = _parse_body_sections(body)

    # Determine type from frontmatter -> filename prefix -> parent folder -> "word"
    folder_type = "word"
    if rel_file_path:
        parts = Path(rel_file_path).parts
        if len(parts) >= 2 and parts[0] == "nodes":
            folder_type = FOLDER_DEFAULT_TYPE.get(parts[1].lower(), "word")

    stem_inferred = infer_type_from_id(fallback_stem) if fallback_stem else None
    raw_type = fm.get("type") or stem_inferred or folder_type
    node_type = normalize_node_type(str(raw_type), fallback=folder_type)

    title = str(fm.get("title") or parsed_body["h1_title"] or fallback_stem or "untitled").strip()
    raw_id = str(fm.get("id") or fallback_stem or "").strip()
    if raw_id:
        inferred_from_raw_id = infer_type_from_id(raw_id)
        if inferred_from_raw_id and not fm.get("type"):
            node_type = inferred_from_raw_id
        node_id = slugify_node_id(node_type, raw_id)
    else:
        node_id = slugify_node_id(node_type, title)

    if not rel_file_path:
        rel_file_path = get_node_relative_path(node_type, node_id)

    prefixes = _normalize_link_list(fm.get("prefixes"), "prefixes")
    roots = _normalize_link_list(fm.get("roots"), "roots")
    suffixes = _normalize_link_list(fm.get("suffixes"), "suffixes")
    particles = _normalize_link_list(fm.get("particles"), "particles")
    core_words = _normalize_link_list(fm.get("core_words"), "core_words")
    related = _normalize_link_list(fm.get("related"), "related")

    # Any [[wikilinks]] written in the Markdown body (outside structural morphemes & self)
    # are preserved so Graph Linker / manual Obsidian edits automatically wire edges.
    structural_ids = {node_id, *prefixes, *roots, *suffixes, *particles, *core_words}
    related_set = set(related)
    for b_id in parsed_body["body_wikilinks"]:
        if b_id not in structural_ids and b_id not in related_set:
            related.append(b_id)
            related_set.add(b_id)

    core_meaning = str(fm.get("core_meaning") or parsed_body["fallback_core_meaning"] or "").strip()
    image = normalize_asset_path(fm.get("image") or parsed_body["fallback_image"] or "")
    image_caption = str(fm.get("image_caption") or parsed_body["fallback_caption"] or "").strip()

    formula = rewrite_allomorph_wikilinks(parsed_body["formula"] or str(fm.get("formula") or "").strip())
    semantic_steps = [
        rewrite_allomorph_wikilinks(s)
        for s in (parsed_body["semantic_steps"] or _ensure_str_list(fm.get("semantic_steps")))
    ]
    meanings_vi = [
        rewrite_allomorph_wikilinks(m)
        for m in (parsed_body["meanings_vi"] or _ensure_str_list(fm.get("meanings_vi")))
    ]
    examples = [
        rewrite_allomorph_wikilinks(e)
        for e in (parsed_body["examples"] or _ensure_str_list(fm.get("examples")))
    ]
    variants = merge_canonical_variants(node_id, _ensure_str_list(fm.get("variants")))

    updated_at = str(fm.get("updated_at") or "").strip() or now_iso()

    node: dict[str, Any] = {
        "id": node_id,
        "type": node_type,
        "title": title,
        "variants": variants,
        "core_meaning": core_meaning,
        "origin": str(fm.get("origin") or "").strip(),
        "ipa_uk": str(fm.get("ipa_uk") or "").strip(),
        "ipa_us": str(fm.get("ipa_us") or "").strip(),
        "audio_uk": normalize_asset_path(fm.get("audio_uk") or ""),
        "audio_us": normalize_asset_path(fm.get("audio_us") or ""),
        "pos": _ensure_str_list(fm.get("pos")),
        "prefixes": prefixes,
        "roots": roots,
        "suffixes": suffixes,
        "particles": particles,
        "core_words": core_words,
        "related": [r for r in related if r != node_id],
        "image": image,
        "image_caption": image_caption,
        "formula": formula,
        "semantic_steps": semantic_steps,
        "meanings_vi": meanings_vi,
        "examples": examples,
        "tags": _ensure_str_list(fm.get("tags")),
        "file_path": rel_file_path.replace("\\", "/"),
        "updated_at": updated_at,
        "raw_markdown": raw_markdown,
    }
    if parsed_body["extra_sections"]:
        node["_extra_sections"] = parsed_body["extra_sections"]
    return node


def parse_markdown_file(md_path: Path, vault_dir: Path) -> dict[str, Any]:
    """Read and parse a `.md` file inside `vault_dir` into a Canonical Node dict."""
    md_path = Path(md_path)
    vault_dir = Path(vault_dir)
    raw_markdown = md_path.read_text(encoding="utf-8-sig")
    try:
        rel_path = md_path.resolve().relative_to(vault_dir.resolve()).as_posix()
    except ValueError:
        rel_path = md_path.name

    node = parse_markdown_text(
        raw_markdown=raw_markdown,
        rel_file_path=rel_path,
        fallback_stem=md_path.stem,
    )
    if not fm_has_updated_at(raw_markdown):
        try:
            mtime = datetime.fromtimestamp(md_path.stat().st_mtime, tz=timezone.utc).astimezone()
            node["updated_at"] = mtime.isoformat(timespec="seconds")
        except OSError:
            pass
    return node


def fm_has_updated_at(raw_markdown: str) -> bool:
    fm, _ = parse_yaml_frontmatter(raw_markdown)
    return bool(str(fm.get("updated_at") or "").strip())


def _format_wikilink(node_id: str, title_lookup: dict[str, str] | None = None) -> str:
    if title_lookup and node_id in title_lookup and title_lookup[node_id]:
        return f"[[{node_id}|{title_lookup[node_id]}]]"
    return f"[[{node_id}]]"


def normalize_node_dict(node: dict[str, Any], existing: dict[str, Any] | None = None) -> dict[str, Any]:
    """Normalize an input node dictionary into the full Canonical Node schema."""
    merged: dict[str, Any] = {}
    if existing:
        merged.update(existing)
    merged.update({k: v for k, v in node.items() if v is not None})

    raw_type = merged.get("type")
    if not raw_type and merged.get("id"):
        raw_type = infer_type_from_id(str(merged["id"]))
    node_type = normalize_node_type(str(raw_type or "word"))

    title = str(merged.get("title") or "").strip()
    raw_id = str(merged.get("id") or "").strip()
    if not title and raw_id:
        inferred = infer_type_from_id(raw_id)
        title = raw_id[len(inferred) + 1 :] if inferred else raw_id
    if not title:
        title = "untitled"

    node_id = slugify_node_id(node_type, raw_id if raw_id else title)
    file_path = get_node_relative_path(node_type, node_id)

    prefixes = _normalize_link_list(merged.get("prefixes"), "prefixes")
    roots = _normalize_link_list(merged.get("roots"), "roots")
    suffixes = _normalize_link_list(merged.get("suffixes"), "suffixes")
    particles = _normalize_link_list(merged.get("particles"), "particles")
    core_words = _normalize_link_list(merged.get("core_words"), "core_words")
    related = [r for r in _normalize_link_list(merged.get("related"), "related") if r != node_id]

    raw_meanings = _ensure_str_list(merged.get("meanings_vi"))
    cleaned_meanings = [
        rewrite_allomorph_wikilinks(re.sub(r"^\s*(?:\d+[\.\)]\s*)+", "", m).strip())
        for m in raw_meanings
        if re.sub(r"^\s*(?:\d+[\.\)]\s*)+", "", m).strip()
    ]
    variants = merge_canonical_variants(node_id, _ensure_str_list(merged.get("variants")))

    normalized: dict[str, Any] = {
        "id": node_id,
        "type": node_type,
        "title": title,
        "variants": variants,
        "core_meaning": str(merged.get("core_meaning") or "").strip(),
        "origin": str(merged.get("origin") or "").strip(),
        "ipa_uk": str(merged.get("ipa_uk") or "").strip(),
        "ipa_us": str(merged.get("ipa_us") or "").strip(),
        "audio_uk": normalize_asset_path(merged.get("audio_uk") or ""),
        "audio_us": normalize_asset_path(merged.get("audio_us") or ""),
        "pos": _ensure_str_list(merged.get("pos")),
        "prefixes": prefixes,
        "roots": roots,
        "suffixes": suffixes,
        "particles": particles,
        "core_words": core_words,
        "related": related,
        "image": normalize_asset_path(merged.get("image") or ""),
        "image_caption": str(merged.get("image_caption") or "").strip(),
        "formula": rewrite_allomorph_wikilinks(str(merged.get("formula") or "").strip()),
        "semantic_steps": [rewrite_allomorph_wikilinks(s) for s in _ensure_str_list(merged.get("semantic_steps"))],
        "meanings_vi": cleaned_meanings,
        "examples": [rewrite_allomorph_wikilinks(e) for e in _ensure_str_list(merged.get("examples"))],
        "tags": _ensure_str_list(merged.get("tags")),
        "file_path": file_path,
        "updated_at": str(node.get("updated_at") or now_iso()).strip(),
    }
    if "_extra_sections" in merged and merged["_extra_sections"]:
        normalized["_extra_sections"] = list(merged["_extra_sections"])
    return normalized


def render_node_markdown(
    node: dict[str, Any],
    title_lookup: dict[str, str] | None = None,
) -> str:
    """Render a Canonical Node dict into a portable YAML-frontmatter + Markdown document."""
    clean = normalize_node_dict(node)
    lookup = dict(title_lookup or {})
    lookup.setdefault(clean["id"], clean["title"])

    # Preserve surface allomorph aliases from `formula` (e.g. `[[prefix-in|im-]]`) in frontmatter link arrays
    formula_aliases: dict[str, str] = dict(lookup)
    for m in WIKILINK_RE.finditer(clean.get("formula") or ""):
        raw_t = m.group(1).strip()
        alias_t = m.group(2).strip() if m.group(2) else ""
        if raw_t and alias_t:
            inferred_t = infer_type_from_id(Path(raw_t.replace("\\", "/")).stem) or "word"
            norm_t = normalize_link_target(raw_t, inferred_t)
            if norm_t:
                formula_aliases[norm_t] = alias_t

    def fmt_links(ids: list[str]) -> list[str]:
        return [_format_wikilink(nid, formula_aliases) for nid in ids if nid]

    fm_lines = [
        "---",
        f"id: {_dump_yaml_scalar(clean['id'])}",
        f"type: {_dump_yaml_scalar(clean['type'])}",
        f"title: {_dump_yaml_scalar(clean['title'])}",
    ]
    if clean.get("variants"):
        fm_lines.append(f"variants: {_dump_yaml_list(clean['variants'])}")
    fm_lines.extend(
        [
            f"core_meaning: {_dump_yaml_scalar(clean['core_meaning'])}",
            f"origin: {_dump_yaml_scalar(clean['origin'])}",
            f"ipa_uk: {_dump_yaml_scalar(clean['ipa_uk'])}",
            f"ipa_us: {_dump_yaml_scalar(clean['ipa_us'])}",
            f"audio_uk: {_dump_yaml_scalar(clean['audio_uk'])}",
            f"audio_us: {_dump_yaml_scalar(clean['audio_us'])}",
            f"pos: {_dump_yaml_list(clean['pos'])}",
            f"prefixes: {_dump_yaml_list(fmt_links(clean['prefixes']))}",
            f"roots: {_dump_yaml_list(fmt_links(clean['roots']))}",
            f"suffixes: {_dump_yaml_list(fmt_links(clean['suffixes']))}",
            f"particles: {_dump_yaml_list(fmt_links(clean['particles']))}",
            f"core_words: {_dump_yaml_list(fmt_links(clean['core_words']))}",
            f"related: {_dump_yaml_list(fmt_links(clean['related']))}",
            f"image: {_dump_yaml_scalar(clean['image'])}",
            f"image_caption: {_dump_yaml_scalar(clean['image_caption'])}",
            f"tags: {_dump_yaml_list(clean['tags'])}",
            f"updated_at: {_dump_yaml_scalar(clean['updated_at'])}",
            "---",
        ]
    )

    body_lines: list[str] = [f"# {clean['title']}", ""]

    if clean["core_meaning"]:
        summary_line = f"**Core Meaning:** {clean['core_meaning']}"
        if clean["origin"]:
            summary_line += f" | **Origin:** {clean['origin']}"
        body_lines.append(summary_line)
        body_lines.append("")

    if clean["image"]:
        img_href = clean["image"]
        if not img_href.startswith(("http://", "https://", "data:")):
            img_href = f"../../{img_href.lstrip('/')}"
        alt_text = (clean["image_caption"] or clean["title"]).replace("[", "(").replace("]", ")")
        body_lines.append(f"![{alt_text}]({img_href})")
        if clean["image_caption"]:
            body_lines.append(f"*{clean['image_caption']}*")
        body_lines.append("")

    body_lines.append("## Logic Hình Thành Ngữ Nghĩa (Semantic Combination Logic)")
    if clean["formula"]:
        body_lines.append(f"- **Công thức:** {clean['formula']}")
    for step in clean["semantic_steps"]:
        body_lines.append(f"- {step}")
    body_lines.append("")

    body_lines.append("## Nghĩa Tiếng Việt (Vietnamese Meaning)")
    for idx, meaning in enumerate(clean["meanings_vi"], start=1):
        body_lines.append(f"{idx}. {meaning}")
    body_lines.append("")

    body_lines.append("## Câu Ví Dụ (Example Sentences)")
    for example in clean["examples"]:
        body_lines.append(f"- {example}")
    body_lines.append("")

    for extra in clean.get("_extra_sections", []):
        body_lines.append(extra.strip())
        body_lines.append("")

    return "\n".join(fm_lines) + "\n\n" + "\n".join(body_lines).rstrip() + "\n"


def strip_dead_wikilinks(
    raw_markdown: str,
    dead_ids: set[str],
    rel_file_path: str = "",
    fallback_stem: str = "",
    title_lookup: dict[str, str] | None = None,
) -> tuple[str, bool]:
    """Remove references to `dead_ids` from both frontmatter link lists and body `[[wikilinks]]`.

    Returns `(cleaned_markdown, was_modified)`.
    """
    if not dead_ids or not raw_markdown:
        return raw_markdown, False

    has_any_hit = False
    for match in WIKILINK_RE.finditer(raw_markdown):
        target_raw = match.group(1).strip()
        # Check across possible default types
        candidates = {
            normalize_link_target(target_raw, dt)
            for dt in ("word", "prefix", "root", "suffix", "particle", "collocation", "phrasal_verb", "idiom")
        }
        if candidates & dead_ids:
            has_any_hit = True
            break

    if not has_any_hit:
        # Also check bare IDs inside frontmatter lists
        if not any(did in raw_markdown for did in dead_ids):
            return raw_markdown, False

    def _replace_body_wikilink(match: re.Match[str]) -> str:
        raw_target = match.group(1).strip()
        alias = match.group(2).strip() if match.group(2) else ""
        inferred = infer_type_from_id(Path(raw_target.replace("\\", "/")).stem)
        norm_id = normalize_link_target(raw_target, inferred or "word")
        if norm_id in dead_ids:
            if alias:
                return alias
            stem = Path(raw_target.replace("\\", "/")).stem
            t_inf = infer_type_from_id(stem)
            return stem[len(t_inf) + 1 :] if t_inf else stem
        return match.group(0)

    fm, body = parse_yaml_frontmatter(raw_markdown)
    new_body = WIKILINK_RE.sub(_replace_body_wikilink, body)

    # Parse and clean frontmatter link lists cleanly, then re-render if needed
    parsed = parse_markdown_text(
        raw_markdown=raw_markdown,
        rel_file_path=rel_file_path,
        fallback_stem=fallback_stem,
    )
    list_changed = False
    for field in ("prefixes", "roots", "suffixes", "particles", "core_words", "related"):
        before = parsed[field]
        after = [nid for nid in before if nid not in dead_ids]
        if after != before:
            parsed[field] = after
            list_changed = True

    if not list_changed and new_body == body:
        return raw_markdown, False

    # Also clean dead wikilinks in formula / semantic_steps / meanings_vi / examples / extra sections
    parsed["formula"] = WIKILINK_RE.sub(_replace_body_wikilink, parsed["formula"])
    parsed["semantic_steps"] = [WIKILINK_RE.sub(_replace_body_wikilink, s) for s in parsed["semantic_steps"]]
    parsed["meanings_vi"] = [WIKILINK_RE.sub(_replace_body_wikilink, s) for s in parsed["meanings_vi"]]
    parsed["examples"] = [WIKILINK_RE.sub(_replace_body_wikilink, s) for s in parsed["examples"]]
    if "_extra_sections" in parsed:
        parsed["_extra_sections"] = [WIKILINK_RE.sub(_replace_body_wikilink, s) for s in parsed["_extra_sections"]]
    parsed["updated_at"] = now_iso()

    rendered = render_node_markdown(parsed, title_lookup=title_lookup)
    return rendered, True


def generate_index_markdown(nodes: list[dict[str, Any]]) -> str:
    """Generate a Karpathy-Wiki-compliant `vault/index.md` catalog."""
    sections: list[tuple[str, tuple[str, ...]]] = [
        ("Words", ("word",)),
        ("Phrases", ("phrasal_verb", "collocation", "idiom")),
        ("Prefixes", ("prefix",)),
        ("Roots", ("root",)),
        ("Suffixes", ("suffix",)),
        ("Particles", ("particle",)),
    ]

    buckets: dict[str, list[dict[str, Any]]] = {heading: [] for heading, _ in sections}
    type_to_heading: dict[str, str] = {}
    for heading, types in sections:
        for t in types:
            type_to_heading[t] = heading

    for node in nodes:
        ntype = normalize_node_type(node.get("type"))
        heading = type_to_heading.get(ntype, "Words")
        buckets[heading].append(node)

    lines: list[str] = [
        "# Etymology Knowledge Graph Index",
        "",
        "Portable Karpathy-pattern Knowledge Graph catalog of English words, phrases, prefixes, roots, suffixes, and spatial particles.",
        "",
    ]

    for heading, _ in sections:
        items = sorted(
            buckets[heading],
            key=lambda x: (str(x.get("title") or "").lower(), str(x.get("id") or "")),
        )
        lines.append(f"## {heading}")
        if not items:
            lines.append("*(No entries yet)*")
        else:
            for item in items:
                nid = str(item.get("id") or "").strip()
                title = str(item.get("title") or nid).strip()
                meanings = item.get("meanings_vi") or []
                summary = (
                    str(item.get("core_meaning") or "").strip()
                    or (str(meanings[0]).strip() if meanings else "")
                    or str(item.get("origin") or item.get("type") or "").strip()
                )
                summary = " ".join(summary.splitlines()).strip()
                if summary:
                    lines.append(f"- [[{nid}|{title}]] — {summary}")
                else:
                    lines.append(f"- [[{nid}|{title}]]")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"
