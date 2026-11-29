"""Comprehensive offline safety & contract tests for TASK08D4R1 (Fixes A, B, C & Section 6)."""

import json
import pytest

from app.core.models import VerificationStatus
from app.rag.claim_verification import verify_claims
from app.rag.verification_inputs import Evidence, Passage, VerificationInput, extract_claims
from app.rag.verification_judge import (
    CONTRACT_VERSION_V2,
    JUDGE_JSON_SCHEMA,
    JUDGE_RESPONSE_FORMAT,
    build_evidence_units,
)


class StructuredJudgeDouble:
    """Test double that accepts response_format (like real ChatGroq / PacedStageClient)."""

    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def invoke(self, messages, **kwargs):
        pkt = json.loads(messages[1]['content'])
        self.calls.append({'packet': pkt, 'response_format': kwargs.get('response_format')})
        out = self.handler(pkt['claims'])
        return {'content': out if isinstance(out, str) else json.dumps({'claims': out}, ensure_ascii=False)}


class LegacyPromptOnlyDouble:
    """Legacy 1-arg mock (must continue working without receiving response_format)."""

    def __init__(self, handler):
        self.handler = handler
        self.packets = []

    def invoke(self, messages):
        pkt = json.loads(messages[1]['content'])
        self.packets.append(pkt)
        out = self.handler(pkt['claims'])
        return {'content': out if isinstance(out, str) else json.dumps({'claims': out}, ensure_ascii=False)}


def _ev(index, passages, *, doc='168/2024/nđ-cp', doc_id=None, applicability=None):
    return Evidence(
        index=index,
        evidence_id=f'EV-{index:03d}',
        document_id=doc_id or f'DOC-{doc}',
        document_number=doc,
        passages=tuple(passages),
        applicability=applicability if applicability is not None else {'conclusion_allowed': True},
        provenance='VERIFIED',
    )


def _all_unit_ids(entry):
    uids = []
    for p in entry['passages']:
        if 'unit_id' in p:
            uids.append(p['unit_id'])
        for u in p.get('units') or ():
            uids.append(u['unit_id'])
    return uids


# ==============================================================================
# FIX A — Strict JSON Schema & Per-Assessment Isolation (§3)
# ==============================================================================

def test_fix_a_strict_json_schema_wire_contract_and_routing():
    assert JUDGE_RESPONSE_FORMAT['type'] == 'json_schema'
    js = JUDGE_RESPONSE_FORMAT['json_schema']
    assert js['strict'] is True
    assert JUDGE_JSON_SCHEMA['additionalProperties'] is False
    item_schema = JUDGE_JSON_SCHEMA['properties']['claims']['items']
    assert item_schema['additionalProperties'] is False
    assert set(item_schema['required']) == set(item_schema['properties'].keys())
    # Ensure unsupported strict-mode length/cardinality keywords are absent from wire schema
    wire_str = json.dumps(JUDGE_RESPONSE_FORMAT)
    for bad_kw in ('minLength', 'maxLength', 'minItems', 'maxItems'):
        assert bad_kw not in wire_str

    p = Passage('A4-K1', 'Thời hiệu xử phạt vi phạm hành chính về giao thông đường bộ là 01 năm.', '4', '1', None)
    req = VerificationInput('Thời hiệu?', 'Theo Điều 4 khoản 1, thời hiệu xử phạt là 01 năm [1].', (_ev(1, (p,)),))
    sd = StructuredJudgeDouble(
        lambda items: [
            {
                'claim_id': items[0]['claim_id'],
                'status': 'SUPPORTED',
                'unit_ids': _all_unit_ids(items[0]),
                'reason': 'ok',
                'missing_conditions': [],
                'missing_evidence': [],
            }
        ]
    )
    dec = verify_claims(req, sd)
    assert dec.verification.status == VerificationStatus.PASS
    assert dec.trace['judge_schema_mode'] == 'STRICT_JSON_SCHEMA'
    assert dec.trace['judge_contract_version'] == CONTRACT_VERSION_V2
    assert sd.calls[0]['response_format'] == JUDGE_RESPONSE_FORMAT


