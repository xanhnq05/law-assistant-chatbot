"""TASK 02: synthetic legal-shaped instructions, never legal ground truth."""
from __future__ import annotations
import copy
import importlib
import json
from unittest.mock import Mock

import pytest
from app.services import amendment_detection_service as detector
from app.services import document_processing_service as processing
from app.services.cloud_storage.repository import DocumentRepository
from app.schemas.document import DocumentMetadata
from app.services.docx_parser import Paragraph
from app.services.legal_structure_parser import parse_document

SOURCE = "D2-2020-ND-CP"
TARGET = "D1-2020-ND-CP"
OTHER = "D3-2020-ND-CP"
NUMBER = "1/2020/NĐ-CP"


def law(doc_id=TARGET, number=NUMBER, article_numbers=("3", "4", "3a")):
    doc = {"document": {"id": doc_id, "number": number}, "chapters": []}
    ch = {"id": doc_id + "-CH-I", "document_id": doc_id, "number": "I", "title": "SYNTHETIC", "articles": [], "sections": []}
    doc["chapters"].append(ch)
    for n in article_numbers:
        aid = doc_id + "-A-" + n
        cid = aid + "-K1"
        ch["articles"].append({"id": aid, "document_id": doc_id, "chapter_id": ch["id"], "section_id": None,
            "number": n, "title": "SYNTHETIC", "text": "SYNTHETIC", "clauses": [
                {"id": cid, "document_id": doc_id, "article_id": aid, "number": "1", "text": "SYNTHETIC", "points": [
                    {"id": cid + "-Pđ", "document_id": doc_id, "clause_id": cid, "number": "đ", "text": "SYNTHETIC"}]}]})
    return doc


def amendment(title=None, lines=()):
    title = title or f"Sửa đổi Điều 3 Nghị định số {NUMBER}"
    doc = parse_document([Paragraph(t, "synthetic.docx", 0) for t in ["Điều 1. " + title, *lines]], SOURCE, "amendment", ["synthetic.docx"])
    doc["document"]["number"] = "2/2020/NĐ-CP"
    return doc


def detect(doc, **kwargs):
    return detector.detect_relationships(parsed_doc=doc, target_doc_id=TARGET, source_doc_id=SOURCE, **kwargs)


def contracts(records, source, targets=None, configured=None):
    module = importlib.import_module("app.services.relationship_contracts")
    return module.build_relationship_contracts(records, source_document=source,
        target_documents={TARGET: law()} if targets is None else targets,
        metadata_target_id=TARGET, configured_target_ids=configured or [TARGET])


def record(source=None, target=None, operation="AMENDS"):
    return {"source": source or {"document_id": SOURCE, "article_id": "1"},
        "target": target or {"document_id": TARGET, "article_id": "3"},
        "type": operation, "description": "SYNTHETIC", "confidence": 0.85, "detected_at": "2020-01-01T00:00:00+00:00"}


def memory_repo(initial=None):
    state = copy.deepcopy(initial or {})
    repo = DocumentRepository(Mock())
    repo.load_relationships = lambda key: copy.deepcopy(state.get(key, {"law_id": key, "incoming": [], "outgoing": []}))
    repo.save_relationships = lambda key, value, **kw: state.__setitem__(key, copy.deepcopy(value))
    return repo, state


@pytest.mark.parametrize("target_text,target_id", [("Điều 3", TARGET + "-A-3"),
    ("khoản 1 Điều 3", TARGET + "-A-3-K1"), ("điểm đ khoản 1 Điều 3a", TARGET + "-A-3a-K1-Pđ")])
def test_detector_to_canonical_preserves_exact_article_clause_point_targets(target_text, target_id):
    doc = amendment(f"Sửa đổi {target_text} Nghị định số {NUMBER}")
    found = detect(doc)
    assert len(found) == 1
    assert found[0]["source"]["article_id"] == SOURCE + "-A-1"
    result = contracts(found, doc)
    assert result["counts"]["valid"] == 1
    edge = result["canonical"][0]["relationships"][0]
    assert edge["source_ref"] == SOURCE + "-A-1"
    assert edge["target_ref"] == target_id
    assert edge["type"] == "AMENDS"


@pytest.mark.parametrize("verb,operation", [("Sửa đổi", "AMENDS"), ("Bổ sung", "ADDS"),
    ("Thay thế", "REPLACES"), ("Bãi bỏ", "REPEALS")])
