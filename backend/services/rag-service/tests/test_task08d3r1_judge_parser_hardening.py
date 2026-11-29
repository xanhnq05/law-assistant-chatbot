"""TASK08D3R1 — Judge Response Parser Hardening & Strict Contract Safety Tests.

Covers all 17 mandatory regression scenarios:
1. Plain valid JSON
2. Valid JSON wrapped in ```json markdown fence (including uppercase ```JSON)
3. Valid JSON wrapped in untagged ``` fence
4. Leading/trailing whitespace and CRLF line endings
5. Reason length 355 chars (matching SUP02 live case)
6. Reason length at boundary 800 chars
7. Reason length > 800 chars (801 chars -> rejected)
8. Malformed JSON inside fence
9. Missing closing fence
10. Extra prose outside fence (leading or trailing)
11. Multiple JSON objects or multiple fenced blocks
12. Duplicate JSON keys inside fence (top-level and nested)
13. Duplicate / unknown / missing claim IDs
14. Invalid evidence references or fabricated quotations
15. Oversized raw response (> MAX_RESPONSE_CHARS even if trimmed <= limit)
16. Hard deterministic contradiction NEVER overridden even with SUPPORTED Judge response
17. Provider failures (429, timeout, runtime error) remain fail-closed
"""

import json

import pytest

from app.rag.claim_verification import verify_claims
from app.rag.verification_inputs import Evidence, Passage, VerificationInput
from app.rag.verification_judge import MAX_RESPONSE_CHARS, normalize_judge_response


def _sample_request():
    ev = Evidence(
        index=1,
        evidence_id='E168-6-5',
        document_id='doc:168/2024/nđ-cp',
        document_number='168/2024/nđ-cp',
        passages=(
            Passage(
                node_id='D168-2024-ND-CP-A-6-K5',
                text='Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:',
                article='6',
                clause='5',
                point=None,
            ),
            Passage(
                node_id='D168-2024-ND-CP-A-6-K5-Pđ',
                text='Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h.',
                article='6',
                clause='5',
                point='đ',
            ),
        ),
        applicability={'conclusion_allowed': True},
    )
    return VerificationInput(
        question='Mức phạt ô tô chạy quá tốc độ 15 km/h là bao nhiêu?',
        answer='Người lái ô tô vượt tốc độ 15 km/h bị phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng [1].',
        evidence=(ev,),
        resolved_query='Mức phạt ô tô chạy quá tốc độ 15 km/h là bao nhiêu?',
    )


def _two_claim_request():
    ev1 = Evidence(
        index=1,
        evidence_id='E168-4-1',
        document_id='doc:168/2024/nđ-cp',
        document_number='168/2024/nđ-cp',
        passages=(
            Passage(
                node_id='D168-2024-ND-CP-A-4-K1',
                text='Thời hiệu xử phạt vi phạm hành chính về trật tự, an toàn giao thông trong lĩnh vực giao thông đường bộ là 01 năm.',
                article='4',
                clause='1',
                point=None,
            ),
        ),
        applicability={'conclusion_allowed': True},
    )
    ev2 = Evidence(
        index=2,
        evidence_id='E168-4-2',
        document_id='doc:168/2024/nđ-cp',
        document_number='168/2024/nđ-cp',
        passages=(
            Passage(
                node_id='D168-2024-ND-CP-A-4-K2',
                text='Thời hạn sử dụng kết quả thu thập được bằng phương tiện, thiết bị kỹ thuật nghiệp vụ được tính từ thời điểm ghi nhận kết quả cho đến hết ngày cuối cùng của thời hiệu xử phạt vi phạm hành chính đối với hành vi vi phạm quy định tại khoản 1 Điều này.',
                article='4',
                clause='2',
                point=None,
            ),
        ),
        applicability={'conclusion_allowed': True},
    )
    return VerificationInput(
        question='Thời hạn sử dụng kết quả video ghi nhận vi phạm giao thông là bao lâu?',
        answer=(
            'Thời hiệu xử phạt hành chính là 01 năm [1].\n\n'
            'Kết quả ghi nhận bằng thiết bị kỹ thuật được dùng đến hết ngày cuối thời hiệu xử phạt [2].'
        ),
        evidence=(ev1, ev2),
    )


