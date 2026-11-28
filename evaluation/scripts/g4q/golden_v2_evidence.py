#!/usr/bin/env python3
"""TASK07G4Q1 — shared helpers for the Golden v2 review corrections.

Adds three things the G4Q builder did not have:

1. `canonical_id()` / `level_of()` / `retrieval_key()` — a single place that
   decides the canonical corpus id and the legal level of a provision
   reference, so `expected_article_ids`, `expected_clause_ids`,
   `expected_point_ids`, `expected_citations` and `expected_retrieval_keys`
   can never disagree with each other.

2. `passage()` — builds an `exact_required_passages` entry with real corpus
   text, provenance and a checksum. A passage is never invented: it is pulled
   from the corpus unit table, and the checksum is the SHA-256 of that text.

3. `EvidenceSet` — keeps required / optional / alternative / historical /
   audit-only evidence apart, so a provision that was merely *examined* during
   the legal audit can never leak into `required_evidence` or
   `expected_citations`.
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import provision_ids as P  # noqa: E402

#: canonical document id for each short prefix
DOC_OF_PREFIX = {
    "151": "D151-2024-ND-CP",
    "168": "D168-2024-ND-CP",
    "184": "D184-2025-ND-CP",
    "236": "D236-2026-ND-CP",
}

#: corpus unit kind -> golden level
KIND_TO_LEVEL = {
    "document": "document",
    "article": "article",
    "clause": "clause",
    "point": "point",
}


def canonical_id(ref: str) -> str:
    """Resolve a compact review reference to its canonical corpus id.

    Accepts both compact (`184:A-27-K3`) and already-canonical
    (`D184-2025-ND-CP-A-27-K3`) forms.
    """
    if not ref:
        raise ValueError("empty provision reference")
    resolved = P.resolve(ref)
    if resolved:
        return resolved
    # `DOC/title` and `X:DOC/title` are synthetic document-level markers
    if ref.endswith("DOC/title") or ref == "DOC/title":
        prefix = ref.split(":")[0]
        if prefix in DOC_OF_PREFIX:
            return DOC_OF_PREFIX[prefix]
    raise KeyError(f"unresolvable provision reference: {ref!r}")


def level_of(pid: str) -> str:
    """Return the legal level ('document'|'article'|'clause'|'point')."""
    units = P.load_corpus_units()
    unit = units.get(pid)
    if unit:
        kind = unit.get("kind")
        if kind in KIND_TO_LEVEL:
            return KIND_TO_LEVEL[kind]
    if "-A-" not in pid:
        return "document"
    tail = pid.split("-A-")[-1]
    if "-K" not in tail:
        return "article"
    if "-P" not in tail:
        return "clause"
    return "point"


def document_of(pid: str) -> str:
    """Return the canonical document id that owns a provision."""
    if pid in DOC_OF_PREFIX.values():
        return pid
    if "-A-" in pid:
        return pid.split("-A-")[0]
    return pid


def retrieval_key(pid: str) -> str:
    """Build the harness retrieval key `document|level|provision_id`."""
    return f"{document_of(pid)}|{level_of(pid)}|{pid}"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def passage(ref: str, *, field: str = "text", note: str | None = None) -> dict:
    """Build one `exact_required_passages` entry from real corpus text.

    The text is never written by hand: it is read from the corpus unit table,
    so the passage and the corpus can never drift apart. The checksum is the
    SHA-256 of the exact passage text.
    """
    pid = canonical_id(ref)
    units = P.load_corpus_units()
    unit = units.get(pid)
    if not unit:
        raise KeyError(f"provision not in corpus: {pid}")
    text = unit.get("text") or ""
    if not text.strip():
        raise ValueError(f"provision has empty text: {pid}")
    if field != "text":
        value = unit.get(field)
        if value is None:
            raise KeyError(f"provision {pid} has no field {field!r}")
        text = str(value)
    entry = {
        "evidence_ref": ref,
        "provision_id": pid,
        "field": field,
        "text": text,
        "sha256": sha256_text(text),
        "provenance": {
            "source": "Supabase `legal-documents` structured JSON (read-only audit)",
            "document_id": document_of(pid),
            "level": level_of(pid),
            "provision_id": pid,
        },
    }
    if note:
        entry["provenance"]["note"] = note
    return entry


def article_title(ref: str) -> str:
    """Return the *title* of an article — never the whole article body.

    Used to verify the `/title` mapping: `168:A-9/title` must resolve to the
    article's title field, not to the concatenated text of the article.
    """
    pid = canonical_id(ref)
    units = P.load_corpus_units()
    unit = units.get(pid)
    if not unit:
        raise KeyError(f"provision not in corpus: {pid}")
    for key in ("title", "article_title", "heading", "name"):
        value = unit.get(key)
        if value:
            return str(value)
    raise KeyError(f"provision {pid} exposes no title field")


def citations(refs: list[str]) -> list[dict]:
    """Build `expected_citations` entries with a valid document + provision id."""
    out: list[dict] = []
    seen: set[str] = set()
    for ref in refs:
        pid = canonical_id(ref)
        if pid in seen:
            continue
        seen.add(pid)
        out.append({
            "document_id": document_of(pid),
            "provision_id": pid,
            "level": level_of(pid),
        })
    return out


def partition(refs: list[str]) -> dict[str, list[str]]:
    """Split canonical provision ids by legal level."""
    out: dict[str, list[str]] = {"document": [], "article": [], "clause": [], "point": []}
    for ref in refs:
        pid = canonical_id(ref)
        lvl = level_of(pid)
        if pid not in out[lvl]:
            out[lvl].append(pid)
    return out


def documents(refs: list[str]) -> list[str]:
    """Distinct canonical document ids, sorted."""
    return sorted({document_of(canonical_id(r)) for r in refs})


def keys(refs: list[str]) -> list[str]:
    """Distinct retrieval keys, ordered by the reference list."""
    out: list[str] = []
    seen: set[str] = set()
    for ref in refs:
        k = retrieval_key(canonical_id(ref))
        if k not in seen:
            seen.add(k)
            out.append(k)
    return out


class EvidenceSet:
    """Keeps the five evidence strata apart.

    * `required`  — must be cited to formulate the answer.
    * `optional`  — may be cited; adds value but is not required.
    * `alternative`— a different provision that would also satisfy the case.
    * `historical` — in force at a past date, repealed as of the as-of date.
    * `audit_only` — examined during the legal audit to establish a negative
      finding; MUST NOT appear in `required_evidence` or `expected_citations`.
    """

    def __init__(
        self,
        *,
        required: list[str] | None = None,
        optional: list[str] | None = None,
        alternative: list[str] | None = None,
        historical: list[str] | None = None,
        audit_only: list[str] | None = None,
    ) -> None:
        self.required = list(required or [])
        self.optional = list(optional or [])
        self.alternative = list(alternative or [])
        self.historical = list(historical or [])
        self.audit_only = list(audit_only or [])

    def _overlap(self) -> list[str]:
        """Return any reference that appears in more than one stratum."""
        buckets = {
            "required": self.required,
            "optional": self.optional,
            "alternative": self.alternative,
            "historical": self.historical,
            "audit_only": self.audit_only,
        }
        seen: dict[str, str] = {}
        dupes: list[str] = []
        for name, refs in buckets.items():
            for r in refs:
                pid = canonical_id(r)
                if pid in seen and seen[pid] != name:
                    dupes.append(f"{pid} in {seen[pid]} and {name}")
                seen.setdefault(pid, name)
        return dupes

    def validate(self) -> None:
        dupes = self._overlap()
        if dupes:
            raise ValueError("evidence strata overlap: " + "; ".join(dupes))

    def all_refs(self) -> list[str]:
        """Every reference, in stratum order — used for the review sheet."""
        return (
            self.required
            + self.optional
            + self.alternative
            + self.historical
            + self.audit_only
        )

    def to_dict(self) -> dict:
        self.validate()
        return {
            "required": list(self.required),
            "optional": list(self.optional),
            "alternative": list(self.alternative),
            "historical": list(self.historical),
            "audit_only": list(self.audit_only),
        }
