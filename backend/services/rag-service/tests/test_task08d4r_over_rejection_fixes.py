"""Focused offline tests for TASK08D4R Fixes A, B, C, D and Evaluation Runner §11 corrections."""

import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from app.core.models import VerificationStatus
from app.rag.claim_verification import verify_claims
from app.rag.verification_inputs import (
    Evidence,
    Passage,
    VerificationInput,
    extract_claims,
    link_evidence,
    select_candidates,
)
from app.rag.verification_rules import Verdict, assess_claim


class ScriptedJudge:
    def __init__(self, handler):
        self.handler = handler
        self.packets = []

    def invoke(self, messages):
        packet = json.loads(messages[1]['content'])
        self.packets.append(packet)
        out = self.handler(packet['claims'])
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


def _ok_reply(entry, status='SUPPORTED', **overrides):
    refs = [
        {
            'evidence_id': p['evidence_id'],
            'passage_id': p['passage_id'],
            'quotation': p['text'][:120].strip(),
        }
        for p in entry['passages']
    ]
    return {
        'claim_id': entry['claim_id'],
        'status': status,
        'references': refs,
        'reason': 'supported by passage',
        'missing_conditions': [],
        'missing_evidence': [],
        **overrides,
    }


# ==============================================================================
# FIX A — Fact-Dependent Verification (§4)
# ==============================================================================

def test_fix_a_general_rule_allowed_with_missing_specific_article_and_document_scope():
    k2 = Passage('A16-K2', 'Phạt tiền từ 1.000.000 đồng đến 2.000.000 đồng đối với một trong các hành vi vi phạm sau đây:', '16', '2', None)
    k2_pd = Passage('A16-K2-Pd', 'Điều khiển xe gắn biển số không đúng với chứng nhận đăng ký xe hoặc gắn biển số không do cơ quan có thẩm quyền cấp (kể cả rơ moóc);', '16', '2', 'd')
    k4 = Passage('A16-K4', 'Ngoài việc bị phạt tiền, người điều khiển phương tiện thực hiện hành vi vi phạm còn bị áp dụng các hình thức xử phạt bổ sung sau đây:', '16', '4', None)
    k4_pa = Passage('A16-K4-Pa', 'Thực hiện hành vi quy định tại điểm d khoản 2 Điều này bị tịch thu biển số xe;', '16', '4', 'a')
    ev1 = _ev(1, (k2, k2_pd))
    ev2 = _ev(2, (k4, k4_pa))

    ans = (
        '**Kết luận**\n\n'
        '- Khi bạn lái xe máy chuyên dùng kéo rơ moóc mà biển số gắn trên xe không khớp với giấy đăng ký, '
        'bạn sẽ bị phạt tiền từ 1.000.000 đ đến 2.000.000 đ [1].\n'
        '- Đồng thời, biển số xe sẽ bị tịch thu theo quy định bổ sung [2].'
    )
    for bf in (('specific_article',), ('document_scope',)):
        judge = ScriptedJudge(lambda items: [_ok_reply(it) for it in items])
        req = VerificationInput(
            'Tôi lái xe máy chuyên dùng kéo rơ moóc, biển không khớp giấy đăng ký. Có bị tịch thu biển không?',
            ans,
            (ev1, ev2),
            blocking_facts=bf,
            confirmed_facts=('vehicle_type',),
            vehicle_groups=('xe máy chuyên dùng',),
        )
        dec = verify_claims(req, judge)
        assert dec.verification.status == VerificationStatus.PASS
        assert '1.000.000' in dec.final_answer and 'tịch thu' in dec.final_answer
        assert all(c['reason'] != 'REQUIRED_USER_FACT_MISSING' for c in dec.trace['claims'])


def test_fix_a_conditional_fine_with_unknown_incident_date_retained():
    p = Passage('A6-K5-Pd', 'Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với hành vi chạy quá tốc độ từ 10 km/h đến 20 km/h.', '6', '5', 'đ')
    ans = 'Nếu vi phạm xảy ra từ ngày 01/01/2025, người lái xe bị phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng [1].'
    # Date 01/01/2025 not in passage -> use passage without date to isolate fact-dependency check cleanly
    ans_cond = 'Nếu hành vi vi phạm thuộc phạm vi áp dụng của Nghị định 168/2024/NĐ-CP, người điều khiển bị phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng [1].'
    judge = ScriptedJudge(lambda items: [_ok_reply(it) for it in items])
    req = VerificationInput('Phạt quá tốc độ 12 km/h?', ans_cond, (_ev(1, (p,)),), blocking_facts=('incident_date',))
    dec = verify_claims(req, judge)
    assert dec.verification.status == VerificationStatus.PASS
    assert dec.trace['claims'][0]['reason'] != 'REQUIRED_USER_FACT_MISSING'