def test_fix_a_per_assessment_isolation_preserves_valid_siblings_on_07h_l3_02_typo():
    """Replay the exact D4R 07H-L3-02 live failure: 4th claim has unknown key 'missing_evidence[]',
    claims 1-3 are valid. Claims 1-3 (fine + confiscation) MUST survive; claim 4 MUST stay UNCERTAIN."""
    k2 = Passage('D168-2024-ND-CP-A-16-K2', 'Phạt tiền từ 1.000.000 đồng đến 2.000.000 đồng đối với một trong các hành vi vi phạm sau đây:', '16', '2', None)
    k2_pd = Passage('D168-2024-ND-CP-A-16-K2-Pd', 'Điều khiển xe gắn biển số không đúng với chứng nhận đăng ký xe hoặc gắn biển số không do cơ quan có thẩm quyền cấp (kể cả rơ moóc);', '16', '2', 'd')
    k4 = Passage('D168-2024-ND-CP-A-16-K4', 'Ngoài việc bị phạt tiền, người điều khiển phương tiện thực hiện hành vi vi phạm còn bị áp dụng các hình thức xử phạt bổ sung sau đây:', '16', '4', None)
    k4_pa = Passage('D168-2024-ND-CP-A-16-K4-Pa', 'Thực hiện hành vi quy định tại điểm d khoản 2 Điều này bị tịch thu biển số xe;', '16', '4', 'a')
    ev1, ev2 = _ev(1, (k2, k2_pd)), _ev(2, (k4, k4_pa))

    ans = (
        '**Căn cứ pháp lý**\n\n'
        '1. **Khoản 2, điểm d, Điều 16** của Nghị định 168/2024/NĐ-CP quy định:\n'
        '   *“Phạt tiền từ 1.000.000 đồng đến 2.000.000 đồng đối với hành vi điều khiển xe gắn biển số không đúng với chứng nhận đăng ký xe (kể cả rơ moóc).”* [1]\n\n'
        '2. **Khoản 4, điểm a, Điều 16** của cùng Nghị định quy định:\n'
        '   *“Ngoài việc bị phạt tiền, người điều khiển phương tiện thực hiện hành vi quy định tại điểm d khoản 2 Điều này bị tịch thu biển số xe.”* [2]\n\n'
        '**Kết luận**\n'
        '- Bạn sẽ bị phạt tiền từ 1.000.000 đ đến 2.000.000 đ [1].\n'
        '- Đồng thời, biển số xe sẽ bị tịch thu theo quy định bổ sung [2].'
    )

    def _typo_on_last(items):
        out = []
        for idx, it in enumerate(items):
            row = {
                'claim_id': it['claim_id'],
                'status': 'SUPPORTED',
                'unit_ids': _all_unit_ids(it),
                'reason': 'verified',
                'missing_conditions': [],
                'missing_evidence': [],
            }
            if idx == len(items) - 1:
                row.pop('missing_evidence')
                row['missing_evidence[]'] = []  # Exact D4R live model typo!
            out.append(row)
        return out

    req = VerificationInput('Phạt và tịch thu biển?', ans, (ev1, ev2), blocking_facts=('specific_article',))
    dec = verify_claims(req, LegacyPromptOnlyDouble(_typo_on_last))
    assert dec.trace['judge_status'] == 'INVALID_ASSESSMENTS'
    assert len(dec.trace['judge_invalid_assessment_ids']) == 1
    assert dec.trace['retained_claim_count'] == 3
    assert dec.verification.status == VerificationStatus.WARN
    assert '1.000.000 đồng đến 2.000.000 đồng' in dec.final_answer
    assert 'bị tịch thu biển số xe' in dec.final_answer
    # The typo'd claim itself MUST NOT be accepted
    bad_cid = dec.trace['judge_invalid_assessment_ids'][0]
    bad_trace = [c for c in dec.trace['claims'] if c['id'] == bad_cid][0]
    assert bad_trace['verdict'] == 'UNCERTAIN' and bad_trace['action'] == 'DROP_SPAN'


