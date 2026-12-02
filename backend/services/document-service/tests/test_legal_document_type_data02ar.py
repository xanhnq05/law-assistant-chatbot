import hashlib
import io
import json
from unittest.mock import Mock

from docx import Document
import pytest

from app.schemas.document import DocumentMetadata
from app.services import demo_import, revision_staging
from app.services import document_processing_service as processing
from app.services.cloud_storage import slugify_from_metadata
from app.services.docx_parser import extract_paragraphs_from_files
from app.services.document_metadata_extractor import extract_document_metadata


def metadata(number, year=2024):
    return DocumentMetadata(
        title="Văn bản thử nghiệm",
        document_type="ORIGINAL",
        document_number=number,
        document_year=year,
        issuing_authority="Quốc hội",
        date_enacted="2024-06-27",
        date_effective="2025-01-01",
    )


@pytest.mark.parametrize(
    ("number", "parsed_type", "expected"),
    [
        ("36/2024/QH15", None, "Luật"),
        ("118/2025/QH15", "Luật", "Luật"),
        ("08/2026/QH16", None, "Luật"),
        ("12/2024/QH", None, "Luật"),
        ("194/2025/QH15", "Nghị quyết", "Nghị quyết"),
        ("3/2024/NQ-QH15", "Luật", "Nghị quyết"),
        ("3/NQ-QH15", None, "Nghị quyết"),
        ("168/2024/NĐ-CP", "Luật", "Nghị định"),
        ("151/2024/NĐ-CP", None, "Nghị định"),
        ("184/2025/NĐ-CP", None, "Nghị định"),
        ("236/2026/NĐ-CP", None, "Nghị định"),
        ("4/2024/ND-CP", None, "Nghị định"),
        ("5/2024/TT-BCA", None, "Thông tư"),
        ("5/2024/TTLT-BCA-BTP", None, "Thông tư liên tịch"),
        ("6/2024/QĐ", None, "Quyết định"),
        ("6/QĐ-TTg", None, "Quyết định"),
        ("6/2024/QD-TTG", None, "Quyết định"),
        ("7/2024/PL-UBTVQH", None, "Pháp lệnh"),
        ("8/2024/XX-QH15", None, "Văn bản"),
        ("8/2024/QH15-XX", "Văn bản", "Văn bản"),
        ("8/2024/UNKNOWN", "Thông tư", "Thông tư"),
        ("8/2024/UNKNOWN", "free text", "Văn bản"),
    ],
)
def test_legal_type_from_series_and_source(number, parsed_type, expected):
    supplied = metadata(number)
    assert processing._detect_document_type(supplied, parsed_type=parsed_type) == expected
    assert supplied.document_number == number


@pytest.mark.parametrize("heading", ["NGHỊ QUYẾT", "NGHỊ QUYẾT Văn bản thử nghiệm"])
def test_parser_distinguishes_a_resolution_with_bare_assembly_suffix(heading):
    parsed = extract_document_metadata(
        [{"text": line} for line in ["Số: 194/2025/QH15", heading, "Điều 1. Nội dung"]]
    )
    assert parsed["number"] == "194/2025/QH15"
    assert parsed["type"] == "Nghị quyết"


@pytest.fixture
def law_docx():
    document = Document()
    for line in (
        "QUỐC HỘI",
        "Số: 36/2024/QH15",
        "LUẬT",
        "Văn bản thử nghiệm",
        "Căn cứ thử nghiệm",
        "Chương I",
        "QUY ĐỊNH CHUNG",
        "Điều 1. Nội dung",
        "1. Nội dung khoản thử nghiệm.",
    ):
        document.add_paragraph(line)
    stream = io.BytesIO()
    document.save(stream)
    return stream.getvalue()


def assert_law_identity(canonical):
    assert canonical["schema_version"] == "1.1.0"
    assert canonical["document"]["id"] == "L36-2024-QH15"
    assert canonical["document"]["number"] == "36/2024/QH15"
    assert canonical["document"]["type"] == "Luật"
    assert canonical["chapters"][0]["articles"][0]["clauses"][0]["id"] == "L36-2024-QH15-A-1-K1"