def test_fix_a_exact_calendar_deadline_with_missing_date_rejected():
    p = Passage('A4-K1', 'Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm.', '4', '1', None)
    ans = 'Nếu bạn gửi video hôm nay, thời hạn sử dụng kết quả sẽ hết hạn vào ngày 15/06/2026 [1].'
    judge = MagicMock()
    req = VerificationInput('Video hết hạn ngày nào?', ans, (_ev(1, (p,)),), blocking_facts=('incident_date',))
    dec = verify_claims(req, judge)
    assert dec.trace['claims'][0]['reason'] == 'REQUIRED_USER_FACT_MISSING'
    assert dec.verification.status != VerificationStatus.PASS
    judge.invoke.assert_not_called()


def test_fix_a_wrong_vehicle_scope_and_missing_condition_still_rejected():
    p_veh = Passage('A6-K5', 'Người điều khiển xe ô tô bị phạt từ 4.000.000 đồng đến 6.000.000 đồng.', '6', '5', None)
    dec_veh = verify_claims(
        VerificationInput(
            'Tôi lái mô tô',
            'Người điều khiển xe ô tô bị phạt từ 4.000.000 đồng đến 6.000.000 đồng [1].',
            (_ev(1, (p_veh,)),),
            blocking_facts=('specific_article',),
            vehicle_groups=('mô tô',),
        )
    )
    assert dec_veh.trace['claims'][0]['reason'] == 'CONFIRMED_VEHICLE_SCOPE_MISMATCH'

    p_cond = Passage('A17-K3', 'Trường hợp giấy phép cấp cho xe của lực lượng quân đội không phù hợp với quy định tại Nghị định này thì phải thu hồi và đề nghị cấp mới.', '17', '3', None)
    dec_cond = verify_claims(
        VerificationInput(
            'Xe quân đội có phải thu hồi không?',
            'Cơ quan phải thu hồi và đề nghị cấp mới giấy phép cho xe quân đội [1].',
            (_ev(1, (p_cond,)), doc_id := None) if False else (_ev(1, (p_cond,), doc='236/2026/nđ-cp'),),
            blocking_facts=('document_scope',),
        )
    )
    assert dec_cond.trace['claims'][0]['reason'] == 'APPLICABILITY_CONDITION_OMITTED'


# ==============================================================================
# FIX B — Cross-Reference & Evidence Attribution (§5)
# ==============================================================================