def test_fix_a_duplicate_or_unknown_claim_ids_fail_closed_batch():
    p = Passage('P1', 'Thời hiệu xử phạt là 01 năm.', '4', '1', None)
    ans = '- Thời hiệu là 01 năm [1].\n- Thời hạn áp dụng là 01 năm [1].'
    req = VerificationInput('Thời hiệu?', ans, (_ev(1, (p,)),))

    # Duplicate claim ID -> batch-level fail-closed INVALID_CLAIM_IDS
    dup_dec = verify_claims(
        req,
        LegacyPromptOnlyDouble(
            lambda items: [
                {'claim_id': items[0]['claim_id'], 'status': 'SUPPORTED', 'unit_ids': _all_unit_ids(items[0]), 'reason': 'ok', 'missing_conditions': [], 'missing_evidence': []},
                {'claim_id': items[0]['claim_id'], 'status': 'SUPPORTED', 'unit_ids': _all_unit_ids(items[0]), 'reason': 'ok', 'missing_conditions': [], 'missing_evidence': []},
            ]
        ),
    )
    assert dup_dec.trace['judge_status'] == 'INVALID_CLAIM_IDS'
    assert dup_dec.trace['retained_claim_count'] == 0

    # Unknown claim ID -> batch-level fail-closed INVALID_CLAIM_IDS
    unk_dec = verify_claims(
        req,
        LegacyPromptOnlyDouble(
            lambda items: [
                {'claim_id': items[0]['claim_id'], 'status': 'SUPPORTED', 'unit_ids': _all_unit_ids(items[0]), 'reason': 'ok', 'missing_conditions': [], 'missing_evidence': []},
                {'claim_id': 'C_FABRICATED', 'status': 'SUPPORTED', 'unit_ids': [], 'reason': 'ok', 'missing_conditions': [], 'missing_evidence': []},
            ]
        ),
    )
    assert unk_dec.trace['judge_status'] == 'INVALID_CLAIM_IDS'
    assert unk_dec.trace['retained_claim_count'] == 0


# ==============================================================================
# FIX B — Evidence Reference Units & Strict Host Validation (§4)
# ==============================================================================

def test_fix_b_evidence_units_segment_long_passage_losslessly_and_reject_bad_unit_ids():
    k2_text = (
        'Thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp để xác định cá nhân, tổ chức vi phạm được tính từ thời điểm phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật của cá nhân, tổ chức ghi nhận được kết quả cho đến hết ngày cuối cùng của thời hiệu xử phạt vi phạm hành chính đối với hành vi vi phạm quy định tại khoản 1 Điều 6 của Luật Xử lý vi phạm hành chính.\n'
        'Quá thời hạn nêu trên mà người có thẩm quyền không ra quyết định xử phạt theo quy định thì kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp không còn giá trị sử dụng. '
        'Trường hợp cá nhân, tổ chức cố tình trốn tránh, cản trở việc xử phạt thì thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ, phương tiện, thiết bị kỹ thuật do cá nhân, tổ chức cung cấp được tính lại kể từ thời điểm chấm dứt hành vi trốn tránh, cản trở việc xử phạt.'
    )
    p2 = Passage('D168-A-4-K2', k2_text, '4', '2', None)
    ev2 = _ev(2, (p2,))
    units = build_evidence_units(ev2, p2)
    assert len(units) == 3
    for u in units:
        assert p2.text[u.start:u.end] == u.text

    # Invalid / unknown / borrowed unit_id MUST be rejected
    p1 = Passage('D168-A-4-K1', 'Thời hiệu xử phạt vi phạm hành chính là 01 năm.', '4', '1', None)
    ev1 = _ev(1, (p1,))
    u1_id = build_evidence_units(ev1, p1)[0].unit_id

    ans = '- Thời hạn sử dụng kết quả được tính từ lúc thiết bị ghi nhận đến hết ngày cuối cùng của thời hiệu [2].'
    req = VerificationInput('Thời hạn video?', ans, (ev1, ev2))

    # Borrowing EV-001's unit_id for a claim citing [2] MUST fail INVALID_REFERENCES!
    borrowed = verify_claims(
        req,
        LegacyPromptOnlyDouble(
            lambda items: [
                {'claim_id': items[0]['claim_id'], 'status': 'SUPPORTED', 'unit_ids': [u1_id], 'reason': 'wrong unit', 'missing_conditions': [], 'missing_evidence': []}
            ]
        ),
    )
    assert borrowed.trace['judge_status'] == 'INVALID_REFERENCES'
    assert borrowed.trace['retained_claim_count'] == 0

    # Selecting ONLY bare penalty header without operative child MUST fail INVALID_REFERENCES!
    k5 = Passage('A6-K5', 'Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:', '6', '5', None)
    k5_pd = Passage('A6-K5-Pd', 'Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h;', '6', '5', 'đ')
    ev_speed = _ev(1, (k5, k5_pd))
    hdr_uid = build_evidence_units(ev_speed, k5)[0].unit_id
    child_uid = build_evidence_units(ev_speed, k5_pd)[0].unit_id
    speed_req = VerificationInput('Quá tốc độ 12 km/h?', 'Người lái bị phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng khi chạy quá tốc độ 12 km/h [1].', (ev_speed,))

    # Header-only -> rejected!
    hdr_only = verify_claims(
        speed_req,
        LegacyPromptOnlyDouble(lambda items: [{'claim_id': items[0]['claim_id'], 'status': 'SUPPORTED', 'unit_ids': [hdr_uid], 'reason': 'hdr only', 'missing_conditions': [], 'missing_evidence': []}]),
    )
    assert hdr_only.trace['judge_status'] == 'INVALID_REFERENCES'
    # Child-only (omits 4-6M amount) -> rejected!
    child_only = verify_claims(
        speed_req,
        LegacyPromptOnlyDouble(lambda items: [{'claim_id': items[0]['claim_id'], 'status': 'SUPPORTED', 'unit_ids': [child_uid], 'reason': 'child only', 'missing_conditions': [], 'missing_evidence': []}]),
    )
    assert child_only.trace['judge_status'] == 'INVALID_REFERENCES'
    # Both parent + child units -> accepted!
    both_ok = verify_claims(
        speed_req,
        LegacyPromptOnlyDouble(lambda items: [{'claim_id': items[0]['claim_id'], 'status': 'SUPPORTED', 'unit_ids': [hdr_uid, child_uid], 'reason': 'complete bundle', 'missing_conditions': [], 'missing_evidence': []}]),
    )
    assert both_ok.verification.status == VerificationStatus.PASS