def _supported_json(claim_id: str, reason: str = 'Matches passage.'):
    return json.dumps(
        {
            'claims': [
                {
                    'claim_id': claim_id,
                    'status': 'SUPPORTED',
                    'references': [
                        {
                            'evidence_id': 'E168-6-5',
                            'passage_id': 'D168-2024-ND-CP-A-6-K5',
                            'quotation': 'Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:',
                        },
                        {
                            'evidence_id': 'E168-6-5',
                            'passage_id': 'D168-2024-ND-CP-A-6-K5-Pđ',
                            'quotation': 'Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h.',
                        },
                    ],
                    'reason': reason,
                    'missing_conditions': [],
                    'missing_evidence': [],
                }
            ]
        },
        ensure_ascii=False,
    )


class _StaticClient:
    def __init__(self, builder):
        self.builder = builder
        self.calls = 0

    def invoke(self, messages):
        self.calls += 1
        payload = json.loads(messages[1]['content'])
        claim_ids = payload['expected_claim_ids']
        return {'content': self.builder(claim_ids)}


# Scenarios 1, 2, 3, 4: plain JSON, ```json fence, untagged ``` fence, whitespace & CRLF
@pytest.mark.parametrize(
    'wrapper,expected_norm',
    [
        (lambda body: body, 'RAW_JSON'),
        (lambda body: f'```json\n{body}\n```', 'FENCED_JSON'),
        (lambda body: f'```JSON\n{body}\n```', 'FENCED_JSON'),
        (lambda body: f'```\n{body}\n```', 'FENCED_UNTAGGED'),
        (lambda body: f'  \r\n  {body}  \r\n  ', 'RAW_JSON'),
        (lambda body: f'\r\n  ```json  \r\n{body}\r\n  ```  \r\n', 'FENCED_JSON'),
        (lambda body: f'\r\n```\r\n\r\n{body}\r\n\r\n```\r\n', 'FENCED_UNTAGGED'),
    ],
)
def test_valid_json_and_single_outer_fence_accepted(wrapper, expected_norm):
    req = _sample_request()

    def build(cids):
        raw = wrapper(_supported_json(cids[0]))
        _, norm = normalize_judge_response(raw)
        assert norm == expected_norm
        return raw

    decision = verify_claims(req, _StaticClient(build))
    assert decision.trace['judge_status'] == 'COMPLETED'
    assert decision.trace['judge_contract_category'] == 'COMPLETED'
    assert decision.verification.status.value == 'pass'
    assert not decision.withheld


def test_inner_backticks_in_json_string_preserved_inside_fence():
    req = _sample_request()
    reason = 'Explanation mentioning literal ``` code marker inside string.'
    decision = verify_claims(req, _StaticClient(lambda cids: f'```json\n{_supported_json(cids[0], reason=reason)}\n```'))
    assert decision.trace['judge_status'] == 'COMPLETED'
    assert decision.verification.status.value == 'pass'


# Scenarios 5, 6, 7: reason lengths 355, 800 (boundary), and 801 (> 800 rejected)
@pytest.mark.parametrize(
    'reason_len,expect_status',
    [
        (355, 'COMPLETED'),
        (800, 'COMPLETED'),
        (801, 'MALFORMED_RESPONSE'),
    ],
)
def test_reason_length_boundaries(reason_len, expect_status):
    req = _sample_request()
    reason = 'a' * reason_len
    decision = verify_claims(req, _StaticClient(lambda cids: _supported_json(cids[0], reason=reason)))
    assert decision.trace['judge_status'] == expect_status
    if expect_status == 'COMPLETED':
        assert decision.verification.status.value == 'pass'
        assert not decision.withheld
    else:
        assert decision.trace['judge_contract_category'] == 'INVALID_RESPONSE'
        assert decision.withheld