def test_fix_b_embedded_cross_references_retained_and_wrong_source_rejected():
    p37 = Passage(
        'D151-A37-K1',
        'Giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 1, khoản 2, khoản 3, khoản 5 Điều 18 của Nghị định này thì có giá trị theo thời hạn ghi trên giấy phép; giấy phép cấp cho các đối tượng quy định tại khoản 6, khoản 7, khoản 8 Điều 18 của Nghị định này thì thực hiện thủ tục đề nghị cấp mới.',
        '37', '1', None,
    )
    ev151 = _ev(1, (p37,), doc='151/2024/nđ-cp', doc_id='D151-2024-ND-CP')

    # Article 37 citing Article 18 -> must NOT trigger PROVISION_IDENTITY_MISMATCH
    ans_ok = 'Theo Điều 37 Khoản 1 Nghị định 151/2024/NĐ-CP, nếu giấy phép thuộc đối tượng quy định tại khoản 1, 2, 3, 5 Điều 18 thì có giá trị theo thời hạn ghi trên giấy phép [1].'
    judge = ScriptedJudge(lambda items: [_ok_reply(it) for it in items])
    dec_ok = verify_claims(VerificationInput('Có phải đổi ngay không?', ans_ok, (ev151,)), judge)
    assert dec_ok.verification.status == VerificationStatus.PASS
    assert dec_ok.trace['claims'][0]['reason'] == 'JUDGE_SUPPORTED'

    # Article 16 point a clause 4 citing point d clause 2 -> must NOT trigger PROVISION_IDENTITY_MISMATCH
    p16_4 = Passage('A16-K4', 'Ngoài việc bị phạt tiền, người điều khiển phương tiện còn bị áp dụng hình thức xử phạt bổ sung sau đây:', '16', '4', None)
    p16_4a = Passage('A16-K4-Pa', 'Thực hiện hành vi quy định tại điểm d khoản 2 Điều này bị tịch thu biển số xe;', '16', '4', 'a')
    ev16 = _ev(1, (p16_4, p16_4a))
    ans_16 = 'Theo điểm a khoản 4 Điều 16, hành vi quy định tại điểm d khoản 2 Điều 16 bị tịch thu biển số xe [1].'
    judge2 = ScriptedJudge(lambda items: [_ok_reply(it) for it in items])
    dec_16 = verify_claims(VerificationInput('Tịch thu biển?', ans_16, (ev16,)), judge2)
    assert dec_16.verification.status == VerificationStatus.PASS

    # Wrong source article -> MUST still be rejected as PROVISION_IDENTITY_MISMATCH
    ans_wrong_art = 'Theo Điều 18 Nghị định 151/2024/NĐ-CP: giấy phép có giá trị theo thời hạn ghi trên giấy phép [1].'
    dec_wrong_art = verify_claims(VerificationInput('Hỏi', ans_wrong_art, (ev151,)))
    assert dec_wrong_art.trace['claims'][0]['reason'] == 'PROVISION_IDENTITY_MISMATCH'

    # Wrong document -> MUST still be rejected as DOCUMENT_IDENTITY_MISMATCH
    ans_wrong_doc = 'Theo Điều 37 Khoản 1 Nghị định 236/2026/NĐ-CP: giấy phép có giá trị theo thời hạn [1].'
    dec_wrong_doc = verify_claims(VerificationInput('Hỏi', ans_wrong_doc, (ev151,)))
    assert dec_wrong_doc.trace['claims'][0]['reason'] == 'DOCUMENT_IDENTITY_MISMATCH'


def test_fix_b_amendment_source_and_target_distinguished():
    p27 = Passage(
        'D184-A27-K3',
        'Sửa đổi, bổ sung điểm a và điểm b khoản 3 Điều 10 như sau: Bộ Công an xây dựng CSDL đăng ký xe.',
        '27', '3', None,
    )
    ev184 = _ev(1, (p27,), doc='184/2025/nđ-cp', doc_id='D184-2025-ND-CP')
    ans_ok = 'Điều 27 khoản 3 Nghị định 184/2025/NĐ-CP sửa đổi, bổ sung điểm a và b khoản 3 Điều 10 [1].'
    judge = ScriptedJudge(lambda items: [_ok_reply(it) for it in items])
    dec_ok = verify_claims(VerificationInput('Sửa đổi gì?', ans_ok, (ev184,)), judge)
    assert dec_ok.trace['claims'][0]['reason'] != 'AMENDMENT_TARGET_PROVISION_UNSUPPORTED'
    assert dec_ok.verification.status == VerificationStatus.PASS

    ans_bad_target = 'Điều 27 khoản 3 Nghị định 184/2025/NĐ-CP sửa đổi, bổ sung Điều 99 [1].'
    dec_bad = verify_claims(VerificationInput('Sửa đổi gì?', ans_bad_target, (ev184,)))
    assert dec_bad.trace['claims'][0]['reason'] == 'AMENDMENT_TARGET_PROVISION_UNSUPPORTED'


