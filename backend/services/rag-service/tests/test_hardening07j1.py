import json
from hashlib import sha256
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from app.rag.steps.lexical import vehicle_issue_branches
from app.rag.steps.scope import normalize_query_scope, resolve_scope
from app.rag.steps.source_lookup import documentary_rows, source_reading


@pytest.mark.parametrize("query", [
    "Xe đạp vượt đèn đỏ, mô tô cũng vượt đèn đỏ.",
    "Xe đạp vượt đèn đỏ mô tô cũng vượt đèn đỏ.",
    "Xe đạp và mô tô đều vượt đèn đỏ.",
])
def test_vehicle_pair(query):
    assert {v for _,v,_ in vehicle_issue_branches(query)} == {"xe đạp","mô tô"}


def test_one_vehicle_two_issues():
    assert not vehicle_issue_branches("Xe đạp vượt đèn đỏ, xe đạp lại đi ngược chiều.")


@pytest.mark.parametrize("query,expected", [
    ("Clip quay vi phạm dùng làm căn cứ xử phạt trong bao lâu?", True),
    ("Hình ảnh ghi vi phạm có thời hạn sử dụng đến khi nào?", True),
    ("Tôi xem video hướng dẫn nộp phạt trong bao lâu?", False),
    ("Tôi ghi hình một vụ giao thông, camera lưu được bao lâu?", False),
])
def test_recording_deadline_route(query,expected):
    from app.rag.steps.source_lookup import recording_deadline
    assert recording_deadline(query) == expected


def test_close_vector_neighbors_cannot_prove_a_time_limit():
    from app.rag.steps.source_lookup import focused_evidence
    blocks=[{"law_document_id":"X","pinecone_meta":{"article_id":str(i)},"vector_id":str(i)} for i in range(6)]
    trace={"recording_deadline":True, "deadline_units":[], "dropped":[]}
    assert not focused_evidence(blocks,trace,{})
    assert len(trace["dropped"])==6


def test_old_permit_ambiguous_subject():
    eng=MagicMock()
    assert not documentary_rows(eng,"Giấy phép cấp trước tháng 3 còn dùng được chứ?",{},None,{})
    assert not eng.neo_session.return_value.__enter__.return_value.run.called


@pytest.mark.parametrize("query,reading",[("Cho xem nguyên văn bản gốc.",True),("Nguyên văn đó còn áp dụng cho tôi không?",False)])
def test_reading_and_applicability(query,reading):
    assert source_reading({},query) == reading


@pytest.mark.parametrize("rows", [[],[{"reference_index":0,"document_id":x} for x in ("older","newer")]])
def test_missing_or_ambiguous_decree(rows):
    eng=MagicMock()
    eng.neo_session.return_value.__enter__.return_value.run.return_value=rows
    assert resolve_scope(eng,normalize_query_scope("Nghị định 82 quy định gì?"))["document_ids"] == []


@pytest.mark.parametrize("mode,state", [
    ("exact","VERIFIED"),("stale-text","MISMATCH"),("wrong-owner","MISMATCH"),
    ("duplicate","MISMATCH"),("changed-artifact","MISMATCH"),("missing","UNVERIFIED"),
])
def test_artifact_attestation(tmp_path,mode,state):
    from app.rag.provenance import attest_citations
    node={"id":"A","document_id":"D","chapter_id":"C","number":"5","title":"Phạm vi","text":"Nguyên văn"}
    doc={"document":{"id":"D","number":"999/2020","title":"Thử"},
         "chapters":[{"id":"C","number":"I","document_id":"D","articles":[node]}]}
    if mode=="wrong-owner":node["document_id"]="other"
    if mode=="duplicate":doc["chapters"][0]["articles"].append(node)
    digest=sha256(json.dumps(doc,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode()).hexdigest()
    if mode=="changed-artifact":doc["document"]["number"]="changed"
    (tmp_path/"law.json").write_text(json.dumps(doc),"utf8")
    manifest=tmp_path/"manifest.json"
    manifest.write_text(json.dumps({"D":{"path":"law.json","source_json_sha256":digest}}),"utf8")
    meta={"text_source":"neo4j","article_title":"Phạm vi","article_number":"5","law_document_number":"999/2020",
          "raw_legal_segments":[{"kind":"Article","node_id":"A","text":"Sai" if mode=="stale-text" else "Nguyên văn"}]}
    ev=SimpleNamespace(metadata=meta,stable_id=SimpleNamespace(document_id="D",chapter_id="C",article_id="A",clause_id=None,point_id=None))
    attest_citations([ev],manifest if mode!="missing" else None)
    result=meta["artifact_verification"]
    assert result["status"]==state
    assert result.get("source_json_sha256")== (digest if mode=="exact" else None)



def test_response_model_keeps_version_and_uncertainty():
    from app.core.models import SourceItem
    certified = {"raw_node_id":"abc","source_json_sha256":"0"*64}
    fields = dict(citation="Nguồn", context_block="Nguyên văn", score=1)
    for status in ("VERIFIED","UNVERIFIED"):
        prov = certified if status=="VERIFIED" else None
        wire = SourceItem(**fields, source_provenance=prov, source_verification={"status":status,"reason":"test"}).model_dump()
        assert wire["source_verification"]["status"] == status
        assert wire["source_provenance"] == prov


def test_mismatch_is_not_admitted_or_citable():
    from app.rag.admission import admit, delivered_evidence
    ev = SimpleNamespace(evidence_id="e", context_block="old text", metadata={"artifact_verification":{"status":"MISMATCH"}})
    context = SimpleNamespace(evidence=[ev],stats={})
    assert not admit(context)
    item = context.stats["b6_admission"]["items"][0]
    assert item["reason"]=="SOURCE_ARTIFACT_MISMATCH" and item["citation_index"] is None
    assert not delivered_evidence(context)


def test_shared_amendment_target_without_direct_question_retains_neighbors():
    from app.rag.steps.source_lookup import focused_evidence
    block={"vector_id":"neighbor","law_document_id":"asserted","pinecone_meta":{"article_id":"another"}}
    trace={"verified_pair_target":"elsewhere","dropped":[]}
    assert focused_evidence([block], trace, {"target_document_ids":["asserted"]}) == [block]


def test_unverified_version_is_visible_and_charged_to_budget():
    from app.rag.admission import admit
    ev = SimpleNamespace(evidence_id="e", context_block="Điểm a\nv1 | abc\nNguyên văn", metadata={
        "citation":"Điểm a", "granular":True, "source_version":"v1", "source_json_sha256":"abc",
        "artifact_verification":{"status":"UNVERIFIED"}})
    context = SimpleNamespace(evidence=[ev], stats={})
    text=admit(context)
    assert "chưa xác minh" in text.lower() and "v1 | abc" not in text and "Nguyên văn" in text
    assert not admit(context, soft_limit=35)