# Scenarios 8, 9, 10, 11, 12: malformed JSON inside fence, missing closing fence,
# extra prose outside fence, multiple JSON objects / multiple fenced blocks, duplicate keys inside fence,
# invalid fence tag, non-object JSON
@pytest.mark.parametrize(
    'case_name,raw_builder',
    [
        ('malformed_json_inside_fence', lambda cids: '```json\n{"claims": [}\n```'),
        ('missing_closing_fence', lambda cids: f'```json\n{_supported_json(cids[0])}'),
        ('leading_prose_outside_fence', lambda cids: f'Here is the verification:\n```json\n{_supported_json(cids[0])}\n```'),
        ('trailing_prose_outside_fence', lambda cids: f'```json\n{_supported_json(cids[0])}\n```\nDone.'),
        ('trailing_prose_after_raw_json', lambda cids: f'{_supported_json(cids[0])}\nExtra note.'),
        ('wrong_language_tag', lambda cids: f'```python\n{_supported_json(cids[0])}\n```'),
        ('multiple_raw_json_objects', lambda cids: f'{_supported_json(cids[0])}\n{_supported_json(cids[0])}'),
        (
            'multiple_fenced_blocks',
            lambda cids: f'```json\n{_supported_json(cids[0])}\n```\n```json\n{_supported_json(cids[0])}\n```',
        ),
        (
            'duplicate_top_level_key_inside_fence',
            lambda cids: f'```json\n{{"claims": [], "claims": [{json.loads(_supported_json(cids[0]))["claims"][0]!r}]}}\n```'.replace("'", '"'),
        ),
        (
            'duplicate_nested_key_inside_fence',
            lambda cids: (
                '```json\n{"claims":[{"claim_id":"' + cids[0] + '","status":"UNSUPPORTED","status":"SUPPORTED",'
                '"references":[],"reason":"dup","missing_conditions":[],"missing_evidence":[]}]}\n```'
            ),
        ),
        ('json_array_not_object', lambda cids: '```json\n[]\n```'),
        ('empty_fenced_payload', lambda cids: '```json\n   \n```'),
    ],
)
def test_invalid_or_adversarial_payloads_fail_closed(case_name, raw_builder):
    req = _sample_request()
    decision = verify_claims(req, _StaticClient(raw_builder))
    assert decision.trace['judge_status'] == 'MALFORMED_RESPONSE', case_name
    assert decision.trace['judge_contract_category'] == 'INVALID_RESPONSE', case_name
    assert decision.withheld, case_name
    assert decision.verification.status.value == 'fail', case_name


# Scenario 13: duplicate, unknown, and missing claim IDs
def test_duplicate_unknown_and_missing_claim_ids():
    req = _two_claim_request()

    # Duplicate claim ID
    def dup_ids(cids):
        item = {
            'claim_id': cids[0],
            'status': 'UNSUPPORTED',
            'references': [],
            'reason': 'dup',
            'missing_conditions': [],
            'missing_evidence': [],
        }
        return f'```json\n{json.dumps({"claims": [item, item]})}\n```'

    d_dup = verify_claims(req, _StaticClient(dup_ids))
    assert d_dup.trace['judge_status'] == 'INVALID_CLAIM_IDS'
    assert d_dup.trace['judge_contract_category'] == 'INVALID_RESPONSE'
    assert d_dup.withheld

    # Unknown claim ID
    def unknown_id(cids):
        return f'```json\n{json.dumps({"claims": [{"claim_id": "C_UNKNOWN_999", "status": "UNSUPPORTED", "references": [], "reason": "x", "missing_conditions": [], "missing_evidence": []}]})}\n```'

    d_unk = verify_claims(req, _StaticClient(unknown_id))
    assert d_unk.trace['judge_status'] == 'INVALID_CLAIM_IDS'
    assert d_unk.withheld

    # Missing second claim ID -> PARTIAL with missing_claim_ids populated
    def missing_one(cids):
        return f'```json\n{json.dumps({"claims": [{"claim_id": cids[0], "status": "UNSUPPORTED", "references": [], "reason": "only first", "missing_conditions": [], "missing_evidence": []}]})}\n```'

    d_part = verify_claims(req, _StaticClient(missing_one))
    assert d_part.trace['judge_status'] == 'PARTIAL'
    assert d_part.trace['judge_contract_category'] == 'PARTIAL'
    assert len(d_part.trace['judge_missing_ids']) == 1
    assert d_part.trace['retained_claim_count'] == 0
    assert d_part.verification.status.value != 'pass'
    assert d_part.trace['action'] in ('WITHHOLD', 'SOURCE_ONLY')


