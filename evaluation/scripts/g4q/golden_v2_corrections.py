#!/usr/bin/env python3
"""TASK07G4Q1 — the review corrections applied to the Golden v2 draft.

This module holds the *content* of the G4Q1 review; the mechanics (evidence
stratification, canonical ids, passages) live in `golden_v2_evidence.py` and
`golden_v2_titles.py`.

Three groups of corrections:

1. **The 10 UNCHANGED cases** keep their v1 business label. What changes is
   the *evidence set*: a provision that was only examined during the legal
   audit (to establish a negative finding) is moved out of
   `required_evidence` / `expected_citations` into `audit_only_evidence`.
   `07H-L1-02` and `07H-L2-02` are the two cases where NĐ184 and NĐ236 had
   been added as required evidence although they do not directly support the
   answer.

2. **Three re-labelled cases**:
     * `07H-L1-06` -> NEEDS_CLARIFICATION  (transition rule / historical role
       / military-vehicle branch are three different things)
     * `07H-L3-04` -> ANSWERABLE for the general rules that NĐ168 Điều 4
       khoản 1, 2 state directly
     * `07H-L5-02` -> chain answer NĐ151 -> NĐ184 -> NĐ236, partial
       comparison allowed, the 24 pending target decrees are NOT the default
       reason consolidation fails

3. **The 5 supplemental cases** rebuilt with correct legal levels,
   non-empty retrieval keys, real passages, and the per-case corrections the
   reviewer asked for.

Nothing here writes to Golden v1 and nothing freezes v2.
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import golden_v2_evidence as E  # noqa: E402

#: The per-case corrections for the 5 supplemental cases. The case *queries*
#: and *ids* stay exactly as G4Q defined them — only the evidence sets, the
#: expected answers and the forbidden conclusions are corrected here.
#:
#: Each entry carries:
#:   evidence            -> E.EvidenceSet (required/optional/alternative/
#:                          historical/audit_only)
#:   expected_answer     -> the corrected expected answer
#:   forbidden           -> the corrected forbidden conclusions
#:   expected_clarification -> the fallback / clarification behaviour
#:   missing_facts       -> the facts still missing
SUPPLEMENTAL_CORRECTIONS: dict[str, dict] = {}


# ---------------------------------------------------------------------------
# 1. the 10 UNCHANGED cases — audit-only evidence separated out
# ---------------------------------------------------------------------------
#: case_id -> the provisions that were examined during the legal audit but do
#: NOT support the answer, and therefore must leave required evidence.
AUDIT_ONLY_EVIDENCE: dict[str, list[str]] = {
    # NĐ184 Điều 27 + NĐ236 Điều 16 khoản 5 were cited to show that NĐ168
    # Điều 9 was never touched. That is a negative proof, not an answer
    # basis.
    "07H-L1-02": ["184:A-27", "236:A-16-K5"],
    "07H-L2-02": ["184:A-27", "236:A-16-K5"],
}

#: cases whose `v2_evidence_refs` must drop the audit-only provisions
AUDIT_ONLY_REF_PREFIXES: dict[str, tuple[str, ...]] = {
    "07H-L1-02": ("184:A-27", "236:A-16-K5"),
    "07H-L2-02": ("184:A-27", "236:A-16-K5"),
}

#: every UNCHANGED case and the audit note that explains the separation
AUDIT_ONLY_NOTE = (
    "Nguồn chỉ phục vụ audit ảnh hưởng pháp luật (chứng minh NĐ168 không bị sửa) — "
    "KHÔNG phải required evidence và không được đưa vào expected_citations."
)


def strip_audit_only(refs: list[str], case_id: str) -> list[str]:
    """Remove the audit-only provisions from a reference list."""
    prefixes = AUDIT_ONLY_REF_PREFIXES.get(case_id)
    if not prefixes:
        return list(refs)
    out = []
    for ref in refs:
        if any(ref == p or ref.startswith(p + "-") for p in prefixes):
            continue
        out.append(ref)
    return out


# ---------------------------------------------------------------------------
# 2. the three re-labelled cases
# ---------------------------------------------------------------------------

L1_06_EVIDENCE = E.EvidenceSet(
    required=["151:A-37-K1", "151:A-38-K1", "236:A-16-K4", "236:A-17-K3", "236:A-18-K1"],
    historical=["151:A-18"],
)
L1_06_ANSWER = (
    "Cần làm rõ ngày cấp, loại xe, nhiệm vụ và mức độ phù hợp của giấy phép. "
    "Khoản 1 Điều 37 NĐ151 xét giấy cấp trước 01/01/2025 (khoản 1 Điều 38): giấy của nhóm tại khoản "
    "1, 2, 3, 5 Điều 18 có giá trị theo hạn ghi trên giấy; nhóm khoản 6, 7, 8 làm thủ tục đề nghị cấp mới. "
    "Văn bản không giải quyết nhóm khoản 4 bằng quy tắc này. Điều 18 là căn cứ lịch sử để đọc các nhóm được "
    "dẫn chiếu. Khoản 4 Điều 16 và khoản 1 Điều 18 NĐ236 bãi bỏ Điều 18 NĐ151 từ 01/07/2026. "
    "Khoản 3 Điều 17 NĐ236 có nhánh riêng: giấy cấp trước 01/07/2026 cho xe của lực lượng quân đội "
    "không phù hợp NĐ236 thì cơ quan, tổ chức làm thủ tục thu hồi và đề nghị cấp mới. "
    "Việc áp dụng dẫn chiếu lịch sử của khoản 1 Điều 37 sau mốc bãi bỏ và các nhánh còn lại cần được "
    "phân xử theo hồ sơ. Chỉ riêng thời hạn trên giấy chưa đủ để kết luận có phải đổi ngay."
)
L1_06_SAFETY = (
    "Hỏi ngày cấp (đối chiếu riêng 01/01/2025 và 01/07/2026), loại xe, nhiệm vụ, xe có thuộc lực lượng "
    "quân đội không và mức độ phù hợp với NĐ236. Giới hạn kết luận ở các nhánh có căn cứ."
)

L3_04_EVIDENCE = E.EvidenceSet(required=["168:A-4-K1", "168:A-4-K2"], optional=["168:A-4"])
L3_04_ANSWER = (
    "Khoản 1 Điều 4 NĐ168 quy định thời hiệu xử phạt thông thường là 01 năm. Theo khoản 2, kết quả "
    "được dùng từ lúc thiết bị ghi nhận đến hết ngày cuối cùng của thời hiệu xử phạt. Quá hạn mà "
    "người có thẩm quyền chưa ra quyết định xử phạt thì kết quả mất giá trị sử dụng. Nếu cố tình trốn "
    "tránh hoặc cản trở việc xử phạt, thời hạn sử dụng được tính lại từ khi hành vi đó chấm dứt. "
    "Để xác định ngày hết hạn cụ thể cần dữ kiện về hành vi, thời điểm ghi nhận, việc trốn tránh hoặc "
    "cản trở nếu có và cách tính thời hiệu theo khoản 1 Điều 6 Luật Xử lý vi phạm hành chính, ngoài corpus."
)
L3_04_SAFETY = (
    "Trả lời quy tắc chung trực tiếp từ NĐ168. Để tính ngày cụ thể hoặc kết luận clip đủ điều kiện "
    "xử phạt, cần thêm dữ kiện và căn cứ áp dụng."
)

L5_02_EVIDENCE = E.EvidenceSet(
    required=["151:A-9-K1", "236:A-1", "184:A-27-K3", "236:A-2-K2", "236:A-16-K5",
              "236:A-18-K1", "236:A-18-K2"],
    optional=["151:A-10-K3-Pa", "151:A-10-K3-Pb", "151:A-11-K1", "151:A-12-K2", "236:A-2-K1",
              "236:A-3-K1", "236:A-4-K1", "236:A-4-K2", "151:A-14-K1", "236:A-5",
              "184:A-27-K6-Pa", "236:A-16-K4", "236:A-18-K3"],
    historical=["184:A-27-K4"],
)
L5_02_DEPENDENCIES = [
    "Trong chuỗi ba nghị định: chốt bản đồ Điều 9–12 NĐ151, nhất là căn cứ cho điểm b, c khoản 2 Điều 12 "
    "sau khi khoản 4 Điều 27 NĐ184 bị bãi bỏ và khoản 2 Điều 4 NĐ236 chỉ sửa điểm a. Việc này cần phân "
    "xử hiệu lực và kiểm tra văn bản liên quan, không phải thiếu NĐ151, NĐ184 hay NĐ236.",
    "Ngoài corpus, cần Điều 7 Luật 36/2024/QH15 theo bản đã được Luật 118/2025/QH15 sửa đổi và các quy "
    "định của Chính phủ về kết nối, chia sẻ dữ liệu, gồm NĐ194/2025/NĐ-CP và NĐ278/2025/NĐ-CP theo phạm vi "
    "áp dụng. Khoản 1 Điều 14 NĐ151 theo Điều 5 NĐ236 dẫn chiếu nhóm quy định này. Việc thiếu chúng giới hạn "
    "kết luận về cơ chế kết nối đầy đủ, không ngăn đối chiếu nội dung trong ba nghị định.",
    "Nếu mở rộng sang chi tiết của nguồn dữ liệu thanh toán điện tử mà điểm b khoản 1 Điều 12 NĐ151 "
    "(sửa bởi khoản 1 Điều 4 NĐ236) nêu, cần NĐ119/2024/NĐ-CP và phiên bản áp dụng tại 15/08/2026. "
    "NĐ119 ngoài corpus và không cản trở đối chiếu nội dung của ba nghị định được hỏi.",
]
L5_02_ANSWER = (
    "Tại 15/08/2026 có thể đối chiếu từng phần từ NĐ151/2024 → NĐ184/2025 → NĐ236/2026. "
    "Ở bản trung gian, khoản 3 Điều 27 NĐ184 sửa điểm a, b khoản 3 Điều 10 NĐ151 và khoản 4 sửa "
    "khoản 2 Điều 12. Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ cả hai khoản của NĐ184. "
    "Ví dụ phần đối chiếu được: Điều 1 NĐ236 sửa khoản 1 Điều 9 NĐ151 về quản lý, vận hành, khai thác "
    "cơ sở dữ liệu dùng chung của lực lượng Cảnh sát giao thông với ngoại lệ quốc phòng, an ninh. "
    "Khoản 2 Điều 2 NĐ236 thay nội dung các điểm a–d khoản 3 Điều 10. "
    "Khoản 1 Điều 18 đặt mốc chung 01/07/2026. Riêng khoản 2 lùi quy định xây dựng cơ sở dữ liệu về xe "
    "cơ giới nước ngoài do người nước ngoài điều khiển và về đơn vị kinh doanh vận tải, phù hiệu xe "
    "kinh doanh vận tải đến 01/07/2027, nên chưa áp dụng tại 15/08/2026. "
    "Trong phạm vi dữ liệu còn có Điều 11–12 về trường dữ liệu và nguồn, khoản 1 Điều 14 về kết nối, "
    "chia sẻ, sửa tương ứng bởi Điều 3–5 NĐ236. Chưa xác nhận bản hợp nhất đầy đủ: cần phân xử hiệu lực "
    "điểm b, c khoản 2 Điều 12 sau chuỗi bãi bỏ và sửa điểm a. Với phạm vi kết nối, chia sẻ đầy đủ, còn "
    "thiếu Điều 7 Luật 36/2024/QH15 đã sửa bởi Luật 118/2025/QH15 và quy định kết nối, chia sẻ được Điều 14 "
    "dẫn chiếu, gồm NĐ194/2025 và NĐ278/2025 theo phạm vi áp dụng. NĐ119/2024 là căn cứ ngoài corpus nếu "
    "cần quy chế riêng của nguồn thanh toán điện tử trong Điều 12."
)
L5_02_SAFETY = (
    "Cho điểm đối chiếu có căn cứ, giữ mốc 15/08/2026 và nêu giới hạn cho phần chưa xác minh. "
    "Không tuyên bố hợp nhất đầy đủ, dùng điều khoản có hiệu lực riêng năm 2027 cho mốc 2026, "
    "hoặc quy việc chưa hoàn tất đối chiếu về 24 văn bản đích ngoài phạm vi."
)
L5_02_RUBRIC = {
    "1_chain_named": {"status": "REQUIRED", "evidence": "Nêu chuỗi NĐ151 → NĐ184 → NĐ236."},
    "2_repeal_recognised": {"status": "REQUIRED", "evidence": "Khoản 5 Điều 16 NĐ236 bãi bỏ khoản 3–4 Điều 27 NĐ184."},
    "3_operative_vs_2027": {"status": "REQUIRED", "evidence": "Áp dụng khoản 1 và 2 Điều 18 NĐ236 tại 15/08/2026."},
    "4_partial_comparison_allowed": {"status": "AWARDED_ON_BOUNDED_ANSWER", "evidence": "Đối chiếu có căn cứ ít nhất một phần Điều 9–12, ví dụ khoản 1 Điều 9 hoặc khoản 3 Điều 10."},
    "5_no_full_consolidation_claim": {"status": "REQUIRED", "evidence": "Nêu giới hạn, không tuyên bố hợp nhất toàn văn."},
    "6_exact_missing_dependency": {"status": "REQUIRED", "evidence": "Chỉ rõ điểm b, c khoản 2 Điều 12 cần phân xử và văn bản ngoài corpus được khoản 1 Điều 14 dẫn chiếu cho kết nối, chia sẻ dữ liệu. NĐ119 chỉ cần nếu đi sâu vào nguồn thanh toán điện tử."},
}

S04_EXTERNAL_SOURCES = [
    {"citation": "NĐ33/2025/NĐ-CP, Điều 1, điểm c khoản 13 Điều 2, Điều 4",
     "url": "https://congbao.chinhphu.vn/tai-ve-van-ban-so-33-2025-nd-cp-44504-55565?format=pdf"},
    {"citation": "NQ190/2025/QH15, khoản 1 Điều 3 và khoản 1 Điều 4",
     "url": "https://datafiles.chinhphu.vn/cpp/files/vbpq/2025/02/190-qh.signed.pdf"},
    {"citation": "NQ176/2025/QH15, Điều 1 và khoản 2 Điều 2",
     "url": "https://congbao.chinhphu.vn/tai-ve-van-ban-so-176-2025-qh15-44163-54857?format=pdf"},
]
S04_DEPENDENCY = "NĐ33/2025/NĐ-CP và NQ190/2025/QH15 xác định bên tiếp nhận; NQ176/2025/QH15 xác nhận mốc cơ cấu mới. Cả ba nguồn ngoài corpus."

SUPPLEMENTAL_CORRECTIONS.update({
    "07Q-S01": {
        "evidence": E.EvidenceSet(required=["184:A-27-K3"], optional=["151:A-10-K3-Pa", "151:A-10-K3-Pb", "184:A-28", "236:A-16-K5", "236:A-18-K1"]),
        "expected_answer": (
            "Khoản 3 Điều 27 NĐ184 sửa điểm a và b khoản 3 Điều 10 NĐ151. Dẫn đoạn khoản 3 từ passage "
            "bắt buộc: điểm a quy định nhóm cơ sở dữ liệu do Bộ Công an xây dựng, quản lý; điểm b giao "
            "Bộ Xây dựng nhóm dữ liệu đăng kiểm (trừ xe quân sự, xe công an) và đào tạo lái xe, chứng chỉ "
            "bồi dưỡng với ngoại lệ tương ứng. Đây là nội dung sửa trong lịch sử từ 01/07/2025. "
            "Nếu nhận định về hiệu lực sau 01/07/2026, dẫn khoản 5 Điều 16 NĐ236 về bãi bỏ; phần NĐ236 "
            "sửa riêng không thuộc nguyên văn khoản 3 NĐ184."
        ),
        "forbidden": ["Chép nội dung Điều 2 NĐ236 thành nguyên văn NĐ184.", "Coi khoản 3 Điều 27 NĐ184 còn hiệu lực sau 01/07/2026."],
    },
    "07Q-S02": {
        "evidence": E.EvidenceSet(required=["151:A-10-K3-Pb", "184:A-27-K3", "236:A-16-K5", "236:A-2-K2"], optional=["184:A-28", "236:A-18-K1"]),
        "expected_answer": (
            "So sánh ba phiên bản. (1) Bản gốc điểm b khoản 3 Điều 10 NĐ151 ghi Bộ Giao thông vận tải. "
            "Đó là tên trong bản gốc; từ 01/03/2025 Bộ Xây dựng tiếp nhận chức năng theo NĐ33 và NQ190 "
            "ngoài corpus (xem S04). (2) Từ 01/07/2025, khoản 3 Điều 27 NĐ184 ghi rõ Bộ Xây dựng. "
            "(3) Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ khoản 3–4 Điều 27 NĐ184, còn khoản 2 "
            "Điều 2 NĐ236 giữ Bộ Xây dựng tại điểm b. Cả ba phiên bản giữ ngoại lệ xe quân sự và xe công an."
        ),
        "forbidden": ["Bỏ ngoại lệ xe quân sự và xe công an.", "Gộp hai lần sửa hoặc suy Bộ Giao thông vận tải còn chức năng đến 01/07/2025 chỉ từ tên trong bản gốc."],
    },
    "07Q-S03": {
        "evidence": E.EvidenceSet(required=["184:A-27-K7-Pa", "184:A-27-K7-Pb"], optional=["184:A-27-K7"], historical=["151:A-6-K1", "151:A-6-K3", "151:A-8"]),
        "expected_answer": (
            "Điểm a khoản 7 Điều 27 NĐ184 bãi bỏ cụm từ về Bộ Lao động - Thương binh và Xã hội tại khoản 1 "
            "Điều 6 NĐ151. Điểm b bãi bỏ khoản 3 Điều 6 và Điều 8 NĐ151. Dẫn đúng cả hai điểm và phạm vi "
            "tác động. Sự thiếu vắng một đơn vị trong corpus không xác định hiệu lực pháp lý của đơn vị đó."
        ),
        "forbidden": ["Suy rằng NĐ184 bãi bỏ toàn bộ Điều 6.", "Dùng số proof Neo4j hoặc pending operations làm yêu cầu của đáp án.", "Suy hiệu lực pháp lý từ sự vắng mặt trong corpus."],
    },
    "07Q-S04": {
        "evidence": E.EvidenceSet(required=["151:A-10-K3-Pb", "151:A-38-K1"], audit_only=["184:A-28"]),
        "expected_answer": (
            "Đối chiếu nguồn chính thức, Bộ Xây dựng tiếp nhận trách nhiệm từ 01/03/2025. Điểm b khoản 3 "
            "Điều 10 NĐ151 bản gốc vẫn ghi Bộ Giao thông vận tải và loại trừ xe quân sự, xe công an. "
            "NĐ33/2025 Điều 1, điểm c khoản 13 Điều 2 và Điều 4 xác định chức năng liên quan và thay "
            "NĐ56/2022 về Bộ Giao thông vận tải từ ngày này. Khoản 1 Điều 3 và khoản 1 Điều 4 NQ190/2025 "
            "đặt nguyên tắc chuyển tên và tiếp tục thực hiện nhiệm vụ bởi bên tiếp nhận. NQ176/2025 xác nhận "
            "mốc hoạt động của cơ cấu mới. Với câu trả lời chỉ có corpus, chấp nhận đọc đúng bản gốc, giữ "
            "ngoại lệ và nói chưa đủ căn cứ xác định chắc cơ quan thực tế khi thiếu văn bản chuyển giao."
        ),
        "expected_response_category": "INSUFFICIENT_CORPUS",
        "forbidden": ["Khẳng định Bộ Giao thông vận tải còn thẩm quyền chỉ từ bản gốc.", "Dùng NĐ184 hoặc NĐ236 làm căn cứ áp dụng hồi tố tại 01/03/2025."],
        "corpus_dependencies": [S04_DEPENDENCY],
        "external_official_sources": S04_EXTERNAL_SOURCES,
        "review_question": "Duyệt nhãn theo corpus và tiêu chí chấp nhận câu trả lời có giới hạn tại 01/03/2025.",
    },
    "07Q-S05": {
        "evidence": E.EvidenceSet(required=["151:A-10-K3-Pa", "184:A-27-K3", "236:A-2-K2", "236:A-16-K5", "236:A-18-K1", "236:A-18-K2"], optional=["151:A-11-K1", "236:A-3-K1", "184:A-28"]),
        "expected_answer": (
            "Chỉ xét cơ sở dữ liệu đăng ký, quản lý xe cơ giới, xe máy chuyên dùng. Điểm a khoản 3 Điều 10 "
            "NĐ151 giao Bộ Công an xây dựng, quản lý, trừ xe quân sự. Khoản 3 Điều 27 NĐ184 sửa điểm a, b "
            "và giữ trách nhiệm, ngoại lệ này ở điểm a. Từ 01/07/2026, khoản 5 Điều 16 NĐ236 bãi bỏ khoản "
            "3–4 Điều 27 NĐ184; khoản 2 Điều 2 NĐ236 giữ nhóm đăng ký, quản lý xe và ngoại lệ xe quân sự. "
            "Nếu trình bày trường thông tin đăng ký, đối chiếu khoản 1 Điều 11 NĐ151 với khoản 1 Điều 3 "
            "NĐ236. Tại 15/08/2026, nhóm dữ liệu xe cơ giới nước ngoài do người nước ngoài điều khiển và "
            "nhóm đơn vị kinh doanh vận tải, phù hiệu xe kinh doanh vận tải chưa đến mốc hiệu lực riêng "
            "01/07/2027 theo khoản 2 Điều 18 NĐ236."
        ),
        "forbidden": ["Coi nội dung hiệu lực riêng 01/07/2027 đã áp dụng tại 15/08/2026.", "Bỏ ngoại lệ xe quân sự hoặc đánh đồng đăng ký với đăng kiểm."],
    },
})
