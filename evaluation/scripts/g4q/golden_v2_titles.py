#!/usr/bin/env python3
"""TASK07G4Q1 — article-title resolution for the Golden v2 package.

Why this module exists
----------------------
The G4Q corpus snapshot (`_g4q_out/corpus_units.json`) stores only
`kind / article_number / clause_number / point_number / id / text`.
It has **no title field**, so a `/title` reference such as
`168:A-9/title` used to fall back to the article's *entire body text*
in the review sheets — which is exactly the "mapping /title must return the
real field title, not the whole article text" defect.

The authoritative title lives in the structured `law.json`
(`<doc>/structured/law.json`, article node `title`). This module reads it
read-only and exposes:

  * `article_title(ref)`      -> the real article title (never the body)
  * `document_title(doc_id)`  -> the real document title
  * `title_source(ref)`       -> where the title came from (provenance)

Nothing here writes to the corpus or to the storage artifacts.
"""
from __future__ import annotations

import json
import sys
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(Path(__file__).resolve().parent))

import provision_ids as P  # noqa: E402

#: candidate locations of the structured law.json, most recent first
LAW_JSON_CANDIDATES = (
    "codex_reports/artifacts/07K21/after/storage/{doc}/structured/law.json",
    "codex_reports/artifacts/07K21/after/storage/{doc}/structured/versions/07G2-canonical-v1/law.json",
    "codex_reports/artifacts/07K2/final/storage/{doc}/structured/law.json",
    "codex_reports/artifacts/07G2/after_ready/storage/{doc}/structured/law.json",
)

#: the frozen v1 Golden file — a fallback source of titles
V1_FREEZE = ROOT / "evaluation" / "golden" / "v1" / "07K4_GOLDEN_13_FREEZE.json"


@lru_cache(maxsize=8)
def _law_json(doc_id: str) -> dict | None:
    for rel in LAW_JSON_CANDIDATES:
        p = ROOT / rel.format(doc=doc_id)
        if p.is_file():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError):
                continue
    return None


@lru_cache(maxsize=8)
def _article_titles(doc_id: str) -> dict[str, str]:
    """{article_number: title} for one document."""
    law = _law_json(doc_id)
    if not law:
        return {}
    titles: dict[str, str] = {}
    seen: set[int] = set()

    def walk(node: object) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key == "articles" and isinstance(value, list):
                    for art in value:
                        if not isinstance(art, dict):
                            continue
                        num = art.get("number")
                        title = art.get("title")
                        if num is None or not title:
                            continue
                        try:
                            n = int(str(num).strip())
                        except (TypeError, ValueError):
                            continue
                        if n in seen:
                            continue
                        seen.add(n)
                        titles[str(n)] = str(title)
                walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(law.get("chapters") or [])
    return titles


@lru_cache(maxsize=8)
def _document_title(doc_id: str) -> str:
    law = _law_json(doc_id)
    if law:
        title = (law.get("document") or {}).get("title")
        if title:
            return str(title)
    return ""


@lru_cache(maxsize=1)
def _v1_title_passages() -> dict[str, dict]:
    """{provision_id: passage} for the title passages of the frozen v1 set."""
    out: dict[str, dict] = {}
    if not V1_FREEZE.is_file():
        return out
    freeze = json.loads(V1_FREEZE.read_text(encoding="utf-8"))
    for case in freeze.get("cases") or []:
        for passage in case.get("exact_required_passages") or []:
            if passage.get("field") != "title":
                continue
            pid = passage.get("provision_id")
            if pid and pid not in out:
                out[pid] = passage
    return out


def document_title(doc_id: str) -> str:
    """The real document title (e.g. the decree name)."""
    return _document_title(doc_id)


def title_source(ref: str) -> str:
    """Where the title for this ref comes from: 'law.json' or 'golden-v1'."""
    pid = P.resolve(ref)
    if not pid:
        if (ref or "").endswith("DOC/title"):
            prefix = (ref or "").split(":")[0]
            doc_id = P.DOC_PREFIX.get(prefix)
            if doc_id and _document_title(doc_id):
                return "law.json"
        return ""
    doc_id = pid.split("-A-")[0] if "-A-" in pid else pid
    num = pid.split("-A-")[1].split("-")[0] if "-A-" in pid else None
    if num and num in _article_titles(doc_id):
        return "law.json"
    if pid in _v1_title_passages():
        return "golden-v1"
    return ""


def article_title(ref: str) -> str:
    """Return the *title* of an article — never the whole article body.

    Raises KeyError when no real title can be sourced, so a caller can never
    silently substitute body text for a title.
    """
    pid = P.resolve(ref)
    if not pid:
        # `236:DOC/title` — the decree as a whole. The article resolver
        # returns None for this marker, so resolve it to the document id.
        if (ref or "").endswith("DOC/title"):
            prefix = (ref or "").split(":")[0]
            doc_id = P.DOC_PREFIX.get(prefix)
            if doc_id:
                pid = doc_id
        if not pid:
            raise KeyError(f"unresolvable title reference: {ref!r}")

    if "-A-" in pid:
        doc_id = pid.split("-A-")[0]
        num = pid.split("-A-")[1].split("-")[0]
        titles = _article_titles(doc_id)
        if num in titles:
            return titles[num]
    else:
        # document-level title (e.g. `236:DOC/title`)
        doc_title = _document_title(pid)
        if doc_title:
            return doc_title

    passage = _v1_title_passages().get(pid)
    if passage and passage.get("text"):
        return str(passage["text"])

    raise KeyError(
        f"no real article title available for {pid!r}; "
        "refusing to substitute the article body text"
    )


def title_passage(ref: str) -> dict:
    """Build an `exact_required_passages` entry for a `/title` reference."""
    pid = P.resolve(ref)
    if not pid:
        raise KeyError(f"unresolvable title reference: {ref!r}")
    title = article_title(ref)
    doc_id = pid.split("-A-")[0] if "-A-" in pid else pid
    return {
        "evidence_ref": ref,
        "provision_id": pid,
        "field": "title",
        "text": title,
        "sha256": __import__("hashlib").sha256(title.encode("utf-8")).hexdigest(),
        "content_sha256": __import__("hashlib").sha256(title.encode("utf-8")).hexdigest(),
        "provenance": {
            "source": title_source(ref),
            "document_id": doc_id,
            "level": "article",
            "provision_id": pid,
            "field": "title",
        },
    }


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    for r in ("168:A-9/title", "168:A-6/title", "151:A-10/title", "151:A-18/title",
              "236:DOC/title", "236:A-17/title", "184:A-27/title"):
        try:
            print(f"{r:18} -> [{title_source(r) or 'NONE':9}] {article_title(r)[:110]!r}")
        except KeyError as exc:
            print(f"{r:18} -> KeyError: {exc}")
