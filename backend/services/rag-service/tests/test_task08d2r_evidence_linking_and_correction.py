"""TASK08D2R comprehensive offline tests: evidence linking, segmentation, deterministic safety,
Judge contract adaptation, bounded deterministic replacement, and final revalidation."""

from dataclasses import replace
import json
from unittest.mock import MagicMock

import pytest

from app.core.models import VerificationStatus
from app.rag.claim_verification import Action, OutcomeClass, SOURCE_NOTICE, verify_claims
from app.rag.verification_inputs import (
    Evidence,
    Passage,
    VerificationInput,
    extract_claims,
    link_evidence,
)
from app.rag.verification_rules import Verdict, assess_claim


FINE_168 = 'Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:'
SPEED_168 = 'Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h.'
DB_151_EXC = 'Bộ Giao thông vận tải có trách nhiệm xây dựng, quản lý cơ sở dữ liệu về đăng kiểm xe cơ giới, xe máy chuyên dùng, trừ xe quân sự, xe công an.'
ADMIN_PROC = 'Cơ quan tiếp nhận phản ánh lưu trữ hồ sơ tại bộ phận tiếp nhận.'
REPEAL_236 = 'Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ.'


def ev(
    index=1,
    text=FINE_168,
    *,
    doc_id='doc:168/2024/nđ-cp',
    doc_num='168/2024/nđ-cp',
    article='6',
    clause='5',
    point=None,
    applicability=None,
    passages=None,
    related_conditions=(),
):
    segs = passages or (Passage(f'p{index}', text, article, clause, point),)
    return Evidence(
        index=index,
        evidence_id=f'e{index}',
        document_id=doc_id,
        document_number=doc_num,
        passages=segs,
        applicability=applicability if applicability is not None else {'conclusion_allowed': True},
        provenance='UNVERIFIED',
        related_conditions=related_conditions,
    )


def req(answer, *sources, question='Mức phạt tiền đối với ô tô chạy quá tốc độ 12 km/h là bao nhiêu?', **kw):
    return VerificationInput(question, answer, sources or (ev(),), resolved_query=question, **kw)


class ScriptedJudge:
    def __init__(self, handler):
        self.handler = handler
        self.packets = []

    def invoke(self, messages):
        packet = json.loads(messages[1]['content'])
        self.packets.append(packet)
        out = self.handler(packet['claims'])
        return {'content': out if isinstance(out, str) else json.dumps({'claims': out})}


# ---------------------------------------------------------------------------
# 1. Three-tier Evidence Linking (EXPLICIT, INHERITED, CANDIDATE, boundaries)
# ---------------------------------------------------------------------------


def test_inherited_intro_citation_and_nested_bullet_list():
    answer = (
        f'- {FINE_168} [1]\n'
        f'  - {SPEED_168}'
    )
    source = ev(1, passages=(Passage('k5', FINE_168, '6', '5'), Passage('k5-pd', SPEED_168, '6', '5', 'đ')))
    r = req(answer, source)
    claims = extract_claims(answer)
    links = link_evidence(claims, r)
    assert links[claims[0].id].link_type == 'EXPLICIT'
    assert links[claims[1].id].link_type == 'INHERITED'
    assert links[claims[1].id].link_reason == 'INTRO_CITATION_LIST'
    assert claims[1].citations == ()  # Internal link stays separate from rendered citations
    decision = verify_claims(r)
    assert decision.verification.status == VerificationStatus.PASS
    assert decision.trace['outcome_class'] == OutcomeClass.FULL_USEFUL_ANSWER.value