def test_all_four_operations_and_no_fake_clause(verb, operation):
    doc = amendment(f"{verb} Điều 3 Nghị định số {NUMBER}")
    assert doc["chapters"][0]["articles"][0]["clauses"] == []
    result = contracts(detect(doc), doc)
    assert result["counts"]["valid"] == 1
    assert result["canonical"][0]["relationships"][0]["type"] == operation


def test_operation_is_determined_per_clause_instead_of_inherited_for_every_clause():
    doc = amendment("Sửa đổi một số điều", [f"1. Sửa đổi khoản 1 Điều 3 Nghị định số {NUMBER}",
        f"2. Bãi bỏ khoản 1 Điều 4 Nghị định số {NUMBER}"])
    found = detect(doc)
    assert [r["type"] for r in found] == ["AMENDS", "REPEALS"]
    result = contracts(found, doc)
    assert result["counts"]["valid"] == 2
    assert [r["source_ref"] for r in result["canonical"][0]["relationships"]] == [SOURCE + "-A-1-K1", SOURCE + "-A-1-K2"]


def test_point_source_is_preserved_only_when_a_real_point_node_exists():
    doc = law(SOURCE, "2/2020/NĐ-CP", ("1",))
    art = doc["chapters"][0]["articles"][0]
    art["clauses"][0]["points"][0]["text"] = f"Sửa đổi điểm đ khoản 1 Điều 3 Nghị định số {NUMBER}"
    found = detect(doc)
    assert len(found) == 1
    result = contracts(found, doc)
    edge = result["canonical"][0]["relationships"][0]
    assert edge["source_ref"] == SOURCE + "-A-1-K1-Pđ"
    assert edge["target_ref"] == TARGET + "-A-3-K1-Pđ"


@pytest.mark.parametrize("endpoint", [{"document_id": TARGET, "ref": "A3.K1.Pđ"},
    {"document_id": TARGET, "ref": TARGET + "-A-3-K1-Pđ"},
    {"document_id": TARGET, "article_id": "3", "clause_id": "1", "point_id": "đ"},
    {"document_id": TARGET, "article_id": TARGET + "-A-3", "clause_id": TARGET + "-A-3-K1", "point_id": TARGET + "-A-3-K1-Pđ"}])
def test_full_short_and_legacy_object_references_resolve_to_actual_nodes(endpoint):
    doc = amendment(f"Sửa đổi điểm đ khoản 1 Điều 3 Nghị định số {NUMBER}")
    result = contracts([record(target=endpoint)], doc)
    assert result["counts"]["valid"] == 1
    assert result["canonical"][0]["relationships"][0]["target_ref"] == TARGET + "-A-3-K1-Pđ"


@pytest.mark.parametrize("target,code", [({"document_id": TARGET}, "MISSING_TARGET_REFERENCE"),
    ({"document_id": TARGET, "ref": "invalid"}, "INVALID_TARGET_REFERENCE"),
    ({"document_id": TARGET, "ref": "A99"}, "TARGET_NODE_NOT_FOUND"),
    ({"document_id": OTHER, "ref": "A3"}, "TARGET_DOCUMENT_MISMATCH")])
def test_missing_invalid_nonexistent_and_mismatched_targets_are_reported(target, code):
    result = contracts([record(target=target)], amendment())
    assert result["counts"]["valid"] == 0
    assert code in result["items"][0]["codes"]
    assert "REQUIRES_REVIEW" in result["items"][0]["codes"]
    assert result["canonical"] == []


def test_unavailable_target_json_does_not_invent_a_verified_target_id():
    result = contracts(detect(amendment()), amendment(), targets={})
    assert result["counts"]["unresolved"] == 1
    assert "UNVERIFIED_TARGET" in result["items"][0]["codes"]
    assert result["items"][0].get("target_ref") is None
    assert result["canonical"] == []


def test_metadata_alone_cannot_verify_the_target_even_if_json_exists():
    doc = amendment("Sửa đổi Điều 3")
    result = contracts(detect(doc), doc)
    assert result["counts"]["unresolved"] == 1
    assert "UNVERIFIED_TARGET_DOCUMENT" in result["items"][0]["codes"]


