"""Seed Neo4j từ file .doc nguồn (dùng lại logic document-service).

Vì sao cần script này:
    Instance Neo4j Aura (2d859af9.databases.neo4j.io) đã bị xoá/sập —
    DNS không còn resolve ⇒ toàn bộ enrichment + expansion của B4 chết,
    context B5 rỗng (chỉ còn vector_id thô).

    Script này parse lại .doc trong `doc_to_test/` rồi MERGE vào Neo4j
    (Document → Chapter → Article → Clause → Point) để dựng lại graph.

Usage:
    python scripts/seed_neo4j.py
    python scripts/seed_neo4j.py --dry-run
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

_SERVICE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SERVICE_DIR))

from dotenv import load_dotenv  # noqa: E402

_BACKEND_DIR = _SERVICE_DIR.parents[1]
for _c in (_SERVICE_DIR / ".env", _BACKEND_DIR / ".env"):
    if _c.exists():
        load_dotenv(_c, override=False)

from app.services.docx_parser import extract_paragraphs_from_files  # noqa: E402
from app.services.legal_structure_parser import ParseMode, parse_document  # noqa: E402
from app.services.neo4j_import_service import Neo4jImportService  # noqa: E402

DOCUMENTS: list[tuple[str, str]] = [
    ("168.2024.NĐ.CP.doc", "D168-2024-ND-CP"),
    ("236.2026.NĐ.CP.doc", "D236-2026-ND-CP"),
]

DOCS_DIR = _SERVICE_DIR / "doc_to_test"


def _parse(fname: str, doc_id: str) -> dict:
    path = DOCS_DIR / fname
    if not path.exists():
        raise FileNotFoundError(path)
    data = path.read_bytes()
    paragraphs = extract_paragraphs_from_files([(data, fname)])
    return parse_document(
        paragraphs,
        doc_id=doc_id,
        mode=ParseMode.ORIGINAL,
        source_filenames=[fname],
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Seed Neo4j from source .doc files.")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    svc = Neo4jImportService()
    svc.ensure_constraints()

    for fname, doc_id in DOCUMENTS:
        doc = _parse(fname, doc_id)
        chapters = doc.get("chapters", []) or []
        n_articles = sum(
            len(c.get("articles") or []) for c in chapters
        ) + sum(
            len(s.get("articles") or [])
            for c in chapters
            for s in (c.get("sections") or [])
        )
        n_points = sum(
            len(cl.get("points") or [])
            for c in chapters
            for a in (c.get("articles") or [])
            for cl in (a.get("clauses") or [])
        ) + sum(
            len(cl.get("points") or [])
            for c in chapters
            for s in (c.get("sections") or [])
            for a in (s.get("articles") or [])
            for cl in (a.get("clauses") or [])
        )
        print(f"\n=== {fname} → {doc_id}")
        print(f"    chapters={len(chapters)} articles={n_articles} points={n_points}")

        if args.dry_run:
            continue

        result = svc.import_document(doc)
        print(f"    imported: {result}")

    # Tổng quan graph
    with svc._driver.session(database=svc._database) as session:
        rows = session.run(
            "MATCH (n) RETURN labels(n)[0] AS label, count(*) AS c ORDER BY label"
        ).data()
    print("\n=== Node counts ===")
    for r in rows:
        print(f"    {r['label']:12} {r['c']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