def test_demo_import_passes_canonical_law_to_serving_writer(monkeypatch, law_docx):
    class ReachedServingWrite(Exception):
        pass

    storage = Mock()
    original_repo = Mock()
    original_repo.upload_original.return_value = {"supabase_path": "fake/original/law.docx"}
    serving_repo = Mock()
    serving_repo.save_law.side_effect = ReachedServingWrite
    monkeypatch.setattr(demo_import, "require_enabled", Mock())
    monkeypatch.setattr(demo_import, "_set_status", Mock())
    monkeypatch.setattr(demo_import, "CloudStorage", lambda bucket: storage)
    monkeypatch.setattr(demo_import, "OriginalFileRepository", lambda bucket: original_repo)
    monkeypatch.setattr(demo_import, "DocumentRepository", lambda bucket: serving_repo)
    monkeypatch.setattr(demo_import, "verify_storage_readback", lambda storage, key, payload: {"size_bytes": len(payload)})

    supplied = metadata("36/2024/QH15")
    owner = slugify_from_metadata(supplied)
    with pytest.raises(ReachedServingWrite):
        demo_import.run_demo_import(law_id=owner, revision_id="fixture", metadata=supplied,
                                    originals=[{"filename": "law.docx", "content": law_docx}], user_id="fixture")
    saved_owner, canonical = serving_repo.save_law.call_args.args
    assert saved_owner == owner == "L36-2024-QH15"
    assert_law_identity(canonical)
    assert json.loads(storage.upload_bytes.call_args.args[1]) == canonical


def test_legacy_processing_passes_canonical_law_to_serving_writer(monkeypatch, law_docx):
    originals, serving = Mock(), Mock()
    originals.list_originals.return_value = ["law.docx"]
    originals.download.return_value = law_docx
    serving.save_law.return_value = ""
    monkeypatch.setattr(processing, "get_documents_collection", Mock())
    monkeypatch.setattr(processing, "_log_processing", Mock())
    monkeypatch.setattr(processing, "_import_neo4j_safe", Mock(return_value={"skipped": True}))
    monkeypatch.setattr(processing, "_import_pinecone_safe", Mock(return_value={"skipped": True}))

    supplied = metadata("36/2024/QH15")
    owner = slugify_from_metadata(supplied)
    result = processing.process_document_from_cloud(doc_id=owner, law_id=owner, metadata=supplied,
                                                     cs=Mock(), file_repo=originals, doc_repo=serving)
    assert result["success"] is True
    assert_law_identity(serving.save_law.call_args.args[1])


@pytest.mark.parametrize("supplied_number", ["36/2024/QH15", "37/2024/QH15"])
def test_revision_staging_classifies_or_rejects_conflicting_number(monkeypatch, law_docx, supplied_number):
    supplied = metadata(supplied_number)
    owner = slugify_from_metadata(supplied)
    storage = Mock()
    storage.download_bytes.return_value = law_docx
    monkeypatch.setattr(revision_staging, "CloudStorage", lambda bucket: storage)
    record = {
        "_id": "fixture",
        "law_id": owner,
        "bucket": "fixture",
        "metadata": supplied.model_dump(mode="json"),
        "files": [{"filename": "law.docx", "supabase_path": f"{owner}/revisions/fixture/original/0",
                   "size_bytes": len(law_docx), "sha256": hashlib.sha256(law_docx).hexdigest()}],
    }

    if supplied_number == "37/2024/QH15":
        with pytest.raises(ValueError, match="METADATA_CONFLICT"):
            revision_staging.pinned_document(record)
    else:
        canonical, _ = revision_staging.pinned_document(record)
        assert_law_identity(canonical)


def test_canonical_type_preserves_recognized_heading_when_number_has_no_series(law_docx):
    paragraphs = extract_paragraphs_from_files([(law_docx, "law.docx")])
    parsed = extract_document_metadata(paragraphs)
    assert processing._detect_document_type(metadata("36/2024/UNKNOWN"), parsed_type=parsed["type"]) == "Luật"