# Scenario 14: invalid evidence references or fabricated quotations inside fenced JSON
@pytest.mark.parametrize(
    'bad_ref',
    [
        {'evidence_id': 'E_FAKE', 'passage_id': 'D168-2024-ND-CP-A-6-K5', 'quotation': 'Phạt tiền từ 4.000.000 đồng'},
        {'evidence_id': 'E168-6-5', 'passage_id': 'D168-2024-ND-CP-A-6-K5', 'quotation': 'Đoạn trích bịa đặt không tồn tại trong văn bản.'},
        {'evidence_id': 'E168-6-5', 'passage_id': 'D168-2024-ND-CP-A-6-K5', 'quotation': 'Phạt tiền... 6.000.000 đồng'},
    ],
)
def test_invalid_references_and_quotations_rejected_inside_fence(bad_ref):
    req = _sample_request()

    def build(cids):
        body = json.dumps(
            {
                'claims': [
                    {
                        'claim_id': cids[0],
                        'status': 'SUPPORTED',
                        'references': [bad_ref],
                        'reason': 'invalid ref',
                        'missing_conditions': [],
                        'missing_evidence': [],
                    }
                ]
            },
            ensure_ascii=False,
        )
        return f'```json\n{body}\n```'

    decision = verify_claims(req, _StaticClient(build))
    assert decision.trace['judge_status'] == 'INVALID_REFERENCES'
    assert decision.trace['judge_contract_category'] == 'INVALID_RESPONSE'
    assert decision.withheld


# Scenario 15: oversized raw response (> MAX_RESPONSE_CHARS even if whitespace-padded)
def test_oversized_raw_response_rejected_before_normalization():
    req = _sample_request()

    def build(cids):
        body = _supported_json(cids[0])
        pad = ' ' * (MAX_RESPONSE_CHARS - len(body) + 5)
        raw = pad + body
        assert len(raw) > MAX_RESPONSE_CHARS
        assert len(raw.strip()) < MAX_RESPONSE_CHARS
        return raw

    decision = verify_claims(req, _StaticClient(build))
    assert decision.trace['judge_status'] == 'MALFORMED_RESPONSE'
    assert decision.trace['judge_contract_category'] == 'INVALID_RESPONSE'
    assert decision.withheld


# Scenario 16: hard deterministic contradiction NEVER overridden by Judge
def test_hard_deterministic_contradiction_never_sent_or_overridden():
    ev = Evidence(
        index=1,
        evidence_id='E236-16-5',
        document_id='doc:236/2026/nđ-cp',
        document_number='236/2026/nđ-cp',
        passages=(
            Passage(
                node_id='D236-2026-ND-CP-A-16-K5',
                text='Bãi bỏ khoản 3, khoản 4 Điều 27 Nghị định số 184/2025/NĐ-CP ngày 01 tháng 7 năm 2025 của Chính phủ.',
                article='16',
                clause='5',
                point=None,
            ),
        ),
        applicability={'conclusion_allowed': True},
    )
    req = VerificationInput(
        question='Nghị định 236/2026/NĐ-CP có bãi bỏ toàn bộ Nghị định 184/2025/NĐ-CP không?',
        answer='Nghị định 184/2025/NĐ-CP đã bị bãi bỏ toàn bộ theo Nghị định 236/2026/NĐ-CP [1].',
        evidence=(ev,),
    )
    client = _StaticClient(lambda cids: f'```json\n{_supported_json(cids[0])}\n```')
    decision = verify_claims(req, client)
    assert client.calls == 0
    assert decision.trace['judge_status'] == 'NOT_NEEDED'
    assert decision.trace['verdict_counts'].get('CONTRADICTED') == 1
    assert decision.trace['retained_claim_count'] == 0
    assert decision.withheld
    assert decision.verification.status.value == 'fail'


# Scenario 17: provider failures (429, timeout, generic error) remain fail-closed
@pytest.mark.parametrize(
    'exc,expected_status',
    [
        (type('RateLimitErr', (Exception,), {'status_code': 429})('429 TPM'), 'RATE_LIMITED'),
        (TimeoutError('timed out'), 'TIMEOUT'),
        (RuntimeError('provider boom'), 'PROVIDER_ERROR'),
    ],
)
def test_provider_failures_remain_fail_closed(exc, expected_status):
    req = _sample_request()

    class _FailClient:
        def invoke(self, messages):
            raise exc

    decision = verify_claims(req, _FailClient())
    assert decision.trace['judge_status'] == expected_status
    assert decision.trace['judge_contract_category'] == expected_status
    assert decision.withheld
    assert decision.verification.status.value == 'fail'