def test_fix_b_nd151_passage_not_displaced_by_nd236_art18_distractor():
    p151 = Passage(
        'D151-A37-K1',
        'Giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho các đối tượng quy định tại khoản 1, khoản 2, khoản 3, khoản 5 Điều 18 của Nghị định này thì có giá trị theo thời hạn ghi trên giấy phép.',
        '37', '1', None,
    )
    p236_18 = Passage('D236-A18-K1', 'Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.', '18', '1', None)
    p236_17 = Passage(
        'D236-A17-K3',
        'Trường hợp giấy phép sử dụng thiết bị phát tín hiệu của xe ưu tiên được cấp trước ngày Nghị định này có hiệu lực cho xe của lực lượng quân đội không phù hợp với quy định tại Nghị định này thì thu hồi và đề nghị cấp mới.',
        '17', '3', None,
    )
    ev1 = _ev(1, (p151,), doc='151/2024/nđ-cp', doc_id='D151-2024-ND-CP')
    ev2 = _ev(2, (p236_17,), doc='236/2026/nđ-cp', doc_id='D236-2026-ND-CP')
    ev5 = _ev(5, (p236_18,), doc='236/2026/nđ-cp', doc_id='D236-2026-ND-CP')

    ans = '- Không cần đổi ngay nếu giấy phép của bạn thuộc khoản 1, 2, 3, 5 Điều 18 và thời hạn ghi trên giấy còn hiệu lực.'
    req = VerificationInput('Giấy phép xe ưu tiên còn hạn có phải đổi ngay không?', ans, (ev1, ev2, ev5))
    c = [x for x in extract_claims(ans) if x.material][0]
    cands = select_candidates(c, req)
    cand_ids = [p.node_id for _, p in cands]
    assert cand_ids[0] == 'D151-A37-K1'
    assert 'D236-A18-K1' not in cand_ids


# ==============================================================================
# FIX C — Judge Quotation Safety & Per-Claim Isolation (§6)
# ==============================================================================

def test_fix_c_invalid_ellipsis_quote_isolates_only_bad_claim_and_preserves_valid_siblings():
    p1 = Passage('A4-K1', 'Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm.', '4', '1', None)
    p2 = Passage(
        'A4-K2',
        'Quá thời hạn nêu trên mà người có thẩm quyền không ra quyết định xử phạt theo quy định thì kết quả thu thập được không còn giá trị sử dụng. Trường hợp cá nhân, tổ chức cố tình trốn tránh, cản trở việc xử phạt thì thời hạn sử dụng kết quả được tính lại kể từ thời điểm chấm dứt hành vi trốn tránh, cản trở việc xử phạt.',
        '4', '2', None,
    )
    ev1, ev2 = _ev(1, (p1,)), _ev(2, (p2,))
    ans = (
        '- Thời hiệu xử phạt vi phạm hành chính về giao thông đường bộ là 01 năm [1].\n'
        '- Nếu quá thời hạn mà cơ quan có thẩm quyền không ra quyết định xử phạt thì kết quả không còn giá trị sử dụng [2].'
    )

    def _script(items):
        # Claim 1 has valid verbatim short quote; Claim 2 uses ellipsis '...' -> must be rejected while Claim 1 is retained!
        out = []
        for it in items:
            if it['rendered_citations'] == [1]:
                out.append({
                    'claim_id': it['claim_id'],
                    'status': 'SUPPORTED',
                    'references': [{'evidence_id': 'EV-001', 'passage_id': 'A4-K1', 'quotation': 'giao thông đường bộ là 01 năm.'}],
                    'reason': 'exact short verbatim quote',
                    'missing_conditions': [],
                    'missing_evidence': [],
                })
            else:
                out.append({
                    'claim_id': it['claim_id'],
                    'status': 'SUPPORTED',
                    'references': [{'evidence_id': 'EV-002', 'passage_id': 'A4-K2', 'quotation': 'Quá thời hạn nêu trên... không còn giá trị sử dụng.'}],
                    'reason': 'ellipsis quote must fail',
                    'missing_conditions': [],
                    'missing_evidence': [],
                })
        return out

    dec = verify_claims(VerificationInput('Thời hạn sử dụng video?', ans, (ev1, ev2)), ScriptedJudge(_script))
    assert dec.trace['judge_status'] == 'INVALID_REFERENCES'
    assert len(dec.trace['judge_invalid_reference_ids']) == 1
    assert dec.verification.status == VerificationStatus.WARN
    assert '01 năm' in dec.final_answer
    assert 'không còn giá trị sử dụng' not in dec.final_answer


def test_fix_c_fabricated_recording_date_limitation_formula_rejected_deterministically():
    p1 = Passage('A4-K1', 'Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm.', '4', '1', None)
    p2 = Passage('A4-K2', 'Thời hạn sử dụng kết quả được tính từ thời điểm thiết bị ghi nhận được kết quả cho đến hết ngày cuối cùng của thời hiệu xử phạt vi phạm hành chính.', '4', '2', None)
    ans = 'Video chỉ có giá trị đến hết ngày cuối cùng của thời hiệu 1 năm tính từ thời điểm vi phạm (hoặc từ thời điểm ghi hình nếu gần thời điểm vi phạm) [1][2].'
    judge = MagicMock()
    dec = verify_claims(VerificationInput('Thời hạn video?', ans, (_ev(1, (p1,)), _ev(2, (p2,)))), judge)
    assert dec.trace['claims'][0]['verdict'] == Verdict.CONTRADICTED
    assert dec.trace['claims'][0]['reason'] == 'DEADLINE_ANCHOR_MISMATCH'
    judge.invoke.assert_not_called()


