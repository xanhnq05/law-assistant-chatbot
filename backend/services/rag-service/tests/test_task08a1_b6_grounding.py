"""TASK08A1 targeted offline regression tests for generic B6 grounding, B8 premise safety, and source provenance."""
from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import Mock

from app.rag.prompts.followup import SYSTEM_FOLLOWUP_GENERATION
from app.rag.prompts.generator import SYSTEM_ANSWER_GENERATION
from app.rag.provenance import attest_citations
from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo
from app.rag.steps import generator


def _make_lc(query: str, items: list[EvidenceItem], stats: dict | None = None) -> LegalContext:
    lc = LegalContext(
        request=RequestInfo(
            original_query=query,
            normalized_query=query,
            retrieval_query=query,
        ),
        evidence=items,
    )
    if stats:
        lc.stats.update(stats)
    return lc


def test_b6_historical_source_only_enforces_limitation_first():
    ev = EvidenceItem(
        evidence_id="EV-001",
        context_block="Nghị định A - Điều 10, Khoản 3, điểm b\nCơ quan X xây dựng, quản lý cơ sở dữ liệu (trừ xe quân sự, xe công an).",
        content="Cơ quan X xây dựng, quản lý cơ sở dữ liệu.",
        metadata={
            "law_document_id": "DOC-A",
            "law_document_number": "A/2024/NĐ-CP",
            "applicability": {"conclusion_allowed": False, "as_of_date": "2025-03-01"},
        },
    )
    ev.stable_id.document_id = "DOC-A"
    lc = _make_lc("Ngày 01/03/2025 cơ quan nào quản lý cơ sở dữ liệu?", [ev])
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Lưu ý giới hạn kho dữ liệu [1].")
    generator.step_generate_answer(llm, lc.request.original_query, "", legal_context=lc)
    prompt = llm.invoke.call_args.args[0][-1].content
    assert "BẮT BUỘC NÊU GIỚI HẠN KHO DỮ LIỆU NGAY Ở ĐOẠN ĐẦU TIÊN" in prompt
    assert "TUYỆT ĐỐI KHÔNG mở đầu hoặc kết luận khẳng định chắc chắn" in prompt


def test_b6_consolidation_request_forbids_full_consolidation_title():
    ev = EvidenceItem(
        evidence_id="EV-001",
        context_block="Nghị định B - Điều 1\nNội dung quản lý cơ sở dữ liệu dùng chung.",
        content="Nội dung quản lý cơ sở dữ liệu dùng chung.",
        metadata={"law_document_id": "DOC-B", "law_document_number": "B/2026/NĐ-CP"},
    )
    ev.stable_id.document_id = "DOC-B"
    lc = _make_lc("Cho tôi bản hợp nhất đầy đủ quy định về dữ liệu giao thông.", [ev])
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Đối chiếu từng phần [1].")
    generator.step_generate_answer(llm, lc.request.original_query, "", legal_context=lc)
    prompt = llm.invoke.call_args.args[0][-1].content
    assert "KHÔNG đặt tiêu đề 'Bản hợp nhất'" in prompt
    assert "ngoại lệ hiệu lực lùi ngày" in prompt


def test_b6_transitional_note_preserves_stages_repeal_and_missing_facts():
    ev = EvidenceItem(
        evidence_id="EV-001",
        context_block="Nghị định C - Điều 37, Khoản 1\nGiấy phép cấp trước ngày hiệu lực.",
        content="Giấy phép cấp trước ngày hiệu lực.",
        metadata={"law_document_id": "DOC-C", "law_document_number": "C/2024/NĐ-CP"},
    )
    ev.stable_id.document_id = "DOC-C"
    lc = _make_lc(
        "Giấy phép cấp trước đợt quy định mới còn hạn thì có phải đổi ngay không?",
        [ev],
        stats={"retrieval_trace": {"transitional_source_ids": ["DOC-C-A-37-K1"]}},
    )
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Phân nhánh theo điều kiện [1].")
    generator.step_generate_answer(llm, lc.request.original_query, "", legal_context=lc)
    prompt = llm.invoke.call_args.args[0][-1].content
    assert "trình bày riêng từng giai đoạn chuyển tiếp" in prompt
    assert "bãi bỏ điều luật được dẫn chiếu" in prompt
    assert "không tự thêm yêu cầu 'phải đổi ngay / xin cấp lại ngay'" in prompt
    assert "mức độ phù hợp của giấy phép với quy định mới" in prompt