def test_inherited_trailing_list_citation_and_parent_child_condition():
    answer = (
        '- Nếu giấy phép cấp trước ngày 01/01/2025, thì:\n'
        '  - Giấy phép có giá trị theo thời hạn ghi trên giấy.\n'
        '  - Cơ quan không bắt buộc đổi ngay.\n'
        '  **[1]**'
    )
    r = req(answer, ev(1, 'Giấy phép có giá trị theo thời hạn ghi trên giấy.'), question='Giấy phép có phải đổi ngay không?')
    claims = extract_claims(answer)
    links = link_evidence(claims, r)
    assert links[claims[2].id].link_type == 'EXPLICIT' and claims[2].citations == (1,)
    assert links[claims[1].id].link_type == 'INHERITED' and links[claims[1].id].link_reason == 'TRAILING_LIST_CITATION'
    assert links[claims[0].id].link_type == 'INHERITED' and links[claims[0].id].link_reason == 'PARENT_CHILD_LIST'
    assert 'nếu' in claims[1].conditions  # Parent condition inherited onto child bullet


def test_inherited_paragraph_end_and_prior_reference_and_table_intro():
    p1 = 'Cơ quan tiếp nhận hồ sơ tại bộ phận một cửa.'
    p2 = 'Người nộp được phép nhận bản sao hồ sơ.'
    answer = f'{p1} {p2} [1]\n\nDo đó, {p2}'
    source = ev(1, passages=(Passage('a', p1, '5', '1'), Passage('b', p2, '5', '2')))
    r = req(answer, source, question='Thủ tục tiếp nhận hồ sơ ghi gì?')
    claims = extract_claims(answer)
    links = link_evidence(claims, r)
    assert links[claims[0].id].link_type == 'INHERITED'
    assert links[claims[0].id].link_reason == 'PARAGRAPH_END_CITATION'
    assert links[claims[1].id].link_type == 'EXPLICIT'
    assert links[claims[2].id].link_type == 'INHERITED'
    assert links[claims[2].id].link_reason == 'EXPLICIT_PRIOR_REFERENCE'

    table_answer = (
        'Bảng tóm tắt quy định [1]:\n\n'
        '| Nội dung |\n| --- |\n'
        f'| {p1} |'
    )
    t_req = req(table_answer, source, question='Quy định ghi gì?')
    t_claims = extract_claims(table_answer)
    t_links = link_evidence(t_claims, t_req)
    row_claim = [c for c in t_claims if c.layout == 'table'][0]
    assert t_links[row_claim.id].link_type == 'INHERITED'
    assert t_links[row_claim.id].link_reason == 'TABLE_INTRO_CITATION'


def test_inherited_never_crosses_section_or_document_boundary_and_marks_ambiguous():
    s1 = ev(1, DB_151_EXC, doc_id='doc:151/2024/nđ-cp', doc_num='151/2024/nđ-cp', article='10', clause='3', point='b')
    s2 = ev(2, FINE_168, doc_id='doc:168/2024/nđ-cp', doc_num='168/2024/nđ-cp', article='6', clause='5')
    # Cross-section boundary: heading breaks inheritance
    cross_sec = (
        f'### 1. Quy định về đăng kiểm\n\n{DB_151_EXC} [1]\n\n'
        '### 2. Mức phạt không trích dẫn\n\nNgười đi bộ vượt đèn đỏ bị phạt 9.000.000 đồng.'
    )
    r1 = req(cross_sec, s1, question='Quy định ghi gì?')
    c1 = [c for c in extract_claims(cross_sec) if '9.000.000' in c.text][0]
    l1 = link_evidence(extract_claims(cross_sec), r1)[c1.id]
    assert l1.link_type == 'NONE'

    # Conflicting citations in same list group -> AMBIGUOUS or CANDIDATE, never silently nearest!
    ambig = (
        '- Quy định áp dụng chung cho các đối tượng:\n'
        '  - Mục một có trích dẫn nguồn một [1].\n'
        '  - Mục hai có trích dẫn nguồn hai [2].\n'
        '  - Mục ba không ghi nguồn và không rõ thuộc văn bản nào.'
    )
    r2 = req(ambig, s1, s2, question='Quy định ghi gì?')
    claims2 = extract_claims(ambig)
    l2 = link_evidence(claims2, r2)[claims2[-1].id]
    assert l2.link_type in ('AMBIGUOUS', 'CANDIDATE')
    assert l2.ambiguous_indices == (1, 2)