# ==============================================================================
# FIX C — Localized Final Revalidation (§5)
# ==============================================================================

def test_fix_c_localized_attachment_prevalidation_keeps_valid_siblings_and_source_only():
    """Replay the exact D4R 07H-L1-06 live defect: uncited claim mentioning 01/07/2026
    gets only EV-002 (no date) from Judge. MUST drop ONLY that claim + attachment, NEVER
    auto-attach EV-005, and MUST retain valid EV-005 table row + EV-001/EV-003 SOURCE_ONLY quotes."""
    p1 = Passage('D151-A37-K1', 'Giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 1, khoản 2, khoản 3, khoản 5 Điều 18 của Nghị định này thì có giá trị theo thời hạn ghi trên giấy phép.', '37', '1', None)
    p2 = Passage('D236-A17-K3', 'Trường hợp giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho xe của lực lượng quân đội không phù hợp với quy định tại Nghị định này thì thu hồi và đề nghị cấp mới.', '17', '3', None)
    p5 = Passage('D236-A18-K1', 'Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.', '18', '1', None)
    ev1 = _ev(1, (p1,), doc='151/2024/nđ-cp', doc_id='D151', applicability={'use': 'source_only', 'conclusion_allowed': False})
    ev2 = _ev(2, (p2,), doc='236/2026/nđ-cp', doc_id='D236', applicability={})
    ev5 = _ev(5, (p5,), doc='236/2026/nđ-cp', doc_id='D236', applicability={})

    ans = (
        '| Văn bản | Điều/Khoản | Nội dung |\n'
        '|---|---|---|\n'
        '| Nghị định 151/2024/NĐ-CP | Điều 37 Khoản 1 | Giấy phép cấp trước ngày Nghị định này có hiệu lực [1] |\n'
        '| Nghị định 236/2026/NĐ-CP | Điều 18 Khoản 1 | “Nghị định này có hiệu lực thi hành từ ngày 01/07/2026.” [5] |\n\n'
        '- **Ngày cấp giấy phép**: Nếu đợt quy định mới là Nghị định 236/2026/NĐ-CP (hiệu lực 01/07/2026), thì giấy phép được cấp trước ngày 01/07/2026.'
    )
    u2 = build_evidence_units(ev2, p2)[0].unit_id
    u5 = build_evidence_units(ev5, p5)[0].unit_id

    def _handler_v2(items):
        out = []
        for it in items:
            if it['rendered_citations'] == [5]:
                out.append({'claim_id': it['claim_id'], 'status': 'SUPPORTED', 'unit_ids': [u5], 'reason': 'date match', 'missing_conditions': [], 'missing_evidence': []})
            else:
                # Judge lazily cites ONLY EV-002 (no 01/07/2026 date!)
                out.append({'claim_id': it['claim_id'], 'status': 'SUPPORTED', 'unit_ids': [u2], 'reason': 'partial ref', 'missing_conditions': [], 'missing_evidence': []})
        return out

    def _handler_legacy_d4r(items):
        out = []
        for it in items:
            if it['rendered_citations'] == [5]:
                out.append({'claim_id': it['claim_id'], 'status': 'SUPPORTED', 'references': [{'evidence_id': 'EV-005', 'passage_id': 'D236-A18-K1', 'quotation': 'Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026'}], 'reason': 'date match', 'missing_conditions': [], 'missing_evidence': []})
            else:
                # Exact D4R live response shape: cites only EV-002 without date -> caught by localized pre-validation!
                out.append({'claim_id': it['claim_id'], 'status': 'SUPPORTED', 'references': [{'evidence_id': 'EV-002', 'passage_id': 'D236-A17-K3', 'quotation': 'được cấp trước ngày Nghị định này'}], 'reason': 'partial ref', 'missing_conditions': [], 'missing_evidence': []})
        return out

    # Question asks both transition and effective date so verified [5] row is directly on-topic
    req = VerificationInput('Giấy phép xe ưu tiên còn hạn có phải đổi ngay không và nghị định mới có hiệu lực từ khi nào?', ans, (ev1, ev2, ev5))

    # Path 1 (b7-judge/2): Stage 4 unit validation rejects incomplete unit_ids immediately, preserving siblings!
    dec_v2 = verify_claims(req, LegacyPromptOnlyDouble(_handler_v2))
    assert dec_v2.withheld is False
    assert dec_v2.trace['final_revalidation'] == 'PASS'
    assert len(dec_v2.trace['judge_invalid_reference_ids']) == 1
    assert '01/07/2026' in dec_v2.final_answer
    assert 'Ngày cấp giấy phép' not in dec_v2.final_answer
    assert 'Nguyên văn:' in dec_v2.final_answer and 'Điều 18' in dec_v2.final_answer

    # Path 2 (legacy b7-judge/1 exact D4R replay): Fix C localized attachment pre-validation drops ONLY that claim!
    dec_leg = verify_claims(req, LegacyPromptOnlyDouble(_handler_legacy_d4r))
    assert dec_leg.withheld is False
    assert dec_leg.trace['final_revalidation'] == 'PASS'
    assert dec_leg.verification.status == VerificationStatus.WARN
    assert len(dec_leg.trace['localized_revalidation_dropped']) == 1
    assert '01/07/2026' in dec_leg.final_answer  # Verified EV-005 row preserved!
    assert 'Ngày cấp giấy phép' not in dec_leg.final_answer  # Bad attached claim dropped!
    assert 'Nguyên văn:' in dec_leg.final_answer and 'Điều 18' in dec_leg.final_answer  # Valid EV-001 SOURCE_ONLY preserved!