def test_source_text_citation_conflicting_with_configured_target_requires_review():
    doc = amendment("Sửa đổi Điều 3 Nghị định số 99/2020/NĐ-CP")
    result = contracts(detect(doc), doc)
    assert result["counts"]["valid"] == 0
    assert "TARGET_DOCUMENT_MISMATCH" in result["items"][0]["codes"]


def test_candidate_target_scope_must_match_the_actual_operative_source_text():
    result = contracts([record(target={"document_id": TARGET, "article_id": "4"})], amendment())
    assert result["counts"]["valid"] == 0
    assert "TARGET_REFERENCE_MISMATCH" in result["items"][0]["codes"]


def test_missing_source_node_is_not_fabricated():
    result = contracts([record(source={"document_id": SOURCE, "ref": "A99"})], amendment())
    assert "SOURCE_NODE_NOT_FOUND" in result["items"][0]["codes"]
    assert result["canonical"] == []


def test_duplicate_actual_id_with_different_article_numbers_is_ambiguous():
    target = law()
    target["chapters"][0]["articles"][1]["id"] = target["chapters"][0]["articles"][0]["id"]
    # Keep ownership consistent so the ambiguity is the duplicated actual ID.
    target["chapters"][0]["articles"][1]["clauses"][0]["article_id"] = target["chapters"][0]["articles"][0]["id"]
    result = contracts([record()], amendment(), targets={TARGET: target})
    assert result["counts"]["valid"] == 0
    assert "AMBIGUOUS_TARGET_NODE" in result["items"][0]["codes"]


def test_malformed_local_target_ownership_is_not_verified():
    target = law()
    target["chapters"][0]["articles"][0]["clauses"][0]["article_id"] = "WRONG_PARENT"
    result = contracts([record()], amendment(), targets={TARGET: target})
    assert result["counts"]["valid"] == 0
    assert "TARGET_DOCUMENT_INVALID" in result["items"][0]["codes"]


def test_ambiguous_node_and_multiple_target_references_are_not_silently_selected():
    target = law()
    target["chapters"][0]["articles"].append(copy.deepcopy(target["chapters"][0]["articles"][0]))
    result = contracts([record()], amendment(), targets={TARGET: target})
    assert result["counts"]["ambiguous"] == 1
    doc = amendment(f"Sửa đổi Điều 3 và Điều 4 Nghị định số {NUMBER}")
    result = contracts(detect(doc), doc)
    assert result["counts"]["ambiguous"] == 1


def test_operative_instruction_without_target_reference_is_retained_as_invalid_candidate():
    doc = amendment("Sửa đổi quy định SYNTHETIC")
    found = detect(doc)
    assert len(found) == 1
    result = contracts(found, doc)
    assert result["counts"]["invalid"] == 1


def test_multiple_explicit_target_documents_are_grouped_without_rewriting_metadata_target():
    targets = {TARGET: law(), OTHER: law(OTHER, "3/2020/NĐ-CP")}
    doc = amendment("Sửa đổi một số điều", [f"1. Sửa đổi Điều 3 Nghị định số {NUMBER}",
        "2. Bãi bỏ Điều 4 Nghị định số 3/2020/NĐ-CP"])
    found = detect(doc, target_documents=targets)
    result = contracts(found, doc, targets=targets, configured=[TARGET, OTHER])
    assert result["counts"]["valid"] == 2
    assert {b["target_document"] for b in result["canonical"]} == {TARGET, OTHER}


def test_schema_validation_rejects_bad_canonical_payload_in_both_public_validators():
    payload = {"source_document": SOURCE, "target_document": TARGET,
        "relationships": [{"type": "AMENDS", "source_ref": SOURCE + "-A-1"}]}
    for validate in [detector.validate_relationship_json, processing.validate_relationship_json]:
        with pytest.raises(ValueError):
            validate(payload)


def test_canonical_and_storage_json_roundtrip_keep_distinct_contracts():
    doc = amendment()
    result = contracts(detect(doc), doc)
    canonical = json.loads(json.dumps(result["canonical"][0], ensure_ascii=False))
    detector.validate_relationship_json(canonical)
    processing.validate_relationship_json(canonical)
    repo, state = memory_repo()
    repo.merge_relationships_for_law(SOURCE, outgoing=result["outgoing"])
    stored = json.loads(json.dumps(state[SOURCE], ensure_ascii=False))
    assert stored["outgoing"][0]["source"]["article_id"] == SOURCE + "-A-1"
    assert stored["outgoing"][0]["target"]["article_id"] == TARGET + "-A-3"
    assert state[TARGET]["incoming"][0]["source"] == stored["outgoing"][0]["target"]
    assert contracts(stored["outgoing"], doc)["canonical"] == result["canonical"]


