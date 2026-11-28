"""Synthetic offline regressions; markers are not legal quotations."""
from __future__ import annotations
import copy
import io
import json
from pathlib import Path
from unittest.mock import Mock
import pytest
from app.schemas.document import DocumentMetadata
from app.services import document_processing_service as processing
from app.services.docx_parser import Paragraph, extract_paragraphs
from app.services.document_metadata_extractor import extract_document_metadata
from app.services.legal_structure_parser import LegalStructureParser, parse_document

MODES = ["original", "amendment"]

def paragraphs(lines):
    return [Paragraph(text, "synthetic.docx", 0) for text in lines]

def parse(lines, mode="original"):
    return parse_document(paragraphs(lines), "D-SYNTHETIC", mode, ["synthetic.docx"])

def articles(doc):
    return [a for ch in doc["chapters"] for a in
            [*ch["articles"], *(a for s in ch["sections"] for a in s["articles"])]]

def complete(doc):
    doc = copy.deepcopy(doc)
    doc["document"].update({"number": "1/2020/NĐ-CP", "title": "SYNTHETIC", "type": "Nghị định",
        "status": "active", "date_enacted": "2020-01-01", "date_effective": "2020-01-02",
        "issuing_authority": "SYNTHETIC"})
    return doc

@pytest.mark.parametrize("mode", MODES)
def test_article_lead_clause_and_point_survive_once(mode):
    doc = parse(["Điều 1. SYNTHETIC_TITLE", "SYNTHETIC_LEAD", "1. SYNTHETIC_CLAUSE", "a) SYNTHETIC_POINT"], mode)
    article = articles(doc)[0]
    for marker in ["SYNTHETIC_LEAD", "SYNTHETIC_CLAUSE", "SYNTHETIC_POINT"]:
        assert article["text"].count(marker) == 1
    assert len(article["clauses"]) == 1
    assert article["clauses"][0]["number"] == "1"
    assert len(article["clauses"][0]["points"]) == (1 if mode == "original" else 0)
    processing.validate_document_json(complete(doc))

@pytest.mark.parametrize("mode", MODES)
def test_article_without_clause_does_not_invent_a_clause(mode):
    article = articles(parse(["Điều 1. SYNTHETIC_TITLE", "SYNTHETIC_BODY", "SYNTHETIC_BODY_CONTINUED"], mode))[0]
    assert article["text"] == "SYNTHETIC_BODY\nSYNTHETIC_BODY_CONTINUED"
    assert article["clauses"] == []

def test_multiple_points_and_continuations_keep_their_owners_and_order():
    article = articles(parse(["Điều 1. SYNTHETIC_TITLE", "SYNTHETIC_LEAD", "SYNTHETIC_LEAD_LINE2",
        "1. SYNTHETIC_CLAUSE", "SYNTHETIC_CLAUSE_LINE2", "a) SYNTHETIC_POINT_A", "SYNTHETIC_POINT_A_LINE2",
        "b) SYNTHETIC_POINT_B", "SYNTHETIC_POINT_B_LINE2", "2. SYNTHETIC_CLAUSE_TWO", "SYNTHETIC_CLAUSE_TWO_LINE2"]))[0]
    first, second = article["clauses"]
    assert first["text"] == "SYNTHETIC_CLAUSE\nSYNTHETIC_CLAUSE_LINE2"
    assert first["points"][0]["text"] == "SYNTHETIC_POINT_A\nSYNTHETIC_POINT_A_LINE2"
    assert first["points"][1]["text"] == "SYNTHETIC_POINT_B\nSYNTHETIC_POINT_B_LINE2"
    assert second["text"] == "SYNTHETIC_CLAUSE_TWO\nSYNTHETIC_CLAUSE_TWO_LINE2"
    assert article["text"] == ("SYNTHETIC_LEAD\nSYNTHETIC_LEAD_LINE2\n1. SYNTHETIC_CLAUSE\nSYNTHETIC_CLAUSE_LINE2\n"
        "a) SYNTHETIC_POINT_A\nSYNTHETIC_POINT_A_LINE2\nb) SYNTHETIC_POINT_B\nSYNTHETIC_POINT_B_LINE2\n"
        "2. SYNTHETIC_CLAUSE_TWO\nSYNTHETIC_CLAUSE_TWO_LINE2")

