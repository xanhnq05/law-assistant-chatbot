#!/usr/bin/env python3
"""TASK07G4Q — canonical provision-id resolution for the Golden v2 package.

Two id schemes are in play:

  * corpus ids  (authoritative, produced by the G4Q corpus snapshot)
        D184-2025-ND-CP-A-27
        D184-2025-ND-CP-A-27-K3
        D184-2025-ND-CP-A-27-K3-Pa
  * compact refs (used inside GOLDEN_V2_DRAFT.json -> v2_evidence_refs)
        184:A-27
        184:A-27-K3
        184:A-27-K3-Pa
        168:A-9/title        (article heading)
        236:DOC/title       (synthetic: the decree as a whole)

This module is the single place that translates between them so the review
package builder and the validator cannot drift apart.

Nothing here writes to the corpus. Read-only.
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CORPUS_UNITS = ROOT / "_g4q_out" / "corpus_units.json"

#: compact document prefix -> corpus document id
DOC_PREFIX = {
    "151": "D151-2024-ND-CP",
    "168": "D168-2024-ND-CP",
    "184": "D184-2025-ND-CP",
    "236": "D236-2026-ND-CP",
}

#: reverse map corpus document id -> compact prefix
DOC_BY_ID = {v: k for k, v in DOC_PREFIX.items()}

#: compact ref -> corpus provision id
#:
#: "184:A-27"        -> "D184-2025-ND-CP-A-27"      (article unit)
#: "184:A-27-K3"     -> "D184-2025-ND-CP-A-27-K3"   (clause unit)
#: "184:A-27-K3-Pa"  -> "D184-2025-ND-CP-A-27-K3-Pa"(point unit)
#: "168:A-9/title"   -> "D168-2024-ND-CP-A-9"       (article heading)
#: "236:DOC/title"   -> None                        (the decree as a whole)
_COMPACT_RE = re.compile(
    r"^(?P<doc>\d{3})"
    r"(?::DOC)?"
    r"(?::A-(?P<art>\d+))?"
    r"(?:/title)?"
    r"(?:-K(?P<clause>[^/\-]+))?"
    r"(?:-P(?P<point>[^/\-]+))?$"
)


@lru_cache(maxsize=1)
def load_corpus_units() -> dict[str, dict]:
    """Return {corpus_provision_id: unit_dict} from the G4Q corpus snapshot."""
    if not CORPUS_UNITS.is_file():
        return {}
    data = json.loads(CORPUS_UNITS.read_text(encoding="utf-8"))
    out: dict[str, dict] = {}
    for items in data.values():
        for it in items:
            pid = it.get("id")
            if pid:
                out[pid] = it
    return out


def resolve(ref: str) -> str | None:
    """Translate a compact ref into a corpus provision id.

    Returns None when the ref cannot be resolved to a single unit
    (e.g. the synthetic ``DOC/title`` marker for the decree as a whole).
    """
    if not ref:
        return None
    units = load_corpus_units()
    if ref in units:  # already a corpus id
        return ref
    m = _COMPACT_RE.match(ref)
    if not m:
        return None
    doc = DOC_PREFIX.get(m.group("doc"))
    if not doc:
        return None
    art = m.group("art")
    if not art:
        # e.g. "236:DOC/title" -> the decree as a whole; no single unit.
        return None
    clause = m.group("clause")
    point = m.group("point")
    cand = f"{doc}-A-{art}"
    if clause:
        cand += f"-K{clause}"
    if point:
        cand += f"-P{point}"
    return cand


def provision_text_map() -> dict[str, str]:
    """{corpus_provision_id: text} for the whole corpus snapshot."""
    return {pid: (u.get("text") or "") for pid, u in load_corpus_units().items()}


def provision_meta(unit: dict) -> dict:
    """Normalised metadata for a corpus unit."""
    return {
        "document_id": unit.get("document_id") or unit.get("doc_id"),
        "kind": unit.get("kind"),
        "article_number": unit.get("article_number"),
        "clause_number": unit.get("clause_number"),
        "point_number": unit.get("point_number"),
    }


def ref_kind(ref: str) -> str:
    """Human-readable kind of a compact ref, for the review sheets."""
    resolved = resolve(ref)
    if resolved:
        units = load_corpus_units()
        u = units.get(resolved)
        if u:
            return u.get("kind") or "provision"
    if ref.endswith("/title"):
        return "article heading"
    if ":DOC" in ref:
        return "decree"
    return "provision"


def doc_label(ref: str) -> str:
    """Vietnamese label of the document a compact ref belongs to."""
    doc_id = doc_id_of(ref)
    if doc_id:
        for prefix, cid in DOC_PREFIX.items():
            if cid == doc_id:
                return {
                    "151": "NĐ151/2024",
                    "168": "NĐ168/2024",
                    "184": "NĐ184/2025",
                    "236": "NĐ236/2026",
                }.get(prefix, prefix)
    m = _COMPACT_RE.match(ref or "")
    if not m:
        return ""
    prefix = m.group("doc")
    return {
        "151": "NĐ151/2024",
        "168": "NĐ168/2024",
        "184": "NĐ184/2025",
        "236": "NĐ236/2026",
    }.get(prefix, prefix)


def provision_label(ref: str) -> str:
    """'Điều 27 khoản 3 điểm a' style label for a compact ref."""
    resolved = resolve(ref)
    if not resolved:
        if (ref or "").endswith("/title"):
            m = _COMPACT_RE.match(ref)
            if m and m.group("art"):
                return f"Điều {m.group('art')}"
        return ref
    u = load_corpus_units().get(resolved)
    if not u:
        return ref
    label = f"Điều {u.get('article_number')}"
    if u.get("clause_number"):
        label += f" khoản {u.get('clause_number')}"
    if u.get("point_number"):
        label += f" điểm {u.get('point_number')}"
    return label


def doc_id_of(ref: str) -> str | None:
    """The canonical document id a ref belongs to, in either id scheme.

    Accepts the compact scheme (`184:A-27`) and the canonical one
    (`D184-2025-ND-CP-A-27`), and the document-level marker
    (`236:DOC/title`).
    """
    if not ref:
        return None
    resolved = resolve(ref)
    if resolved:
        return resolved.split("-A-")[0] if "-A-" in resolved else resolved
    m = _COMPACT_RE.match(ref)
    if m:
        return DOC_PREFIX.get(m.group("doc"))
    return None