def test_wrong_explicit_citation_is_never_silently_rebound_to_other_document():
    s1 = ev(1, DB_151_EXC, doc_id='doc:151/2024/nđ-cp', doc_num='151/2024/nđ-cp', article='10', clause='3', point='b')
    s2 = ev(2, FINE_168, doc_id='doc:168/2024/nđ-cp', doc_num='168/2024/nđ-cp', article='6', clause='5')
    # Claim cites [1] (151/2024) while naming 168/2024 (which exists at [2]) — MUST FAIL, never rebind to [2]!
    answer = f'Theo Nghị định 168/2024/NĐ-CP: {FINE_168} [1]'
    decision = verify_claims(req(answer, s1, s2))
    assert decision.trace['claims'][0]['verdict'] == Verdict.CONTRADICTED.value
    assert decision.trace['claims'][0]['reason'] == 'DOCUMENT_IDENTITY_MISMATCH'
    assert decision.withheld


def test_candidate_selection_is_bounded_never_auto_pass_and_feeds_judge():
    source = ev(1, passages=(Passage('k5', FINE_168, '6', '5'), Passage('k5-pd', SPEED_168, '6', '5', 'đ')))
    answer = 'Người lái ô tô vượt quá tốc độ từ 10 đến 20 km/h sẽ chịu khung phạt 4 triệu đến 6 triệu đồng.'
    r = req(answer, source)
    det = verify_claims(r)
    c_trace = det.trace['claims'][0]
    assert c_trace['link_type'] == 'CANDIDATE'
    assert c_trace['verdict'] == Verdict.UNCERTAIN.value
    assert c_trace['reason'] == 'CANDIDATE_SEMANTIC_REVIEW_REQUIRED'
    assert c_trace['judgeable'] is True
    assert c_trace['candidate_count'] >= 1
    assert det.withheld  # Never auto-PASS deterministically from candidate overlap!

    # Now with mocked Judge returning validated admitted candidate reference
    judge = ScriptedJudge(lambda items: [{
        'claim_id': items[0]['claim_id'],
        'status': 'SUPPORTED',
        'references': [{'evidence_id': 'e1', 'passage_id': 'k5', 'quotation': FINE_168}],
        'reason': 'entailed by candidate',
        'missing_conditions': [],
        'missing_evidence': [],
    }])
    mocked = verify_claims(r, judge)
    assert mocked.verification.status == VerificationStatus.PASS
    assert judge.packets[0]['claims'][0]['link_type'] == 'CANDIDATE'
    assert judge.packets[0]['claims'][0]['rendered_citations'] == []


# ---------------------------------------------------------------------------
# 2. Claim Segmentation Tests
# ---------------------------------------------------------------------------


def test_segmentation_compound_sentences_quotes_headings_and_caveats():
    # Compound semicolon split when independent legal predicates, NOT when followed by exception or dependent ref
    compound = f'{FINE_168} [1]; Nghị định 168/2024/NĐ-CP có hiệu lực từ ngày 01/01/2025 [2].'
    parts = extract_claims(compound)
    assert len(parts) == 2
    assert 'COMPOUND_SEMICOLON_SPLIT' in parts[0].segmentation_notes

    with_exc = 'Phạt tiền từ 4 đến 6 triệu đồng đối với xe ô tô; trừ trường hợp xe ưu tiên [1].'
    assert len(extract_claims(with_exc)) == 1

    # Quote with internal period must NOT split
    quoted = 'Nguyên văn: “Câu thứ nhất về hiệu lực. Câu thứ hai về phạm vi áp dụng.” [1]'
    assert len(extract_claims(quoted)) == 1

    # Heading with legal conclusion vs pure structural heading
    headings = '### 1. Mức phạt tiền\n\n### 2. Thời điểm có hiệu lực\n\n### Xe ô tô vượt 12 km/h bị phạt 99 triệu đồng'
    h1, h2, h3 = extract_claims(headings)
    assert not h1.material and not h2.material
    assert h3.material and 'HEADING_WITH_LEGAL_CONCLUSION' in h3.segmentation_notes

    # Caveat with material assertion vs pure neutral limitation
    caveats = (
        'Lưu ý: Chưa đủ căn cứ để kết luận hiệu lực tại thời điểm hỏi.\n\n'
        'Lưu ý: Chưa xác minh hiệu lực, nhưng người điều khiển vẫn bị phạt 99 triệu đồng.'
    )
    cv1, cv2 = extract_claims(caveats)
    assert not cv1.material
    assert cv2.material and 'CAVEAT_WITH_MATERIAL_ASSERTION' in cv2.segmentation_notes