@pytest.mark.parametrize("mode", MODES)
def test_multiline_paragraphs_have_the_same_structure_as_separate_lines(mode):
    lines = ["Điều 1. SYNTHETIC_TITLE", "SYNTHETIC_LEAD", "1. SYNTHETIC_CLAUSE", "a) SYNTHETIC_POINT", "SYNTHETIC_CONTINUATION"]
    assert parse(["\n".join(lines)], mode) == parse(lines, mode)

def test_short_body_lines_are_preserved():
    article = articles(parse(["Điều 1. SYNTHETIC_TITLE", "x", "1. SYNTHETIC_CLAUSE", "y"]))[0]
    assert article["text"] == "x\n1. SYNTHETIC_CLAUSE\ny"

@pytest.mark.parametrize("mode", MODES)
def test_repeated_serialization_and_build_text_are_idempotent(mode):
    parser = LegalStructureParser("D-SYNTHETIC", mode, ["synthetic.docx"])
    parser.feed_paragraphs(paragraphs(["Điều 1. SYNTHETIC_TITLE", "SYNTHETIC_LEAD", "1. SYNTHETIC_CLAUSE", "a) SYNTHETIC_POINT"]))
    article = parser.chapters[0].articles[0]
    assert article.build_text() == article.build_text()
    first = json.dumps(parser.build_document_dict(), ensure_ascii=False)
    assert first == json.dumps(parser.build_document_dict(), ensure_ascii=False)
    assert articles(json.loads(first))[0]["text"].count("SYNTHETIC_LEAD") == 1

@pytest.mark.parametrize("mode", MODES)
def test_same_clause_and_point_numbers_in_different_articles_are_unique(mode):
    doc = parse(["Điều 1. SYNTHETIC_ONE", "1. SYNTHETIC_C1", "a) SYNTHETIC_P1",
                 "Điều 2. SYNTHETIC_TWO", "1. SYNTHETIC_C2", "a) SYNTHETIC_P2"], mode)
    first, second = articles(doc)
    assert first["id"] == "D-SYNTHETIC-A-1"
    assert second["id"] == "D-SYNTHETIC-A-2"
    assert first["clauses"][0]["id"] == "D-SYNTHETIC-A-1-K1"
    assert second["clauses"][0]["id"] == "D-SYNTHETIC-A-2-K1"
    assert first["clauses"][0]["number"] == second["clauses"][0]["number"] == "1"
    if mode == "original":
        assert first["clauses"][0]["points"][0]["id"] == "D-SYNTHETIC-A-1-K1-Pa"
        assert second["clauses"][0]["points"][0]["id"] == "D-SYNTHETIC-A-2-K1-Pa"

@pytest.mark.parametrize("mode", MODES)
@pytest.mark.parametrize("lines", [
    ["Điều 1. SYNTHETIC_ONE", "Điều 1. SYNTHETIC_OTHER"],
    ["Điều 1. SYNTHETIC_ONE", "1. SYNTHETIC_C1", "1. SYNTHETIC_C2"],
    ["Điều 1. SYNTHETIC_ONE", "1. SYNTHETIC_SAME", "1. SYNTHETIC_SAME"],
])
def test_ambiguous_duplicate_provisions_raise_validation_instead_of_suffix(lines, mode):
    with pytest.raises(ValueError, match="DUPLICATE_ID"):
        parse(lines, mode)

def test_duplicate_points_raise_validation():
    with pytest.raises(ValueError, match="DUPLICATE_ID"):
        parse(["Điều 1. SYNTHETIC", "1. SYNTHETIC_CLAUSE", "a) SYNTHETIC_FIRST", "a) SYNTHETIC_SECOND"])

@pytest.mark.parametrize("lines,code", [(["1. SYNTHETIC_ORPHAN"], "ORPHAN_CLAUSE"),
    (["Điều 1. SYNTHETIC", "a) SYNTHETIC_ORPHAN"], "ORPHAN_POINT")])
def test_orphan_provisions_fail_without_inventing_or_discarding_structure(lines, code):
    with pytest.raises(ValueError, match=code):
        parse(lines)

