"""Offline E2E check cho chuỗi B2 -> B7 -> B8 + Memory (không cần Groq).

Dùng FakeLLM để mô phỏng:
  - B2: query cleaner trả JSON
  - B6: answer có citation [Điều 6] + nội dung bám context
  - B7: LLM judge xác nhận grounded
  - B8: follow-up generator trả JSON

Chạy: python e2e_offline_check.py
"""
from __future__ import annotations

import json
import sys
from types import SimpleNamespace

sys.path.insert(0, ".")

from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.verification import step_verify_answer
from app.rag.steps.followup_generator import step_generate_followups
from app.core.models import VerificationStatus
from app.rag.schemas.legal_context import EvidenceItem, LegalContext, RequestInfo


class FakeLLM:
    """LLM giả — trả nội dung theo thứ tự prompt đã nhận."""

    def __init__(self, responses: list[str]):
        self.responses = list(responses)
        self.calls: list[str] = []
        self.idx = 0

    def invoke(self, messages):
        prompt = ""
        for m in messages:
            if isinstance(m, dict):
                prompt += str(m.get("content", "")) + "\n"
            else:
                prompt += str(getattr(m, "content", "")) + "\n"
        self.calls.append(prompt)
        if self.idx < len(self.responses):
            out = self.responses[self.idx]
        else:
            out = self.responses[-1]
        self.idx += 1
        return SimpleNamespace(content=out)


BLOCK = {
    "citation": "Nghị định 168/2024/NĐ-CP, Điều 6",
    "context_block": (
        "Nghị định 168/2024/NĐ-CP\n"
        "Điều 6. Xử phạt người điều khiển phương tiện giao thông đường bộ\n"
        "1. Điều khiển phương tiện giao thông đường bộ mà không chấp hành hiệu lệnh "
        "của đèn tín hiệu giao thông, tín hiệu báo giao thông màu đỏ thì bị phạt tiền "
        "từ 18 triệu đồng đến 20 triệu đồng."
    ),
    "article_number": "6",
    "article_title": "Xử phạt người điều khiển phương tiện giao thông đường bộ",
    "law_title": "Nghị định 168/2024/NĐ-CP",
    "law_document_type": "Nghị định",
    "law_document_number": "168/2024/NĐ-CP",
}


def main() -> None:
    ok = True

    # ---------------------------------------------------------------
    # 1) B2 — follow-up resolution với history
    # ---------------------------------------------------------------
    cleaner_llm = FakeLLM([
        # _resolve_followup
        json.dumps({
            "resolved_query": "Mức phạt vượt đèn đỏ xe máy là bao nhiêu?",
            "history_dependent": True,
            "context_summary": "User hỏi về phạt xe máy.",
        }, ensure_ascii=False),
        # SYSTEM_QUERY_CLEANER
        json.dumps({
            "cleaned_query": "Mức phạt vượt đèn đỏ xe máy",
            "legal_domain": "giao thông đường bộ",
            "key_legal_terms": ["vượt đèn đỏ", "xe máy", "mức phạt"],
            "intent": "penalty_lookup",
            "expansion_hint": "default",
            "missing_facts": [],
        }, ensure_ascii=False),
    ])

    cleaned = step_clean_query(
        cleaner_llm,
        "Còn ô tô thì sao?",
        history=[
            {"role": "user", "content": "Mức phạt vượt đèn đỏ xe máy?"},
            {"role": "assistant", "content": "Phạt 18-20 triệu đồng theo Điều 6."},
        ],
    )
    resolved = cleaned["resolved_query"]
    hist_dep = cleaned["history_dependent"]
    print(f"[B2] resolved_query={resolved!r} history_dependent={hist_dep}")
    if (not hist_dep or "ô tô" not in resolved.lower() or "vượt đèn đỏ" not in resolved.lower()
            or "xe máy" in resolved.lower()):
        ok = False
        print("  ✗ FAIL: follow-up chưa được resolve")
    else:
        print("  ✓ follow-up resolve dùng history")

    # ---------------------------------------------------------------
    # 2) B7 — verification với answer grounded
    # ---------------------------------------------------------------
    answer = (
        "Theo Nghị định 168/2024/NĐ-CP, Điều 6, người điều khiển phương tiện "
        "giao thông đường bộ không chấp hành hiệu lệnh của đèn tín hiệu giao thông, "
        "tín hiệu báo giao thông màu đỏ thì bị phạt tiền từ 18 triệu đồng đến "
        "20 triệu đồng."
    )
    judge_llm = FakeLLM([
        json.dumps({
            "is_grounded": True,
            "has_citation": True,
            "citation_correct": True,
            "addresses_question": True,
            "confidence": 0.9,
            "issues": [],
            "reason": "Answer trích dẫn đúng Điều 6 và nội dung khớp context.",
        }, ensure_ascii=False),
    ])

    ver = step_verify_answer(
        judge_llm,
        "Mức phạt vượt đèn đỏ xe máy?",
        answer,
        context_blocks=[BLOCK],
        use_llm_judge=True,
    )
    print(
        f"[B7] status={ver.status.value} confidence={ver.confidence} "
        f"grounded={ver.context_grounded} basis={ver.grounding_basis} "
        f"reasons={ver.grounded_reasons}"
    )
    if ver.status != VerificationStatus.PASS:
        ok = False
        print("  ✗ FAIL: verification không PASS")
    else:
        print("  ✓ verification PASS")

    # ---------------------------------------------------------------
    # 3) B8 — follow-up sinh ra khi verification PASS
    # ---------------------------------------------------------------
    fu_llm = FakeLLM([
        json.dumps([
            {
                "question": "Mức phạt vượt đèn đỏ với ô tô là bao nhiêu?",
                "rationale": "So sánh mức phạt giữa xe máy và ô tô.",
                "related_article": "Điều 6",
            },
            {
                "question": "Tôi có thể khiếu nại quyết định phạt tiền ở đâu?",
                "rationale": "Tra cứu thủ tục khiếu nại.",
                "related_article": "",
            },
        ], ensure_ascii=False),
    ])

    fu = step_generate_followups(
        llm=fu_llm,
        question="Mức phạt vượt đèn đỏ xe máy?",
        answer=answer,
        legal_context=LegalContext(
            request=RequestInfo(original_query="Mức phạt vượt đèn đỏ xe máy?",
                                normalized_query="Mức phạt vượt đèn đỏ xe máy?",
                                retrieval_query="vượt đèn đỏ"),
            evidence=[EvidenceItem(evidence_id="EV-001", context_block=BLOCK["context_block"],
                                   hierarchy_path=["Điều 6"])],
        ),
        verification=ver,
        num=3,
    )
    print(f"[B8] followups={len(fu)}")
    for f in fu:
        print(f"    - {f['question']}")
    if not fu:
        ok = False
        print("  ✗ FAIL: không sinh được follow-up")
    else:
        print("  ✓ follow-up được sinh khi B7 PASS")

    print()
    print("KẾT QUẢ:", "PASS ✅" if ok else "FAIL ❌")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
