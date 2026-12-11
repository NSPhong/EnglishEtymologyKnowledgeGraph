"""Canonical Allomorph (Phonological Assimilation Variant) Registry & Normalization Helpers.

Prevents graph fragmentation when English/Latin/Greek prefixes or suffixes undergo
phonological assimilation (e.g., `in-` -> `im- / il- / ir-`, `con-` -> `com- / col- / cor- / co-`,
`ad-` -> `ac- / af- / ag- / al- / ap- / ar- / as- / at-`, `-ion` -> `-tion / -sion`).

All words sharing an assimilated variant connect to a single canonical morpheme hub
(e.g., `prefix-in`) while preserving their exact surface spelling in formulas via
aliased wikilinks (`[[prefix-in|im-]]`).
"""

from __future__ import annotations

from pathlib import Path
import re
from typing import Any

WIKILINK_RE = re.compile(r"\[\[([^\]|#]+)(?:#([^\]|]*))?(?:\|([^\]]+))?\]\]")

# Canonical morpheme hubs and their unambiguous assimilated allomorphs.
# Keys are canonical Vault node IDs (`<type>-<slug>`).
CANONICAL_MORPHEME_GROUPS: dict[str, dict[str, Any]] = {
    # --- Prefixes ---
    "prefix-in": {
        "canonical_id": "prefix-in",
        "node_type": "prefix",
        "canonical_title": "in-",
        "variants": ["im-", "il-", "ir-"],
    },
    "prefix-con": {
        "canonical_id": "prefix-con",
        "node_type": "prefix",
        "canonical_title": "con-",
        "variants": ["com-", "col-", "cor-", "co-"],
    },
    "prefix-ad": {
        "canonical_id": "prefix-ad",
        "node_type": "prefix",
        "canonical_title": "ad-",
        "variants": ["ac-", "af-", "ag-", "al-", "ap-", "ar-", "as-", "at-"],
    },
    "prefix-ex": {
        "canonical_id": "prefix-ex",
        "node_type": "prefix",
        "canonical_title": "ex-",
        "variants": ["ef-", "e-"],
    },
    "prefix-ob": {
        "canonical_id": "prefix-ob",
        "node_type": "prefix",
        "canonical_title": "ob-",
        "variants": ["oc-", "of-", "op-"],
    },
    "prefix-sub": {
        "canonical_id": "prefix-sub",
        "node_type": "prefix",
        "canonical_title": "sub-",
        "variants": ["suc-", "suf-", "sug-", "sup-", "sus-"],
    },
    "prefix-dis": {
        "canonical_id": "prefix-dis",
        "node_type": "prefix",
        "canonical_title": "dis-",
        "variants": ["dif-"],
    },
    "prefix-syn": {
        "canonical_id": "prefix-syn",
        "node_type": "prefix",
        "canonical_title": "syn-",
        "variants": ["sym-", "syl-", "sys-"],
    },
    "prefix-en": {
        "canonical_id": "prefix-en",
        "node_type": "prefix",
        "canonical_title": "en-",
        "variants": ["em-"],
    },
    "prefix-eu": {
        "canonical_id": "prefix-eu",
        "node_type": "prefix",
        "canonical_title": "eu-",
        "variants": ["ev-"],
    },
    "prefix-ab": {
        "canonical_id": "prefix-ab",
        "node_type": "prefix",
        "canonical_title": "ab-",
        "variants": ["abs-"],
    },
    # --- Suffixes (aligned with existing Vault canonical suffix IDs) ---
    "suffix-ion": {
        "canonical_id": "suffix-ion",
        "node_type": "suffix",
        "canonical_title": "-ion",
        "variants": ["-tion", "-sion", "-ation", "-ition"],
    },
    "suffix-ible": {
        "canonical_id": "suffix-ible",
        "node_type": "suffix",
        "canonical_title": "-ible",
        "variants": ["-able"],
    },
    "suffix-cle": {
        "canonical_id": "suffix-cle",
        "node_type": "suffix",
        "canonical_title": "-cle",
        "variants": ["-acle", "-cule"],
    },
    "suffix-ent": {
        "canonical_id": "suffix-ent",
        "node_type": "suffix",
        "canonical_title": "-ent",
        "variants": ["-ant"],
    },
}


def _slug_alpha(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(text or "").strip().lower()).strip("-")


# Derived reverse lookup: variant_node_id (e.g. "prefix-im", "suffix-tion") -> resolution info
VARIANT_ID_TO_CANONICAL: dict[str, dict[str, Any]] = {}
for _cid, _grp in CANONICAL_MORPHEME_GROUPS.items():
    _ntype = str(_grp["node_type"])
    _ctitle = str(_grp["canonical_title"])
    _vlist = list(_grp["variants"])
    for _vlabel in _vlist:
        _vslug = _slug_alpha(_vlabel)
        if not _vslug:
            continue
        _vid = f"{_ntype}-{_vslug}"
        if _vid != _cid:
            VARIANT_ID_TO_CANONICAL[_vid] = {
                "canonical_id": _cid,
                "canonical_title": _ctitle,
                "node_type": _ntype,
                "variant_id": _vid,
                "variant_label": _vlabel,
                "all_variants": _vlist,
            }