@pytest.mark.parametrize("node_type", ["article", "clause", "point"])
def test_document_validator_rejects_duplicate_ids_in_existing_json(node_type):
    doc = complete(parse(["Điều 1. SYNTHETIC", "1. SYNTHETIC_CLAUSE", "a) SYNTHETIC_POINT"]))
    article = articles(doc)[0]
    collection = {"article": doc["chapters"][0]["articles"], "clause": article["clauses"], "point": article["clauses"][0]["points"]}[node_type]
    duplicate = copy.deepcopy(collection[0])
    duplicate["text"] = "SYNTHETIC_DIFFERENT_TEXT"
    collection.append(duplicate)
    with pytest.raises(ValueError, match="DUPLICATE_ID"):
        processing.validate_document_json(doc)

def test_document_validator_rejects_wrong_parent_link():
    doc = complete(parse(["Điều 1. SYNTHETIC", "1. SYNTHETIC_CLAUSE"]))
    articles(doc)[0]["clauses"][0]["article_id"] = "D-OTHER-A-9"
    with pytest.raises(ValueError, match="PARENT_MISMATCH"):
        processing.validate_document_json(doc)

@pytest.mark.parametrize("mode", MODES)
def test_chapter_transition_resets_section_owner(mode):
    doc = parse(["Chương I", "Mục 1", "Điều 1. SYNTHETIC_ONE", "1. SYNTHETIC_C1",
                 "Chương II", "Điều 2. SYNTHETIC_TWO", "1. SYNTHETIC_C2"], mode)
    first, second = doc["chapters"]
    assert [a["number"] for a in first["sections"][0]["articles"]] == ["1"]
    assert [a["number"] for a in second["articles"]] == ["2"]
    assert second["articles"][0]["section_id"] is None
    assert second["articles"][0]["chapter_id"] == second["id"]

def test_roman_chapter_nine_is_a_boundary():
    doc = parse(["Chương VIII", "Điều 1. SYNTHETIC_ONE", "Chương IX", "Điều 2. SYNTHETIC_TWO"])
    assert [c["number"] for c in doc["chapters"]] == ["VIII", "IX"]

@pytest.mark.parametrize("mode", MODES)
@pytest.mark.xfail(strict=True, reason="Appendix storage requires a user-approved policy; schema 1.1.0 has no appendix field")
def test_appendix_boundary_requires_explicit_handling(mode):
    with pytest.raises(ValueError, match="APPENDIX_UNSUPPORTED"):
        parse(["Điều 1. SYNTHETIC_LAST_ARTICLE", "SYNTHETIC_BODY", "PHỤ LỤC I", "SYNTHETIC_APPENDIX"], mode)

@pytest.fixture
def pipeline(monkeypatch):
    collection, file_repo, doc_repo = Mock(), Mock(), Mock()
    file_repo.list_originals.return_value = ["synthetic.docx"]
    file_repo.download.return_value = b"SYNTHETIC_BYTES"
    doc_repo.save_law.return_value = ""
    monkeypatch.setattr(processing, "get_documents_collection", lambda: collection)
    monkeypatch.setattr(processing, "_log_processing", Mock())
    neo, pine = Mock(return_value={"enabled": False, "skipped": True}), Mock(return_value={"enabled": False, "skipped": True})
    monkeypatch.setattr(processing, "_import_neo4j_safe", neo)
    monkeypatch.setattr(processing, "_import_pinecone_safe", pine)
    def run(lines, **overrides):
        supplied = dict(title="SYNTHETIC_TITLE", document_type="ORIGINAL", document_number="1/2020/NĐ-CP",
            document_year=2020, date_enacted="2020-01-01", date_effective="2020-01-02", issuing_authority="SYNTHETIC")
        supplied.update(overrides)
        monkeypatch.setattr(processing, "extract_paragraphs_from_files", lambda data: paragraphs(lines))
        result = processing.process_document_from_cloud(doc_id="D-SYNTHETIC", law_id="D-SYNTHETIC",
            metadata=DocumentMetadata(**supplied), cs=Mock(), file_repo=file_repo, doc_repo=doc_repo)
        return result, doc_repo, neo, pine, collection
    return run

METADATA_LINES = ["Số: 1/2020/NĐ-CP", "Hà Nội, ngày 01 tháng 01 năm 2020", "NGHỊ ĐỊNH", "SYNTHETIC_TITLE",
    "Căn cứ SYNTHETIC", "Điều 1. SYNTHETIC", "1. SYNTHETIC_CLAUSE",
    "Nghị định này có hiệu lực thi hành từ ngày 02 tháng 01 năm 2020."]