def test_incoming_dedup_preserves_different_provisions_across_separate_merges():
    repo, state = memory_repo()
    repo.merge_relationships_for_law(SOURCE, outgoing=[record()])
    repo.merge_relationships_for_law(SOURCE, outgoing=[record(target={"document_id": TARGET, "article_id": "4"})])
    assert len(state[SOURCE]["outgoing"]) == len(state[TARGET]["incoming"]) == 2


def test_repeated_merge_and_duplicate_inputs_are_idempotent():
    repo, state = memory_repo()
    for _ in range(3):
        repo.merge_relationships_for_law(SOURCE, outgoing=[record(), record()])
    assert len(state[SOURCE]["outgoing"]) == len(state[TARGET]["incoming"]) == 1


def test_legacy_labels_and_full_ids_dedup_without_erasing_existing_unknown_fields():
    old = record()
    old["legacy_provenance"] = "SYNTHETIC_KEEP"
    repo, state = memory_repo({SOURCE: {"law_id": SOURCE, "incoming": [], "outgoing": [old], "legacy_envelope": True}})
    updated = record(source={"document_id": SOURCE, "article_id": SOURCE + "-A-1"},
        target={"document_id": TARGET, "article_id": TARGET + "-A-3"})
    repo.merge_relationships_for_law(SOURCE, outgoing=[updated])
    assert len(state[SOURCE]["outgoing"]) == 1
    assert state[SOURCE]["outgoing"][0] == old
    assert state[SOURCE]["legacy_envelope"] is True


def test_opaque_full_node_ids_keep_exact_case_identity():
    repo, state = memory_repo()
    rows = [record(source={"document_id": SOURCE, "article_id": SOURCE + "-Opaque-A"}),
            record(source={"document_id": SOURCE, "article_id": SOURCE + "-opaque-a"})]
    repo.merge_relationships_for_law(SOURCE, outgoing=rows)
    assert len(state[SOURCE]["outgoing"]) == len(state[TARGET]["incoming"]) == 2


def test_incoming_storage_can_roundtrip_back_to_canonical_direction():
    doc = amendment()
    result = contracts(detect(doc), doc)
    repo, state = memory_repo()
    repo.merge_relationships_for_law(SOURCE, outgoing=result["outgoing"])
    module = importlib.import_module("app.services.relationship_contracts")
    candidates = module.storage_candidates(json.loads(json.dumps(state[TARGET], ensure_ascii=False)), "incoming")
    assert contracts(candidates, doc)["canonical"] == result["canonical"]


def test_repository_preflights_errors_before_any_save():
    repo, _ = memory_repo()
    repo.save_relationships = Mock()
    with pytest.raises(ValueError):
        repo.merge_relationships_for_law(SOURCE, outgoing=[record(), record(target={"document_id": TARGET})])
    repo.save_relationships.assert_not_called()


def test_repository_preflights_all_existing_target_documents_before_any_save():
    repo, _ = memory_repo({TARGET: {"law_id": TARGET, "incoming": [record()], "outgoing": []}})
    repo.save_relationships = Mock()
    with pytest.raises(ValueError):
        repo.merge_relationships_for_law(SOURCE, outgoing=[record()])
    repo.save_relationships.assert_not_called()


def test_conflicting_full_ref_and_object_scope_cannot_be_ignored():
    result = contracts([record(target={"document_id": TARGET, "ref": "A3", "article_id": "4"})], amendment())
    assert result["counts"]["valid"] == 0
    assert "CONFLICTING_TARGET_REFERENCE" in result["items"][0]["codes"]


def test_explicit_article_scope_does_not_inherit_a_narrower_parent_clause():
    doc = amendment(f"Sửa đổi khoản 1 Điều 3 Nghị định số {NUMBER}", [f"1. Bãi bỏ Điều 3 Nghị định số {NUMBER}"])
    found = detect(doc)
    assert "clause_id" not in found[0]["target"]
    result = contracts(found, doc)
    assert result["canonical"][0]["relationships"][0]["target_ref"] == TARGET + "-A-3"


