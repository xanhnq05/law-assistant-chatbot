"""Reindex văn bản pháp luật vào Pinecone (dùng lại logic của document-service).

Vì sao cần script này:
    `pinecone_import_service.build_units()` trước đây chỉ duyệt
    `chapter["articles"]` — bỏ qua `chapter["sections"][].articles[]`.
    ⇒ Với Nghị định 168/2024, toàn bộ Điều 6–55 (Chương II, III) nằm trong
      sections ⇒ KHÔNG có vector nào trong Pinecone ⇒ retrieval không bao giờ
      tìm được điều luật xử phạt (Điều 6, 7, 8, 9, 24...).

Script này:
    1. Parse lại file .doc trong `doc_to_test/`.
    2. Xoá toàn bộ vector của document đó trong Pinecone.
    3. Upsert lại toàn bộ units (article + clause) đã sửa.

Usage:
    python services/document-service/scripts/reindex_pinecone.py
    python services/document-service/scripts/reindex_pinecone.py --dry-run
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

# Cho phép chạy trực tiếp file này.
_SERVICE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_SERVICE_DIR))

from dotenv import load_dotenv  # noqa: E402

_BACKEND_DIR = _SERVICE_DIR.parents[1]
for _c in (_SERVICE_DIR / ".env", _BACKEND_DIR / ".env"):
    if _c.exists():
        load_dotenv(_c, override=False)

from app.services.docx_parser import extract_paragraphs_from_files  # noqa: E402
from app.services.legal_structure_parser import ParseMode, parse_document  # noqa: E402
from app.services.pinecone_import_service import (  # noqa: E402
    PineconeImportService,
    build_units,
)

# (file .doc, doc_id trong Neo4j/Pinecone)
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
    parser = argparse.ArgumentParser(description="Reindex law documents into Pinecone.")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Chỉ in ra số lượng unit, không ghi vào Pinecone.",
    )
    args = parser.parse_args()

    svc = PineconeImportService()

    for fname, doc_id in DOCUMENTS:
        doc = _parse(fname, doc_id)
        units = build_units([doc])
        articles = sorted({int(u["article_id"].rsplit("-A-", 1)[-1]) for u in units})
        print(f"\n=== {fname} → {doc_id}")
        print(f"    units={len(units)}  articles={len(articles)}  range={articles[:1]}..{articles[-1:]}")

        if args.dry_run:
            continue

        # Xoá vector cũ của document này rồi upsert lại.
        svc.delete_document(doc_id, namespace="")
        n = svc.import_document(doc, namespace="", batch_size=50)
        print(f"    upserted {n} vectors into Pinecone")

    if not args.dry_run:
        stats = svc.index.describe_index_stats()
        print(f"\nPinecone total vectors: {stats['total_vector_count']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