@pytest.mark.parametrize("overrides", [{"document_number": "2/2020/NĐ-CP"},
    {"date_enacted": "2019-12-31"}, {"date_effective": "2020-01-03"}])
def test_conflicting_form_metadata_fails_before_save_or_import(pipeline, overrides):
    result, repo, neo, pine, coll = pipeline(METADATA_LINES, **overrides)
    assert result["success"] is False
    assert result["status"] == "FAILED"
    assert "METADATA_CONFLICT" in result["message"]
    repo.save_law.assert_not_called()
    neo.assert_not_called()
    pine.assert_not_called()
    assert coll.update_one.call_args.args[1]["$set"]["status"] == "FAILED"

@pytest.mark.parametrize("lines", [METADATA_LINES, ["Điều 1. SYNTHETIC", "1. SYNTHETIC_CLAUSE"]])
def test_matching_or_unavailable_extracted_metadata_keeps_form_without_inference(pipeline, lines):
    result, repo, _, _, _ = pipeline(lines)
    assert result["success"] is True
    saved = repo.save_law.call_args.args[1]["document"]
    assert saved["number"] == "1/2020/NĐ-CP"
    assert saved["date_enacted"] == "2020-01-01"
    assert saved["date_effective"] == "2020-01-02"

def test_effective_date_in_body_is_not_assumed_to_be_enactment_date():
    meta = extract_document_metadata(paragraphs(["Số: 1/2020/NĐ-CP", "Điều 1. SYNTHETIC",
        "Nghị định này có hiệu lực thi hành từ ngày 02 tháng 01 năm 2020."]))
    assert "date_enacted" not in meta
    assert meta["date_effective"] == "2020-01-02"

def test_document_number_with_qh_digits_is_not_truncated():
    assert extract_document_metadata(paragraphs(["Số: 1/2020/QH15"]))["number"] == "1/2020/QH15"

@pytest.mark.parametrize("text", ["Hà Nội, ngày 31 tháng 02 năm 2020",
    "Nghị định này có hiệu lực thi hành từ ngày 31 tháng 02 năm 2020."])
def test_invalid_extracted_calendar_date_is_reported_without_repair(text):
    with pytest.raises(ValueError, match="INVALID_METADATA_DATE"):
        extract_document_metadata(paragraphs([text]))

def test_docx_tables_are_extracted_in_document_order():
    import docx
    doc = docx.Document()
    doc.add_paragraph("Điều 1. SYNTHETIC_ONE")
    doc.add_table(rows=1, cols=1).cell(0, 0).text = "SYNTHETIC_TABLE_BODY"
    doc.add_paragraph("Điều 2. SYNTHETIC_TWO")
    doc.add_paragraph("SYNTHETIC_SECOND_BODY")
    stream = io.BytesIO()
    doc.save(stream)
    extracted = extract_paragraphs(stream.getvalue(), "synthetic.docx")
    assert [p.text for p in extracted] == ["Điều 1. SYNTHETIC_ONE", "SYNTHETIC_TABLE_BODY", "Điều 2. SYNTHETIC_TWO", "SYNTHETIC_SECOND_BODY"]
    first, second = articles(parse_document(extracted, "D-SYNTHETIC"))
    assert first["text"] == "SYNTHETIC_TABLE_BODY"
    assert second["text"] == "SYNTHETIC_SECOND_BODY"

def test_pdf_page_lines_reach_article_clause_and_point_structure():
    import pymupdf
    font = next((p for p in [Path("C:/Windows/Fonts/arial.ttf"),
        Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")] if p.is_file()), None)
    if font is None:
        pytest.skip("A local Unicode font is required to generate this synthetic PDF")
    pdf = pymupdf.open()
    page = pdf.new_page()
    page.insert_font(fontname="vietnamese", fontfile=str(font))
    page.insert_text((40, 60), "Điều 1. SYNTHETIC_TITLE\nSYNTHETIC_LEAD\n1. SYNTHETIC_CLAUSE\na) SYNTHETIC_POINT", fontname="vietnamese", fontsize=12)
    data = pdf.tobytes()
    pdf.close()
    doc = parse_document(extract_paragraphs(data, "synthetic.pdf"), "D-SYNTHETIC")
    article = articles(doc)[0]
    assert article["text"].count("SYNTHETIC_LEAD") == 1
    assert article["clauses"][0]["points"][0]["text"] == "SYNTHETIC_POINT"