# ==============================================================================
# SECTION 6 — Adversarial Deduplication & Dangling Antecedent Safety Guards
# ==============================================================================

@pytest.mark.parametrize(('c1', 'c2'), [
    ('Người điều khiển xe có phải đổi giấy phép ngay khi còn hạn [1].', 'Người điều khiển xe không phải đổi giấy phép ngay khi còn hạn [1].'),
    ('Cơ quan quản lý phải thu hồi giấy phép xe ưu tiên ngay lập tức [1].', 'Cơ quan quản lý không phải thu hồi giấy phép xe ưu tiên ngay lập tức [1].'),
    ('Giấy phép tiếp tục có giá trị chỉ khi xe thuộc lực lượng công an [1].', 'Giấy phép tiếp tục có giá trị trừ khi xe thuộc lực lượng công an [1].'),
    ('Người lái bị phạt từ 4 đến 6 triệu đồng khi chạy quá tốc độ 15 km/h [1].', 'Người lái bị phạt từ 4 đến 6 triệu đồng khi vượt đèn đỏ tại ngã tư [1].'),
    ('Người điều khiển xe mô tô chịu mức phạt này trong khu đông dân cư [1].', 'Người điều khiển xe mô tô chịu mức phạt này trên đường cao tốc [1].'),
])
def test_section6_adversarial_near_duplicates_never_merged_or_propagated(c1, c2):
    p = Passage('P1', 'Quy định xử phạt hành chính trong lĩnh vực giao thông đường bộ đối với các hành vi vi phạm.', '6', '5', None)
    # Use a neutral passage so both claims reach Judge without deterministic mismatch
    ev1 = _ev(1, (Passage('P1', 'Quy định về giấy phép, phương tiện giao thông đường bộ và xử phạt vi phạm hành chính 4.000.000 đồng đến 6.000.000 đồng.', '6', '5', None),))
    ans = f'- {c1}\n- {c2}'
    judge = LegacyPromptOnlyDouble(
        lambda items: [
            {'claim_id': it['claim_id'], 'status': 'SUPPORTED' if i == 0 else 'CONTRADICTED', 'unit_ids': _all_unit_ids(it), 'reason': 'distinct', 'missing_conditions': [], 'missing_evidence': []}
            for i, it in enumerate(items)
        ]
    )
    dec = verify_claims(VerificationInput('Hỏi quy định?', ans, (ev1,)), judge)
    assert len(dec.trace['judge_deduplicated_ids']) == 0
    # If both claims were judgeable, BOTH must be sent independently to the Judge
    judgeable_count = sum(1 for c in dec.trace['claims'] if c['reason'].startswith('JUDGE_'))
    if judgeable_count == 2:
        assert len(judge.packets[0]['claims']) == 2
        assert dec.trace['retained_claim_count'] == 1


