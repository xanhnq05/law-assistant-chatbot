"""
B2 - Query Cleaner (v2 — history-aware + retrieval policy decision).

Input:  raw question từ user (có thể có lỗi chính tả, filler,..)
        + optional conversation history (cho follow-up resolution).
Output: dict với:
  - cleaned_query, legal_domain, key_legal_terms, intent (cũ, back-compat)
  - resolved_query, history_dependent (MỚI)
  - expansion_hint, missing_facts (MỚI)
  - retrieval_policy (MỚI - contract chính thức xuống B4)

Chiến lược:
  - Dùng LLM (Groq) để tái cấu trúc + trích structured info.
  - Nếu LLM fail → fallback rule-based (đơn giản nhưng đầy đủ field).
  - Với follow-up (câu có tham chiếu + có history) → gọi LLM resolve trước,
    sau đó mới chạy SYSTEM_QUERY_CLEANER trên câu đã resolved.
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.rag.prompts.cleaner import (
    SYSTEM_FOLLOWUP_RESOLVER,
    SYSTEM_QUERY_CLEANER,
)
from app.rag.steps.policy import (
    build_retrieval_policy,
    detect_intent_heuristic,
    detect_missing_facts,
    reconcile_intent,
)
from app.core.config import log


# ============================================================
# FILLER WORDS (Tiếng Việt)
# ============================================================
# Pattern: dùng lookbehind/lookahead thay vì \b (vì \b không hoạt động tốt với
# ký tự có dấu tiếng Việt như ạ, ờ, ể...).
# Token phải đứng riêng — có dấu ngăn cách (space/comma/period/?/!) ở 2 bên.
_FILLER_PATTERN = re.compile(
    r"(?:^|(?<=[^a-zA-ZÀ-ỹà-ỹ0-9_]))("
    r"cho mình hỏi|cho tôi hỏi|xin hỏi|cho hỏi|mình hỏi|"
    r"vậy ạ|vậy nhỉ|ạ|nhỉ|thế|nhé|xin được hỏi"
    r")(?:$|(?=[^a-zA-ZÀ-ỹà-ỹ0-9_]))",
    flags=re.IGNORECASE,
)

# Reference markers - câu có khả năng là follow-up
_REFERENCE_PATTERN = re.compile(
    r"\b(còn|vậy|thế|nó|họ|như vậy|đó|như thế|như trên|như cũ|vẫn)\b",
    flags=re.IGNORECASE,
)


def _rule_based_clean(question: str) -> str:
    """Fallback: chỉ remove filler + normalize whitespace."""
    cleaned = _FILLER_PATTERN.sub("", question)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or question.strip()


def _has_reference_marker(question: str) -> bool:
    """Check nhanh câu có dấu hiệu tham chiếu (heuristic)."""
    if not question:
        return False
    return bool(_REFERENCE_PATTERN.search(question))


# ============================================================
# DETERMINISTIC FOLLOW-UP FALLBACK (không phụ thuộc LLM)
# ============================================================
# Vì sao cần:
#   `_resolve_followup` gọi LLM. Nếu LLM lỗi (429 rate limit, timeout, JSON
#   hỏng) → hàm trả fallback với `history_dependent=False` và câu hỏi giữ
#   nguyên đại từ tham chiếu ("Còn ô tô thì sao?"). B2 không có từ khóa
#   intent → intent rơi về `general_info` → sai hoàn toàn so với expected
#   (`penalty_lookup` / `rule_lookup`).
#   ⇒ Fallback này ghép câu hỏi trước trong history với phần "đối tượng
#   mới" của câu follow-up, để intent đúng ngay cả khi LLM chết.
#
# Ví dụ:
#   prev: "Phạt bao nhiêu khi đi xe máy không nhường đường?"
#   cur : "Còn ô tô thì sao?"  →  "Phạt bao nhiêu khi đi ô tô không nhường đường?"
_FOLLOWUP_SUBJECT_RE = re.compile(
    r"^(?:còn|vậy|thế|như vậy|như thế|đó)?\s*"
    r"(?P<subject>.+?)\s*(?:thì\s*sao|thì\s*vậy|ra\s*sao|thế\s*sao|thì\s*thế\s*sao)?\s*[?.!]*$",
    flags=re.IGNORECASE,
)

# Cụm bị loại bỏ khi ghép (chỉ là phần "hỏi lại" của câu follow-up).
_FOLLOWUP_TAIL_STRIP = (
    "thì thế sao",
    "thì sao",
    "thì vậy",
    "ra sao",
    "thế sao",
)

# Tiền tố tham chiếu ở đầu câu follow-up.
_FOLLOWUP_PREFIX_RE = re.compile(
    r"^(?:còn|vậy|thế|như vậy|như thế|thì)\s+",
    flags=re.IGNORECASE,
)


def _extract_followup_subject(question: str) -> str:
    """Lấy phần "đối tượng mới" từ câu follow-up.

    "Còn ô tô thì sao?"        → "ô tô"
    "Còn ngoài khu đô thị?"     → "ngoài khu đô thị"
    "Vậy mức phạt là bao nhiêu?" → "mức phạt là bao nhiêu"
    """
    q = _rule_based_clean(question or "")
    # Bỏ dấu câu cuối TRƯỚC, nếu không "thì sao?" không khớp "thì sao".
    q = q.strip(" ,.;:?!").strip()
    q = _FOLLOWUP_PREFIX_RE.sub("", q).strip()
    low = q.lower()
    for tail in _FOLLOWUP_TAIL_STRIP:
        if low.endswith(tail):
            q = q[: -len(tail)]
            break
    return q.strip(" ,.;:?!").strip()


# Các cụm mô tả đối tượng, xếp theo độ dài giảm dần để thay đúng cụm.
_SUBJECT_PHRASES: tuple[str, ...] = (
    "xe mô tô, xe gắn máy",
    "xe máy chuyên dùng",
    "xe chở người bốn bánh",
    "người đi bộ",
    "xe mô tô",
    "xe gắn máy",
    "xe máy",
    "xe đạp máy",
    "xe đạp",
    "xe ô tô",
    "ô tô",
    "mô tô",
    "xe tải",
    "xe khách",
    "xe buýt",
    "xe thô sơ",
    "xe cơ giới",
    "ngoài khu đô thị",
    "trong khu đô thị",
    "khu đô thị",
    "đô thị",
)

# Từ bỏ qua khi so sánh "cụm nào trùng chủ đề với subject".
_SUBJECT_STOPWORDS = frozenset(
    {
        "của",
        "cho",
        "với",
        "và",
        "các",
        "những",
        "một",
        "là",
        "được",
        "khi",
        "đi",
        "có",
        "bao",
        "nhiêu",
        "thì",
        "ngoài",
        "trong",
        "ở",
        "tại",
        "mà",
        "thế",
        "nào",
    }
)


def _subject_tokens(text: str) -> set[str]:
    """Tách từ khóa (bỏ stopword) của 1 cụm."""
    words = re.findall(r"[a-zà-ỹ0-9]+", text.lower())
    return {w for w in words if w not in _SUBJECT_STOPWORDS and len(w) > 1}


def _rule_based_resolve_followup(
    question: str,
    history: list[dict[str, str]] | None,
) -> dict[str, Any]:
    """Resolve follow-up bằng heuristic (fallback khi LLM fail).

    Chiến lược: lấy câu hỏi user gần nhất trong history làm "template",
    thay các cụm mô tả đối tượng cũ bằng subject mới của câu follow-up.

    Trả `history_dependent=False` nếu không ghép được (an toàn hơn đoán sai).
    """
    empty = {
        "resolved_query": _rule_based_clean(question),
        "history_dependent": False,
        "context_summary": "",
    }
    if not history:
        return empty

    prev_user = ""
    for msg in reversed(history):
        if (msg.get("role") or "").lower() == "user":
            prev_user = (msg.get("content") or "").strip()
            break
    if not prev_user:
        return empty

    subject = _extract_followup_subject(question)
    if not subject:
        return empty

    prev_clean = _rule_based_clean(prev_user)
    replaced = _replace_subject(prev_clean, subject)
    if not replaced:
        return empty

    return {
        "resolved_query": replaced,
        "history_dependent": True,
        "context_summary": "",
    }


def _replace_subject(prev_query: str, subject: str) -> str:
    """Thay cụm mô tả đối tượng trong `prev_query` bằng `subject`.

    Chọn cụm để thay bằng cách so trùng chủ đề với `subject`:
      - "trong khu đô thị" → "ngoài khu đô thị": cụm trùng chủ đề ("khu đô thị")
        ⇒ thay đúng cụm đó.
      - "đi xe máy ..." → "ô tô": không cụm nào trùng chủ đề ⇒ thay cụm
        mô tả phương tiện duy nhất ("xe máy").
    """
    low_prev = prev_query.lower()
    low_subject = subject.lower()
    subject_words = _subject_tokens(subject)

    # 1) Ưu tiên cụm trùng chủ đề với subject (nhiều từ khóa chung nhất).
    best: tuple[int, int, str, int] | None = None  # (score, len, cand, idx)
    fallback: tuple[int, str, int] | None = None  # (len, cand, idx)

    for cand in _SUBJECT_PHRASES:
        idx = low_prev.find(cand)
        if idx < 0:
            continue
        cand_words = _subject_tokens(cand)
        score = len(subject_words & cand_words)
        # Cụm đã nằm trong subject → thay bằng chính nó là vô nghĩa.
        if cand in low_subject:
            continue
        if fallback is None or len(cand) > fallback[0]:
            fallback = (len(cand), cand, idx)
        if score and (best is None or (score, len(cand)) > (best[0], best[1])):
            best = (score, len(cand), cand, idx)

    chosen = best or fallback
    if not chosen:
        return ""

    if best:
        _, _, cand, idx = best
    else:
        _, cand, idx = fallback  # type: ignore[misc]

    return prev_query[:idx] + subject + prev_query[idx + len(cand):]


def _normalize_history(
    history: list[dict[str, str]] | None,
) -> str:
    """Convert history list → 1 chuỗi compact cho LLM."""
    if not history:
        return ""
    pairs: list[str] = []
    # chỉ lấy 3 cặp cuối
    recent = history[-6:]  # 3 pairs * 2 msg
    pair_buf: list[dict[str, str]] = []
    for msg in recent:
        pair_buf.append(msg)
        if len(pair_buf) == 2:
            user_msg = pair_buf[0].get("content", "")
            asst_msg = pair_buf[1].get("content", "")
            pairs.append(
                f"  Người dùng: {user_msg[:300]}\n"
                f"  Trợ lý: {asst_msg[:300]}"
            )
            pair_buf = []
    return "\n".join(reversed(pairs))


def _parse_llm_json(content: str) -> dict[str, Any] | None:
    """Best-effort parse JSON từ LLM output (handle ```json fence)."""
    content = content.strip()
    if content.startswith("```"):
        # Tách block ``` ... ``` và bỏ ngôn ngữ fence
        parts = content.split("```")
        if len(parts) >= 2:
            content = parts[1]
            if content.startswith("json"):
                content = content[4:]
    content = content.strip()
    try:
        return json.loads(content)
    except Exception:
        return None


# ============================================================
# STEP: RESOLVE FOLLOW-UP (MỚI)
# ============================================================
def _resolve_followup(
    llm,
    question: str,
    history: list[dict[str, str]] | None,
) -> dict[str, Any]:
    """
    B2 substep: resolve câu hỏi follow-up dựa trên history.

    Returns:
        {
            "resolved_query": str,
            "history_dependent": bool,
            "context_summary": str,
        }
    """
    fallback = {
        "resolved_query": _rule_based_clean(question),
        "history_dependent": False,
        "context_summary": "",
    }
    if llm is None or not history:
        # Không có LLM → dùng heuristic resolve (vẫn tốt hơn giữ đại từ).
        return _rule_based_resolve_followup(question, history)

    try:
        history_str = _normalize_history(history)
        if not history_str:
            return _rule_based_resolve_followup(question, history)

        user_msg = (
            f"conversation_history:\n{history_str}\n\n"
            f"current_question: {question}\n\n"
            f"Trả về JSON."
        )
        raw = llm.invoke([
            SystemMessage(content=SYSTEM_FOLLOWUP_RESOLVER),
            HumanMessage(content=user_msg),
        ])
        parsed = _parse_llm_json(raw.content or "")
        if not parsed:
            log.warning(
                "[B2] Follow-up resolver returned unparsable JSON; "
                "falling back to rule-based resolve"
            )
            return _rule_based_resolve_followup(question, history)

        resolved = str(parsed.get("resolved_query") or "").strip()
        if not resolved:
            return _rule_based_resolve_followup(question, history)

        return {
            "resolved_query": resolved,
            "history_dependent": bool(parsed.get("history_dependent", True)),
            "context_summary": str(parsed.get("context_summary") or ""),
        }
    except Exception as exc:
        # LLM chết (429 rate limit, timeout, ...) → KHÔNG được trả câu gốc
        # với đại từ tham chiếu, vì B2 sẽ không nhận ra intent.
        log.warning(
            "[B2] Follow-up resolver failed (%s: %s); "
            "falling back to rule-based resolve",
            type(exc).__name__,
            exc,
        )
        return _rule_based_resolve_followup(question, history)


# ============================================================
# STEP: MAIN QUERY CLEANER (back-compat + mở rộng)
# ============================================================
def step_clean_query(
    llm,
    question: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """
    B2 (v2): làm sạch + tái cấu trúc câu hỏi, có history-aware resolve và
    build retrieval policy cho B4.

    Args:
        llm:       LLM instance (Groq) — có thể None sẽ fallback rule-based.
        question:  raw user question.
        history:   optional conversation history (max 6 msg = 3 pairs).
                   Nếu có + câu có reference marker → sẽ LLM-resolve trước.

    Returns:
        dict với các field cũ (back-compat) + field mới:
          - cleaned_query, legal_domain, key_legal_terms, intent, original (cũ)
          - resolved_query, history_dependent (MỚI)
          - expansion_hint, missing_facts (MỚI)
          - retrieval_policy (MỚI - contract B2→B4)
    """
    # ===== Step 1: resolve follow-up nếu có reference + history =====
    resolution = _resolve_followup(llm, question, history)
    resolved_query = resolution["resolved_query"]
    history_dependent = resolution["history_dependent"]

    # Nếu không cần resolve, fallback cleaned_query = rule-based clean của câu gốc
    if not history_dependent and not resolved_query:
        resolved_query = _rule_based_clean(question)

    # ===== Step 2: gọi LLM với SYSTEM_QUERY_CLEANER trên câu đã resolved =====
    rule_fallback = {
        "cleaned_query": resolved_query,
        "legal_domain": "giao thông đường bộ",
        "key_legal_terms": [],
        "intent": detect_intent_heuristic(question),
        "expansion_hint": "default",
        "missing_facts": [],
    }

    if llm is None:
        cleaned = rule_fallback
        llm_missing_facts: list[str] | None = None
    else:
        try:
            raw = llm.invoke([
                SystemMessage(content=SYSTEM_QUERY_CLEANER),
                HumanMessage(content=f"Câu hỏi của người dùng: {resolved_query}"),
            ])
            parsed = _parse_llm_json(raw.content or "")
            if not parsed:
                cleaned = rule_fallback
                llm_missing_facts = None
            else:
                cleaned = {
                    "cleaned_query": str(parsed.get("cleaned_query") or resolved_query).strip()
                    or resolved_query,
                    "legal_domain": str(parsed.get("legal_domain") or "giao thông đường bộ"),
                    "key_legal_terms": list(parsed.get("key_legal_terms") or []),
                    "intent": str(parsed.get("intent") or "general_info"),
                    "expansion_hint": str(parsed.get("expansion_hint") or "default"),
                    "missing_facts": list(parsed.get("missing_facts") or []),
                }
                # LLM đã trả missing_facts (kể cả list rỗng) → đó là quyết định
                # cuối cùng, KHÔNG được heuristic override.
                # `None` = LLM không trả field này → mới dùng heuristic.
                llm_missing_facts = (
                    list(parsed["missing_facts"])
                    if isinstance(parsed.get("missing_facts"), list)
                    else None
                )
        except Exception:
            cleaned = rule_fallback
            llm_missing_facts = None

    # ===== Step 3: bổ sung heuristic nếu LLM không trả =====
    key_terms = cleaned["key_legal_terms"]
    intent = cleaned["intent"]
    if not key_terms:
        key_terms = [w for w in resolved_query.split() if len(w) >= 3][:5]
    heuristic_intent = detect_intent_heuristic(resolved_query)
    if not intent or intent == "general_info":
        # Re-detect intent với heuristic mở rộng.
        # Dùng `resolved_query` (đã resolve theo history) chứ không phải câu gốc:
        # "Còn ô tô thì sao?" không chứa từ khóa intent, nhưng sau resolve thành
        # "Phạt bao nhiêu khi ô tô không nhường đường?" thì rõ ràng là penalty_lookup.
        if heuristic_intent != "general_info":
            intent = heuristic_intent

    # Hiệu chỉnh intent LLM với heuristic (2 lỗi lặp lại: câu hỏi về biện
    # pháp xử phạt bị xếp rule_lookup; câu hỏi chung chung bị xếp penalty_lookup).
    intent = reconcile_intent(intent, heuristic_intent, resolved_query)

    # Detect missing_facts:
    #   - LLM đã quyết định (kể cả []) → giữ nguyên, KHÔNG override bằng heuristic.
    #   - LLM không trả field → dùng heuristic.
    if llm_missing_facts is not None:
        missing = llm_missing_facts
    else:
        missing = detect_missing_facts(cleaned["cleaned_query"], intent, key_terms)

    # ===== Step 4: build retrieval policy =====
    policy = build_retrieval_policy(
        intent=intent,
        missing_facts=missing,
        expansion_hint=cleaned.get("expansion_hint", "default"),
    )

    # Nếu câu đã được resolve mà ban đầu là reference → flag "neighbors" để
    # B4 expand để chắc chắn không thiếu context (an toàn cho follow-up).
    if history_dependent and policy["expansion"] == "siblings":
        policy["expansion"] = "neighbors"

    # ===== Step 5: trả về full dict =====
    return {
        # ----- back-compat fields (luôn có) -----
        "cleaned_query": cleaned["cleaned_query"],
        "legal_domain": cleaned["legal_domain"],
        "key_legal_terms": key_terms,
        "intent": intent,
        "original": question,
        # ----- new fields -----
        "resolved_query": resolved_query or cleaned["cleaned_query"],
        "history_dependent": history_dependent,
        "expansion_hint": cleaned.get("expansion_hint", "default"),
        "missing_facts": missing,
        "retrieval_policy": policy,
        # ----- debug/observability -----
        "context_summary": resolution.get("context_summary", ""),
    }