# ==============================================================================
# FIX D — Claim Segmentation, Passive Wording, Stray Punctuation, SOURCE_ONLY (§7)
# ==============================================================================

def test_fix_d_numbered_headings_not_material_and_no_stray_semicolon_after_ket_luan():
    p1 = Passage('P1', 'Nghị định này có hiệu lực thi hành từ ngày 01 tháng 7 năm 2026.', '18', '1', None)
    p2 = Passage('P2', 'Nghị định 236 bãi bỏ khoản 3 Điều 27 Nghị định 184.', '16', '5', None)
    ans = (
        '1. **Hiệu lực thi hành**\n'
        '   - Nghị định 236 có hiệu lực từ 01/07/2026 [1].\n\n'
        '2. **Mục không có căn cứ**\n'
        '   - Cơ quan được phạt 99 triệu đồng; đồng thời tịch thu toàn bộ hồ sơ [2].\n\n'
        '**Kết luận**\n'
        '- Cơ quan được phạt 99 triệu đồng; đồng thời tịch thu toàn bộ hồ sơ [2].'
    )
    claims = extract_claims(ans)
    # Numbered bold headings must be non-material and never split into '1.' + '**Hiệu lực thi hành**'
    assert not any(c.text.strip() in ('1.', '2.') for c in claims)
    headings = [c for c in claims if 'Hiệu lực thi hành' in c.text or 'Mục không có căn cứ' in c.text]
    assert all(not h.material for h in headings)

    judge = ScriptedJudge(lambda items: [_ok_reply(it) for it in items])
    dec = verify_claims(VerificationInput('Hiệu lực nghị định 236?', ans, (_ev(1, (p1,), doc='236/2026/nđ-cp'), _ev(2, (p2,), doc='236/2026/nđ-cp'))), judge)
    assert '01/07/2026' in dec.final_answer
    assert '**Kết luận**' not in dec.final_answer
    assert 'Mục không có căn cứ' not in dec.final_answer
    assert '\n;' not in dec.final_answer and not dec.final_answer.strip().endswith(';')


def test_fix_d_source_only_never_emits_bare_sanction_header_without_operative_child():
    bare_hdr = Passage('A6-K5', 'Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:', '6', '5', None)
    ev_hdr_only = _ev(1, (bare_hdr,), applicability={'conclusion_allowed': False})
    dec = verify_claims(VerificationInput('Phạt bao nhiêu?', 'Phạt 4 đến 6 triệu đồng [1].', (ev_hdr_only,)))
    assert dec.trace['action'] != 'SOURCE_ONLY'
    assert 'sau đây:' not in dec.final_answer


def test_fix_d_equivalent_claims_deduplicated_strictly_without_merging_distinct_amounts():
    p1 = Passage('A16-K5', 'Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ.', '16', '5', None)
    ev1 = _ev(1, (p1,), doc='236/2026/nđ-cp')
    ans = (
        '- Nghị định 236/2026/NĐ-CP bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định 184/2025/NĐ-CP [1].\n\n'
        '**Nghị định 236/2026/NĐ-CP** bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định 184/2025/NĐ-CP [1].'
    )
    judge = ScriptedJudge(lambda items: [_ok_reply(it) for it in items])
    dec = verify_claims(VerificationInput('Bãi bỏ gì?', ans, (ev1,)), judge)
    assert dec.verification.status == VerificationStatus.PASS
    assert len(judge.packets) == 1
    assert len(judge.packets[0]['claims']) == 1
    assert len(dec.trace['judge_deduplicated_ids']) == 1


# ==============================================================================
# SECTION 11 — Evaluation Runner Corrections
# ==============================================================================