def test_section6_dangling_antecedent_dropped_when_usage_window_is_missing():
    p2 = Passage('A4-K2', 'Thời hạn sử dụng kết quả được tính từ thời điểm ghi nhận cho đến hết ngày cuối cùng của thời hiệu. Quá thời hạn nêu trên mà người có thẩm quyền không ra quyết định xử phạt thì kết quả không còn giá trị sử dụng.', '4', '2', None)
    ev2 = _ev(2, (p2,))
    ans = (
        '2. **Thời hạn sử dụng kết quả**\n'
        '   - Điều 4 khoản 2 quy định: thời hạn sử dụng kết quả được tính từ thời điểm thiết bị ghi nhận đến hết ngày cuối cùng của thời hiệu [2].\n'
        '   - Nếu trong thời hạn trên cơ quan có thẩm quyền không ra quyết định xử phạt, kết quả sẽ không còn giá trị sử dụng [2].'
    )
    claims = [c for c in extract_claims(ans) if c.material]
    assert len(claims) == 2
    assert claims[1].dependencies == (claims[0].id,)

    # If antecedent claim 0 fails Judge, dependent claim 1 ("trong thời hạn trên") MUST also be dropped!
    def _drop_first(items):
        out = []
        for it in items:
            if 'từ thời điểm thiết bị ghi nhận' in it['text']:
                out.append({'claim_id': it['claim_id'], 'status': 'UNCERTAIN', 'unit_ids': [], 'reason': 'missing', 'missing_conditions': [], 'missing_evidence': []})
            else:
                out.append({'claim_id': it['claim_id'], 'status': 'SUPPORTED', 'unit_ids': _all_unit_ids(it), 'reason': 'ok', 'missing_conditions': [], 'missing_evidence': []})
        return out

    dec = verify_claims(VerificationInput('Thời hạn video?', ans, (ev2,)), LegacyPromptOnlyDouble(_drop_first))
    assert 'trong thời hạn trên' not in dec.final_answer
    assert 'DEPENDENT_MATERIAL_REMOVED' in dec.verification.issues