def test_b6_recording_validity_formula_note_prevents_one_year_from_recording_simplification():
    ev1 = EvidenceItem(
        evidence_id="EV-001",
        context_block="Nghị định D - Điều 4, Khoản 1\nThời hiệu xử phạt vi phạm hành chính là 01 năm.",
        content="Thời hiệu xử phạt vi phạm hành chính là 01 năm.",
        metadata={"law_document_id": "DOC-D"},
    )
    ev2 = EvidenceItem(
        evidence_id="EV-002",
        context_block="Nghị định D - Điều 4, Khoản 2\nThời hạn sử dụng kết quả thu thập được tính từ thời điểm ghi nhận đến hết ngày cuối cùng của thời hiệu xử phạt.",
        content="Thời hạn sử dụng kết quả thu thập.",
        metadata={"law_document_id": "DOC-D"},
    )
    ev1.stable_id.document_id = "DOC-D"
    ev2.stable_id.document_id = "DOC-D"
    lc = _make_lc("Video ghi vi phạm được sử dụng trong thời hạn nào?", [ev1, ev2])
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Theo Điều 4 [1][2].")
    generator.step_generate_answer(llm, lc.request.original_query, "", legal_context=lc)
    prompt = llm.invoke.call_args.args[0][-1].content
    assert "LƯU Ý CÔNG THỨC THỜI HẠN" in prompt
    assert "trong vòng 1 năm kể từ thời điểm ghi hình/quay" in prompt
    assert "Luật Xử lý vi phạm hành chính" in prompt


def test_b6_multistage_amendment_repeal_note_triggers_across_documents():
    ev1 = EvidenceItem(
        evidence_id="EV-001",
        context_block="Nghị định X - Điều 10\nBản gốc giao Bộ A quản lý dữ liệu.",
        content="Bản gốc giao Bộ A quản lý dữ liệu.",
        metadata={"law_document_id": "DOC-X"},
    )
    ev2 = EvidenceItem(
        evidence_id="EV-002",
        context_block="Nghị định Y - Điều 27\nSửa đổi, bổ sung Điều 10 chuyển sang Bộ B.",
        content="Sửa đổi, bổ sung Điều 10.",
        metadata={"law_document_id": "DOC-Y"},
    )
    ev3 = EvidenceItem(
        evidence_id="EV-003",
        context_block="Nghị định Z - Điều 16\nBãi bỏ khoản 3 Điều 27 Nghị định Y.",
        content="Bãi bỏ khoản 3 Điều 27.",
        metadata={"law_document_id": "DOC-Z"},
    )
    ev1.stable_id.document_id = "DOC-X"
    ev2.stable_id.document_id = "DOC-Y"
    ev3.stable_id.document_id = "DOC-Z"
    lc = _make_lc("So sánh trước và sau sửa đổi, bãi bỏ?", [ev1, ev2, ev3])
    llm = Mock()
    llm.invoke.return_value = SimpleNamespace(content="Ba giai đoạn [1][2][3].")
    generator.step_generate_answer(llm, lc.request.original_query, "", legal_context=lc)
    prompt = llm.invoke.call_args.args[0][-1].content
    assert "LƯU Ý CHUỖI SỬA ĐỔI – BÃI BỎ NHIỀU GIAI ĐOẠN" in prompt
    assert "giữ nguyên" in prompt and "bổ sung mới" in prompt
    assert "bãi bỏ điều khoản sửa đổi trung gian" in prompt


def test_b6_and_b8_system_prompts_ban_ungrounded_sanctions_and_unverified_premises():
    assert "có khả năng bị trừ điểm giấy phép lái xe" in SYSTEM_ANSWER_GENERATION
    assert "ĐẶT LƯU Ý GIỚI HẠN KHO DỮ LIỆU NGAY Ở ĐOẠN ĐẦU TIÊN" in SYSTEM_ANSWER_GENERATION
    assert "không giả định cơ quan trong văn bản cũ vẫn giữ thẩm quyền thực tế" in SYSTEM_FOLLOWUP_GENERATION
    assert "TUYỆT ĐỐI KHÔNG đặt câu hỏi dựa trên kết luận chưa xác minh" in SYSTEM_FOLLOWUP_GENERATION


def test_source_provenance_remains_unverified_when_pinned_artifact_missing():
    ev = EvidenceItem(
        evidence_id="EV-001",
        context_block="Điều 1",
        content="Nội dung",
        metadata={"text_source": "neo4j"},
    )
    ev.stable_id.document_id = "DOC-MISSING"
    ev.stable_id.article_id = "DOC-MISSING-A-1"
    attest_citations([ev], None, revisions=None)
    assert ev.metadata["artifact_verification"] == {
        "status": "UNVERIFIED",
        "reason": "PINNED_ARTIFACT_UNAVAILABLE",
    }