def test_thuc_hien_hanh_vi_not_misread_as_hien_hanh_and_duration_normalization():
    s = ev(1, 'Phạt tiền từ 1.000.000 đồng đến 2.000.000 đồng đối với hành vi vi phạm tụ tập cổ vũ.', applicability={})
    bad = 'Người thực hiện hành vi tụ tập cổ vũ bị phạt tiền từ 10.000.000 đồng đến 20.000.000 đồng [1].'
    out = verify_claims(req(bad, s))
    assert out.trace['claims'][0]['verdict'] == Verdict.CONTRADICTED.value
    assert out.trace['claims'][0]['reason'] == 'AMOUNT_MISMATCH'

    # "một năm" == "01 năm" -> semantic review, NOT false DEADLINE_MISMATCH
    d_ev = ev(1, 'Thời hiệu xử phạt vi phạm hành chính là 01 năm.')
    d_claim = 'Cơ quan có tối đa một năm để xử phạt vi phạm hành chính [1].'
    d_out = verify_claims(req(d_claim, d_ev, question='Thời hiệu xử phạt là bao lâu?'))
    assert d_out.trace['claims'][0]['verdict'] == Verdict.UNCERTAIN.value
    assert d_out.trace['claims'][0]['reason'] == 'SEMANTIC_REVIEW_REQUIRED'


# ---------------------------------------------------------------------------
# 3. Deterministic Safety Review Tests (Section 5)
# ---------------------------------------------------------------------------


def test_deterministic_safety_edge_cases():
    # Parent provision condition omitted even when child passage matches verbatim!
    child_text = 'Cơ quan cấp lại giấy phép trong 5 ngày.'
    parent_text = 'Chỉ khi giấy phép còn hạn sử dụng, áp dụng thủ tục sau:'
    e_parent = ev(
        1,
        passages=(Passage('k1', parent_text, '7', '1', None), Passage('k1-pa', child_text, '7', '1', 'a')),
    )
    out_parent = verify_claims(req(child_text + ' [1]', e_parent, question='Thủ tục cấp lại giấy phép?'))
    assert out_parent.trace['claims'][0]['verdict'] == Verdict.INCOMPLETE.value
    assert out_parent.trace['claims'][0]['reason'] == 'APPLICABILITY_CONDITION_OMITTED'

    # Related operative clause exception omitted -> omission_detected=True & MATERIAL_EXCEPTION_OMITTED
    e_rel = ev(1, 'Bộ Giao thông vận tải quản lý dữ liệu đăng kiểm.', related_conditions=('trừ xe quân sự, xe công an',))
    out_rel = verify_claims(req('Bộ Giao thông vận tải quản lý dữ liệu đăng kiểm. [1]', e_rel, question='Cơ quan nào quản lý?'))
    assert out_rel.trace['claims'][0]['verdict'] == Verdict.INCOMPLETE.value
    assert out_rel.trace['claims'][0]['omitted_exception'] is True
    assert out_rel.trace['omission_detected'] is True
    assert 'MATERIAL_EXCEPTION_OMITTED' in out_rel.verification.issues

    # Exact passage equality with missing as_of_date on CURRENT_LAW claim -> APPLICABILITY_METADATA_UNKNOWN
    e_no_asof = ev(1, 'Cơ quan đang áp dụng mức thu 500.000 đồng.', applicability={'conclusion_allowed': True})
    out_asof = verify_claims(req('Cơ quan đang áp dụng mức thu 500.000 đồng. [1]', e_no_asof, as_of='2025-03-01'))
    assert out_asof.trace['claims'][0]['verdict'] == Verdict.UNCERTAIN.value
    assert out_asof.trace['claims'][0]['reason'] == 'APPLICABILITY_METADATA_UNKNOWN'

    # Single-value points deduction mismatch (02 vs 4)
    e_pts = ev(1, 'Người điều khiển xe bị trừ 02 điểm giấy phép lái xe.')
    out_pts = verify_claims(req('Người điều khiển xe bị trừ 4 điểm giấy phép lái xe. [1]', e_pts))
    assert out_pts.trace['claims'][0]['verdict'] == Verdict.CONTRADICTED.value
    assert out_pts.trace['claims'][0]['reason'] == 'POINTS_MISMATCH'

    # Cross-branch amount + sanction across two passages
    b1 = ev(1, 'Người điều khiển xe ô tô bị phạt từ 4 đến 6 triệu đồng.')
    b2 = ev(2, 'Người điều khiển xe mô tô bị phạt từ 2 đến 3 triệu đồng và tịch thu phương tiện.')
    cross = 'Người điều khiển xe ô tô bị phạt từ 4 đến 6 triệu đồng và tịch thu phương tiện. [1][2]'
    out_cross = verify_claims(req(cross, b1, b2))
    assert out_cross.trace['claims'][0]['verdict'] == Verdict.UNSUPPORTED.value
    assert out_cross.trace['claims'][0]['reason'] == 'CROSS_BRANCH_SANCTION_OR_AMOUNT_UNSUPPORTED'