def get_canonical_morpheme_info(node_id: str) -> dict[str, Any] | None:
    """If `node_id` is a non-canonical allomorph ID (e.g. `'prefix-im'`), return its canonical hub info."""
    key = str(node_id or "").strip().lower()
    return VARIANT_ID_TO_CANONICAL.get(key)


def canonicalize_morpheme_id(node_id: str) -> str:
    """Map an allomorph node ID (e.g. `'prefix-im'`) to its canonical hub ID (`'prefix-in'`)."""
    raw = str(node_id or "").strip()
    if not raw:
        return ""
    info = VARIANT_ID_TO_CANONICAL.get(raw.lower())
    return str(info["canonical_id"]) if info else raw


def resolve_allomorph_query(query: str, node_type: str | None = None) -> dict[str, Any] | None:
    """Resolve a lookup query (`'im-'`, `'prefix-im'`, `'-tion'`, or `query='im', node_type='prefix'`)
    to its canonical hub metadata if it matches a known allomorph.

    Intentionally requires either:
      1. An explicit `<type>-<slug>` ID (`'prefix-im'`, `'suffix-tion'`), OR
      2. Morpheme hyphenation (`'im-'` trailing hyphen for prefix, `'-tion'` leading hyphen for suffix), OR
      3. Explicit `node_type` in `('prefix', 'suffix')`
    so ordinary English words (`'as'`, `'at'`, `'in'`) are never hijacked during word lookups.
    """
    q = str(query or "").strip()
    if not q:
        return None
    q_low = q.lower()

    # Unwrap wikilink if passed
    wl = WIKILINK_RE.match(q)
    if wl:
        q = wl.group(1).strip()
        q_low = q.lower()

    if "/" in q or "\\" in q or q_low.endswith(".md"):
        q = Path(q.replace("\\", "/")).stem
        q_low = q.lower()

    ntype = str(node_type or "").strip().lower()

    # 1. Explicit variant ID (`prefix-im`, `suffix-tion`)
    if q_low in VARIANT_ID_TO_CANONICAL:
        info = VARIANT_ID_TO_CANONICAL[q_low]
        if not ntype or ntype == info["node_type"]:
            return dict(info)

    # 2. Hyphenated surface form (`im-` -> prefix, `-tion` -> suffix)
    slug = _slug_alpha(q_low)
    if slug:
        if q_low.endswith("-") and not q_low.startswith("-"):
            cand = f"prefix-{slug}"
            if cand in VARIANT_ID_TO_CANONICAL and (not ntype or ntype == "prefix"):
                return dict(VARIANT_ID_TO_CANONICAL[cand])
        elif q_low.startswith("-") and not q_low.endswith("-"):
            cand = f"suffix-{slug}"
            if cand in VARIANT_ID_TO_CANONICAL and (not ntype or ntype == "suffix"):
                return dict(VARIANT_ID_TO_CANONICAL[cand])

        # 3. Explicit node_type filter (`query="im", node_type="prefix"`)
        if ntype in ("prefix", "suffix"):
            cand = f"{ntype}-{slug}"
            if cand in VARIANT_ID_TO_CANONICAL:
                return dict(VARIANT_ID_TO_CANONICAL[cand])

    return None


def merge_canonical_variants(node_id: str, existing_variants: list[str] | None = None) -> list[str]:
    """Return deduplicated `variants` list for `node_id`, auto-seeding built-in canonical allomorphs."""
    cid = str(node_id or "").strip().lower()
    grp = CANONICAL_MORPHEME_GROUPS.get(cid)
    canonical_title_low = str(grp["canonical_title"]).lower() if grp else ""

    merged: list[str] = []
    seen_low: set[str] = set()

    def _add(val: str) -> None:
        s = str(val or "").strip()
        if not s:
            return
        low = s.lower()
        if low == canonical_title_low or low in seen_low:
            return
        seen_low.add(low)
        merged.append(s)

    if grp:
        for v in grp.get("variants") or []:
            _add(v)
    for v in existing_variants or []:
        _add(v)
    return merged


def rewrite_allomorph_wikilinks(text: str) -> str:
    """Rewrite body/formula wikilinks targeting variant morpheme IDs to their canonical hub ID
    while preserving the exact surface variant label (e.g. `[[prefix-im|im-]]` -> `[[prefix-in|im-]]`,
    `[[prefix-im]]` -> `[[prefix-in|im-]]`).
    """
    if not text or "[[" not in text:
        return text

    def _repl(match: re.Match[str]) -> str:
        raw_target = match.group(1).strip()
        anchor = match.group(2)
        alias = match.group(3).strip() if match.group(3) else ""

        stem = Path(raw_target.replace("\\", "/")).stem if ("/" in raw_target or "\\" in raw_target) else raw_target
        info = VARIANT_ID_TO_CANONICAL.get(stem.lower())
        if not info:
            # Also check if someone wrote `[[im-|im-]]` or `[[im-]]` with trailing/leading morpheme hyphen
            res = resolve_allomorph_query(stem)
            if not res:
                return match.group(0)
            info = res

        canonical_id = info["canonical_id"]
        display_label = alias or info["variant_label"]
        anchor_part = f"#{anchor}" if anchor else ""
        return f"[[{canonical_id}{anchor_part}|{display_label}]]"

    return WIKILINK_RE.sub(_repl, text)
