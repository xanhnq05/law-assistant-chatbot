"""C2V source text is frozen. Provider responses are controlled fixtures."""
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo, StableId
from app.rag.steps.context_builder import _build_grounding, build_sources_from_legal_context
from app.rag.steps.generator import step_generate_answer


FIXTURE = json.loads((Path(__file__).parent / "fixtures/bugfix04d1_c2v.json").read_text(encoding="utf-8"))
PASSAGES = {p["address"]: p for p in FIXTURE["passages"]}


def _evidence(address, role, *, restriction=False, revision=None, omitted=False):
    article, clause, point = address.split("/")
    passage = PASSAGES[address]
    point_text = passage["point_text"]
    node = passage["source_id"]
    payload = f'{passage["clause_text"]}\n{point_text}'
    return EvidenceItem(
        evidence_id=address,
        stable_id=StableId(document_id="D168-2024-ND-CP", article_id=f"A-{article}",
                           clause_id=f"A-{article}-K{clause}", point_id=node),
        context_block=("KHÔNG GỬI " * 10000) if omitted else payload,
        metadata={
            "citation": node, "point_number": point, "clause_number": clause,
            "raw_legal_segments": [{"kind": "Point", "node_id": node, "text": point_text}],
            "evidence_role": role, "source_version": FIXTURE["source_version"],
            "source_artifact": FIXTURE["artifact"],
            "source_json_sha256": revision or FIXTURE["canonical_sha256"],
            "applicability": {"conclusion_allowed": not restriction},
        },
    )


def _run(evidence, question, raw, *, blocking=(), confirmed=(), resolved=None):
    classification = {"blocking": list(blocking), "confirmed": list(confirmed)}
    grounding = _build_grounding({"resolved_query": resolved or question,
                                 "missing_fact_classification": classification})
    context = LegalContext(
        request=RequestInfo(original_query=question, normalized_query=question,
                            retrieval_query=question, resolved_query=resolved or question,
                            missing_fact_classification=classification, grounding=grounding),
        evidence=evidence,
    )
    provider = Mock()
    provider.invoke.return_value = SimpleNamespace(content=raw)
    answer = step_generate_answer(provider, question, "", legal_context=context)
    system, user = provider.invoke.call_args.args[0]
    return answer, system.content, user.content, context


def test_admitted_backlinks_bind_each_branch_and_vehicle_to_its_own_citations():
    direct = ["7/6/a", "7/8/b", "7/9/d", "6/6/c", "6/9/a", "6/11/a"]
    supporting = ["7/13/b", "7/13/d", "7/12/c", "6/16/b", "6/16/d", "6/15/c"]
    evidence = [_evidence(address, "direct") for address in direct]
    evidence += [_evidence(address, "supporting") for address in supporting]
    raw = "Nếu có nồng độ cồn và chưa vượt quá ngưỡng, áp dụng nhánh [1][7]."
    answer, system, user, context = _run(evidence, "Các khung cho hai loại xe?", raw)
    assert answer == raw
    for direct_index, supporting_index in enumerate(range(7, 13), 1):
        assert f"Nguồn hỗ trợ [{supporting_index}] chỉ ghép với đúng nhánh được dẫn chiếu tại [{direct_index}]." in user
    for address in direct:
        assert PASSAGES[address]["point_text"] in user
    assert 'các cận "vượt quá", "chưa vượt quá", "đến"' in system
    assert "không đưa 0" in system and "Giữ giá trị, đơn vị" in system
    sources = build_sources_from_legal_context(context)
    assert [s["citation"] for s in sources] == [PASSAGES[a]["source_id"] for a in direct + supporting]
    assert sources[0]["source_provenance"]["source_json_sha256"] == FIXTURE["canonical_sha256"]


def test_admission_never_creates_a_link_from_omitted_restricted_or_mismatched_evidence():
    evidence = [
        _evidence("7/6/a", "direct"),
        _evidence("7/8/b", "direct", omitted=True),
        _evidence("7/13/b", "supporting", restriction=True),
        _evidence("7/13/d", "supporting"),
        _evidence("7/12/c", "supporting", revision="previous-revision"),
        _evidence("7/9/d", "direct"),
    ]
    _, system, user, context = _run(evidence, "Các khung cho xe máy?", "Trường hợp [1].")
    receipt = context.stats["b6_admission"]["items"]
    assert receipt[1]["state"] == "omitted" and not receipt[1]["sent"]
    assert PASSAGES["7/8/b"]["point_text"] not in user and "KHÔNG GỬI" not in user
    assert PASSAGES["7/13/b"]["point_text"] in user
    assert "chỉ đối chiếu nội dung, chưa thể kết luận áp dụng" in user
    assert "chỉ ghép" not in user
    assert user.count("chưa nối được với nhánh trực tiếp") == 2
    assert "hoặc khẳng định không có chế tài đó" in system


@pytest.mark.parametrize("unavailable", [False, True])
def test_one_clarification_for_missing_fact_and_none_for_unavailable_fact(unavailable):
    question = "Tôi chưa có kết quả đo." if unavailable else "Tôi đi xe máy."
    direct = _evidence("7/6/a", "direct")
    legal = "Nếu có cồn, áp dụng điều kiện trong nguồn [1]."
    ask = "Bạn có thể cung cấp số đo không?"
    raw = f"{legal}\n\n{ask}"
    answer, system, user, context = _run([direct], question, raw, blocking=["measured_alcohol_level"])
    if unavailable:
        assert answer == legal
        assert "Người dùng đã xác nhận chưa có dữ kiện" in user
        assert "chưa có số đo không chứng minh từ chối kiểm tra" in system
        assert context.request.grounding["unavailable_facts"] == ["measured_alcohol_level"]
    else:
        assert answer == raw
        assert "Hệ thống sẽ nối một câu hỏi làm rõ" in user
    assert context.stats["b6_admission"]["items"][0]["sent"]


def test_missing_vehicle_strategy_and_generic_speed_clarification():
    evidence = [_evidence("7/6/a", "direct"), _evidence("6/6/c", "direct")]
    _, _, user, _ = _run(evidence, "Tôi chạy xe thì sao?", "Cần biết loại xe.", blocking=["vehicle_type"])
    assert "Không mặc định xe, liệt kê khung cho các xe hoặc lập bảng" in user
    ask = "Bạn có thể cho biết bạn vượt bao nhiêu km/h không?"
    answer, _, _, _ = _run(evidence, "Tôi chạy quá tốc độ.", ask, blocking=["speed_excess"])
    assert answer == ask


def test_latest_corrected_vehicle_and_measurement_are_prompted_without_reasking():
    original = "Kết quả đo là 0,3 mg/l khí thở, không phải 0,5 mg/l."
    resolved = "Tôi đi ô tô và có kết quả đo 0,3 mg/l khí thở."
    raw = "Kết quả trên thuộc nhánh [1]."
    answer, _, user, _ = _run([_evidence("6/9/a", "direct")], original, raw,
                             confirmed=["measured_alcohol_level", "vehicle_type"], resolved=resolved)
    assert original in user and resolved in user
    assert "Dùng dữ kiện đã xác nhận và đính chính mới nhất" in user
    assert "Hệ thống sẽ nối" not in user
    assert answer == raw


def test_cited_legal_question_is_not_deleted_as_duplicate():
    legal = "Bạn có thể xác nhận người điều khiển xe thuộc đối tượng áp dụng trong nguồn [1] không?"
    answer, _, _, _ = _run([_evidence("7/6/a", "direct")], "Tôi chạy xe thì sao?", legal,
                             blocking=["vehicle_type"])
    assert answer.startswith(legal)