def test_ambiguous_inherited_article_scope_is_not_silently_narrowed():
    doc = amendment(f"Sửa đổi Điều 3 và Điều 4 Nghị định số {NUMBER}", ["1. Bãi bỏ khoản 1"])
    result = contracts(detect(doc), doc)
    assert result["counts"]["valid"] == 0
    assert result["counts"]["ambiguous"] == 1


def test_point_instruction_can_inherit_scope_through_a_nonoperative_clause():
    doc = law(SOURCE, "2/2020/NĐ-CP", ("1",))
    art = doc["chapters"][0]["articles"][0]
    art["title"] = f"Sửa đổi khoản 1 Điều 3 Nghị định số {NUMBER}"
    art["clauses"][0]["points"][0]["text"] = "Bãi bỏ điểm đ"
    result = contracts(detect(doc), doc)
    assert result["counts"]["valid"] == 1
    assert result["canonical"][0]["relationships"][0]["target_ref"] == TARGET + "-A-3-K1-Pđ"


def test_no_detected_operation_in_amendment_is_reported_for_review():
    doc = amendment("SYNTHETIC_NO_OPERATION")
    result = contracts(detect(doc), doc)
    assert result["counts"]["detected"] == 0
    assert result["requires_review"] is True
    assert "NO_OPERATIVE_RELATIONSHIPS_DETECTED" in result["review_codes"]


def test_unchanged_importer_gets_compatible_transport_and_reports_unsupported_refs():
    doc = amendment()
    result = contracts(detect(doc), doc)
    transport = result["legacy_imports"][0]
    assert transport["relationships"][0]["source_ref"] == SOURCE + "-A-1"
    assert transport["relationships"][0]["target_ref"] == "A3"
    from app.services.neo4j_import_service import Neo4jImportService
    # TASK03: provide real endpoint records to the stricter importer; assertions unchanged.
    from fake_graph03 import Graph
    driver = Graph()
    driver.nodes[SOURCE + "-A-1"] = {"id": SOURCE + "-A-1", "label": "Article", "document_id": SOURCE}
    driver.nodes[TARGET + "-A-3"] = {"id": TARGET + "-A-3", "label": "Article", "document_id": TARGET}
    service = Neo4jImportService.__new__(Neo4jImportService)
    service._driver, service._database = driver, "offline"
    assert service.import_relationships(transport) == 1
    doc = amendment(f"Sửa đổi Điều 3a Nghị định số {NUMBER}")
    result = contracts(detect(doc), doc)
    assert result["counts"]["valid"] == 1
    assert result["legacy_imports"] == []
    assert result["importer_issues"]


def test_pipeline_does_not_import_or_store_unverified_targets_and_exposes_diagnostics(monkeypatch):
    doc = amendment()
    repo, state = memory_repo()
    repo.save_law = Mock(return_value="")
    file_repo = Mock()
    file_repo.list_originals.return_value = ["synthetic.docx"]
    file_repo.download.return_value = b"SYNTHETIC"
    monkeypatch.setattr(processing, "parse_document", lambda **kw: copy.deepcopy(doc))
    monkeypatch.setattr(processing, "extract_paragraphs_from_files", lambda data: [])
    monkeypatch.setattr(processing, "get_documents_collection", Mock())
    monkeypatch.setattr(processing, "_log_processing", Mock())
    monkeypatch.setattr(processing, "_import_neo4j_safe", Mock(return_value={"skipped": True}))
    monkeypatch.setattr(processing, "_import_pinecone_safe", Mock(return_value={"skipped": True}))
    edge_import = Mock(return_value={"edges": 0})
    monkeypatch.setattr(processing, "_import_neo4j_relationships_safe", edge_import)
    metadata = DocumentMetadata(title="SYNTHETIC", document_type="AMENDMENT", document_number="2/2020/NĐ-CP",
        document_year=2020, date_enacted="2020-01-01", date_effective="2020-01-02",
        issuing_authority="SYNTHETIC", amends_document_id=TARGET)
    result = processing.process_document_from_cloud(doc_id=SOURCE, law_id=SOURCE, metadata=metadata,
        cs=Mock(), file_repo=file_repo, doc_repo=repo)
    assert result["relationships"]["counts"]["unresolved"] == 1
    assert "UNVERIFIED_TARGET" in result["relationships"]["items"][0]["codes"]
    edge_import.assert_not_called()
    assert not state