def _load_runner_module():
    runner_path = Path(__file__).resolve().parents[4] / 'evaluation' / 'scripts' / 'b7' / 'run_paired_b7_eval.py'
    spec = importlib.util.spec_from_file_location('run_paired_b7_eval_testmod', runner_path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_section11_runner_warn_metrics_and_resume_compatibility(tmp_path):
    mod = _load_runner_module()
    out_dir = tmp_path / 'run1'
    manifest = {
        'schema': 'b7-paired-eval-manifest/2',
        'run_id': 'test-run',
        'mode': 'replay-snapshots',
        'implementation_version': 'b7-impl-v1',
        'dataset': {'dataset_path': 'ds.json', 'dataset_sha256': 'hash-a', 'dataset_id': 'ds', 'total_in_dataset': 2},
        'selected_case_ids': ['C1', 'C2'],
        'top_k': 5,
        'max_groq_requests': 5,
        'session_groq_requests': 2,
        'cumulative_groq_requests': 5,
        'actual_groq_requests': 2,
        'provider_blocked': False,
        'blocker_detail': None,
    }
    results = [
        {
            'case_id': 'C1',
            'run_status': 'COMPLETED',
            'b7_off': {'b8_eligible': True, 'final_answer': 'a', 'verification': {'status': 'disabled'}},
            'b7_on': {'b8_eligible': False, 'withheld': False, 'b7_calls': 1, 'b7_det_ms': 10.0, 'b7_judge_ms': 500.0, 'b7_total_ms': 510.0, 'final_answer': 'clarify', 'verification': {'status': 'warn'}, 'trace': {'action': 'CLARIFY'}},
            'timings': {'b1_b6_ms': None, 'historical_snapshot_b1_b6_ms': 9000.0, 'total_pacing_ms': 0.0},
            'usage_snapshot': {'by_step': {}},
        },
        {
            'case_id': 'C2',
            'run_status': 'COMPLETED',
            'b7_off': {'b8_eligible': True, 'final_answer': 'b', 'verification': {'status': 'disabled'}},
            'b7_on': {'b8_eligible': False, 'withheld': False, 'b7_calls': 1, 'b7_det_ms': 12.0, 'b7_judge_ms': 600.0, 'b7_total_ms': 612.0, 'final_answer': 'useful', 'verification': {'status': 'warn'}, 'trace': {'action': 'DROP_SPAN'}},
            'timings': {'b1_b6_ms': None, 'historical_snapshot_b1_b6_ms': 8000.0, 'total_pacing_ms': 0.0},
            'usage_snapshot': {'by_step': {}},
        },
    ]

    # Without independent assessments: warn_b8_skipped=2, useful_warn_b8_skipped=None, fresh b1_b6 count=0
    mod._write_outputs(out_dir, manifest, results)
    agg_no_ia = json.loads((out_dir / 'aggregate_metrics.json').read_bytes())
    assert agg_no_ia['warn_b8_skipped'] == 2
    assert agg_no_ia['useful_warn_b8_skipped'] is None
    assert agg_no_ia['latency_ms']['b1_b6']['count'] == 0
    assert agg_no_ia['latency_ms']['historical_snapshot_b1_b6']['count'] == 2
    assert agg_no_ia['session_groq_requests'] == 2
    assert agg_no_ia['cumulative_groq_requests'] == 5

    # With independent assessments: only C2 counted in useful_warn_b8_skipped
    mod._write_outputs(out_dir, manifest, results, assessments={'C1': {'useful': False}, 'C2': {'useful': True}})
    agg_ia = json.loads((out_dir / 'aggregate_metrics.json').read_bytes())
    assert agg_ia['warn_b8_skipped'] == 2
    assert agg_ia['useful_warn_b8_skipped'] == 1

    # Resume validation rejects mismatched dataset, mode, or implementation_version
    assert mod._validate_resume_compatibility(out_dir, 'hash-a', 'replay-snapshots', 'b7-impl-v1') == 5
    with pytest.raises(ValueError, match='RESUME_INCOMPATIBLE_DATASET'):
        mod._validate_resume_compatibility(out_dir, 'hash-b', 'replay-snapshots', 'b7-impl-v1')
    with pytest.raises(ValueError, match='RESUME_INCOMPATIBLE_MODE'):
        mod._validate_resume_compatibility(out_dir, 'hash-a', 'paired', 'b7-impl-v1')
    with pytest.raises(ValueError, match='RESUME_INCOMPATIBLE_IMPL'):
        mod._validate_resume_compatibility(out_dir, 'hash-a', 'replay-snapshots', 'b7-impl-v2')