# ---------------------------------------------------------------------------
# 4. Judge Priority Budgeting & Adversarial Contract Tests
# ---------------------------------------------------------------------------


def test_judge_prioritizes_main_conclusion_under_tight_budget_and_rejects_source_only_proof():
    bg_ev = ev(1, 'Cơ sở dữ liệu lưu trữ tập trung tại cơ quan quản lý chuyên ngành.', doc_id='doc:151/2024/nđ-cp', doc_num='151/2024/nđ-cp', article='15', clause='1')
    fine_ev = ev(2, FINE_168, doc_id='doc:168/2024/nđ-cp', doc_num='168/2024/nđ-cp', article='6', clause='5')
    filler = 'Bối cảnh chung ' + ('nội dung tham khảo ' * 30) + '[1].'
    conclusion = 'Kết luận: người lái ô tô chạy vượt tốc độ chịu khung phạt tiền từ 4 đến 6 triệu đồng [2].'
    answer = filler + '\n\n' + conclusion
    judge = ScriptedJudge(lambda items: [{
        'claim_id': items[0]['claim_id'],
        'status': 'SUPPORTED',
        'references': [{'evidence_id': 'e2', 'passage_id': 'p2', 'quotation': FINE_168}],
        'reason': 'verified conclusion',
        'missing_conditions': [],
        'missing_evidence': [],
    }])
    # Tight budget fits only 1 claim -> MUST pick the fine conclusion (not the first background claim!)
    out = verify_claims(req(answer, bg_ev, fine_ev, question='Mức phạt tiền đối với ô tô chạy quá tốc độ là bao nhiêu?'), judge, max_user_chars=1550)
    assert len(judge.packets) == 1 and len(judge.packets[0]['claims']) == 1
    assert 'khung phạt tiền' in judge.packets[0]['claims'][0]['text']
    assert conclusion in out.final_answer and filler not in out.final_answer

    # Adversarial: Judge attempts SUPPORTED while reporting missing_conditions -> rejected!
    adv = ScriptedJudge(lambda items: [{
        'claim_id': items[0]['claim_id'],
        'status': 'SUPPORTED',
        'references': [{'evidence_id': 'e2', 'passage_id': 'p2', 'quotation': FINE_168}],
        'reason': 'claimed supported despite missing condition',
        'missing_conditions': ['quá tốc độ 10-20 km/h'],
        'missing_evidence': [],
    }])
    adv_out = verify_claims(req(conclusion, fine_ev), adv)
    assert adv_out.trace['judge_status'] == 'INVALID_REFERENCES'
    assert adv_out.verification.status != VerificationStatus.PASS


# ---------------------------------------------------------------------------
# 5. Bounded Deterministic Replacement, Off-topic Blocking & Final Revalidation
# ---------------------------------------------------------------------------


def test_bounded_deterministic_replacement_requires_strict_preconditions_and_revalidates():
    # Preconditions satisfied -> REPLACE_SPAN succeeds and passes B7.5 revalidation
    good_ev = ev(1, FINE_168, applicability={'conclusion_allowed': True})
    wrong = 'Người điều khiển xe bị phạt từ 9.000.000 đồng đến 12.000.000 đồng. [1]'
    ok = verify_claims(req(wrong, good_ev))
    assert ok.trace['action'] == Action.REPLACE_SPAN.value
    assert ok.trace['replaced_claim_count'] == 1
    assert ok.trace['final_revalidation'] == 'PASS'
    assert '4.000.000 đồng đến 6.000.000 đồng' in ok.final_answer
    assert '9.000.000' not in ok.final_answer

    # Unknown applicability ({}) -> replacement REFUSED (never fabricates verified applied conclusion!)
    unknown_ev = ev(1, FINE_168, applicability={})
    no_rep = verify_claims(req(wrong, unknown_ev))
    assert no_rep.trace['replaced_claim_count'] == 0
    assert no_rep.trace['action'] != Action.REPLACE_SPAN.value

    # Conflicting evidence on same provision -> replacement REFUSED!
    conflict_ev = ev(
        2,
        'Phạt tiền từ 2.000.000 đồng đến 3.000.000 đồng đối với người điều khiển xe.',
        article='6', clause='5', applicability={'conclusion_allowed': True},
    )
    conf = verify_claims(req(wrong, good_ev, conflict_ev))
    assert conf.trace['replaced_claim_count'] == 0


def test_off_topic_peripheral_remnant_is_not_treated_as_useful_partial_answer():
    # Fine question: admin procedure survives, fine claim fails -> MUST block off-topic partial and surface SOURCE_ONLY!
    e_admin = ev(1, ADMIN_PROC, article='49', clause='1', applicability={})
    e_fine = ev(2, FINE_168, article='6', clause='5', applicability={})
    answer = f'{ADMIN_PROC} [1]\n\nNgười điều khiển xe bị phạt tiền 99.000.000 đồng. [2]'
    out = verify_claims(req(answer, e_admin, e_fine, question='Mức phạt tiền đối với ô tô vượt tốc độ là bao nhiêu?'))
    assert out.trace['off_topic_partial_blocked'] is True
    assert out.trace['outcome_class'] == OutcomeClass.RELEVANT_SOURCE_ONLY.value
    assert ADMIN_PROC not in out.final_answer
    assert SOURCE_NOTICE in out.final_answer
    assert '4.000.000 đồng đến 6.000.000 đồng' in out.final_answer

    # Amendment question: only admin procedure survives, amendment claim has wrong doc identity -> WITHHOLD
    e_amend = ev(2, REPEAL_236, doc_id='doc:236/2026/nđ-cp', doc_num='236/2026/nđ-cp', article='16', clause='5', applicability={})
    amend_ans = f'{ADMIN_PROC} [1]\n\nNghị định 999/2026/NĐ-CP bãi bỏ toàn bộ Nghị định 184/2025/NĐ-CP. [2]'
    out2 = verify_claims(req(amend_ans, e_admin, e_amend, question='Nghị định 236/2026/NĐ-CP bãi bỏ quy định nào?'))
    assert out2.trace['off_topic_partial_blocked'] is True
    assert out2.withheld is True
    assert out2.trace['outcome_class'] == OutcomeClass.WITHHELD_OR_UNHELPFUL.value
    assert ADMIN_PROC not in out2.final_answer
