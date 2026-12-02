"""TASK07G4O - A3. Missing-fact classification and grounding handoff.

WHY THIS EXISTS
---------------
G4N case `07H-L6-02` showed two defects at once:

* B2 reported `missing_facts = ["vehicle_type"]` even though the
  conversation had already established the vehicle (the user said "chiếc ô
  tô"). A missing fact that CONTRADICTS a confirmed fact is worse than no
  missing fact at all: B6 then believes it must guess the vehicle.
* B7 passed the answer even though the LLM judge had flagged "contains
  information not present in context". A PASS with a serious issue is a
  false assurance.

This module turns the flat `missing_facts` list into a CONTRACT that B5 and
B6 can act on:

    {
      "blocking":  ["vehicle_type"],   # the answer cannot be concluded
      "advisory":  ["time_period"],    # the answer can be given, with a caveat
      "confirmed": ["vehicle_type"],   # facts the conversation established
      "all":       [...],
    }

The classification is deliberately CONSERVATIVE: a fact that was explicitly
established in the conversation is NEVER blocking, even when B2 asked for
it. A fact that is genuinely unknown stays blocking so B6 asks for a
clarification instead of speculating.
"""
from __future__ import annotations

import re
from typing import Any, Iterable

# ============================================================
# FACT TAXONOMY
# ============================================================
# `blocking` facts prevent a definite conclusion about the asked question.
# `advisory` facts only qualify the answer.
#
# The table lists FACT NAMES, never law. A fact name is a data point about
# the question, not a legal rule.
BLOCKING_FACTS: frozenset[str] = frozenset({
    "vehicle_type",
    "document_scope",
    "specific_article",
    "violation_type",
    "speed_excess",
    "location_context",
    "measured_alcohol_level",
    "alcohol_measurement_unit",
    "alcohol_measurement_medium",
})

ADVISORY_FACTS: frozenset[str] = frozenset({
    "time_period",
    "as_of_date",
    "province",
    "purpose",
    "history_dependent",
    "number_of_vehicles",
    "commercial_purpose",
})

# Facts that the CONVERSATION can establish. When the user has already
# stated one of these, B2 must not ask for it again.
CONVERSATION_ESTABLISHABLE: frozenset[str] = frozenset({
    "vehicle_type",
    "violation_type",
    "time_period",
    "as_of_date",
    "speed_excess",
    "province",
    "document_scope",
})

# ============================================================
# HUMAN-READABLE LABELS
# ============================================================
# Used for the clarification request B6 emits for a blocking fact.
FACT_LABELS: dict[str, str] = {
    "vehicle_type": "loại phương tiện (ô tô, mô tô, xe máy chuyên dùng, ...)",
    "document_scope": "văn bản pháp luật cần áp dụng",
    "specific_article": "điều/khoản cụ thể cần tra cứu",
    "violation_type": "hành vi vi phạm cụ thể",
    "speed_excess": "mức vượt quá tốc độ cho phép",
    "location_context": "địa điểm xảy ra vi phạm",
    "measured_alcohol_level": "kết quả đo nồng độ cồn, gồm giá trị, đơn vị và đo trong máu hay khí thở",
    "alcohol_measurement_unit": "đơn vị của số đo đã nêu",
    "alcohol_measurement_medium": "kết quả đó được đo trong máu hay khí thở",
    "time_period": "thời điểm áp dụng",
    "as_of_date": "thời điểm áp dụng",
    "province": "địa phương áp dụng",
    "purpose": "mục đích sử dụng",
    "number_of_vehicles": "số lượng phương tiện",
    "commercial_purpose": "tính chất thương mại",
    "history_dependent": "mốc thời gian của hành vi",
}

CLARIFICATION_SOURCE_LIMIT = "Chưa tìm được căn cứ pháp lý phù hợp để kết luận cho tình huống này."
OFF_TOPIC_SOURCE_LIMIT = "Các nguồn tìm được chưa có nội dung trực tiếp về nồng độ cồn."
RESTRICTED_SOURCE_LIMIT = "Nguồn hiện có chỉ dùng để đối chiếu, chưa đủ căn cứ xác định phạm vi áp dụng."


def _norm_fact(name: Any) -> str:
    if not isinstance(name, str):
        return ""
    return name.strip().lower().replace(" ", "_").replace("-", "_")


_UNAVAILABLE = re.compile(r"\b(?:không biết|không nhớ|không rõ|chưa (?:có|biết|nhớ|đo|xác định)|không có)\b", re.I)
_OTHER_SUBJECT = re.compile(r"\b(?:bạn (?:của )?tôi|của (?:họ|anh ấy|chị ấy|người khác|người kia))\b", re.I)
_UNAVAILABLE_FACT_CUES = {
    "speed_excess": re.compile(r"\b(?:vượt bao nhiêu|mức vượt)\b", re.I),
    "vehicle_type": re.compile(r"\b(?:loại (?:xe|phương tiện)|xe gì|xe nào)\b", re.I),
}


def availability_from_user(rows, current: str, previous: str = "") -> dict[str, str]:
    """Accept B2's fact states only with a literal quote from a relevant user turn."""
    states_by_turn = [{}, {}]
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        fact = _norm_fact(row.get("fact"))
        state = row.get("state")
        quote = row.get("quote")
        if fact not in FACT_LABELS or state not in ("unavailable", "ambiguous", "confirmed"):
            continue
        if not isinstance(quote, str) or len(quote.strip()) < 8:
            continue
        quote = quote.strip().casefold()
        turn = 1 if quote in current.casefold() else 0
        text = (current if turn else previous).casefold()
        if not turn and state == "confirmed":
            continue
        start = text.find(quote)
        if start < 0:
            continue
        # A quoted fragment can omit the subject on either side.
        before = re.split(r"[.!?;,]", text[:start])[-1]
        after = re.split(r"[.!?;,]", text[start + len(quote):], 1)[0]
        if _OTHER_SUBJECT.search(before + quote + after):
            continue
        if (state == "unavailable" and not _UNAVAILABLE.search(quote)
                or state == "confirmed" and (_UNAVAILABLE.search(quote) or "không phải" in quote)):
            continue
        states = states_by_turn[turn]
        if fact in states and states[fact] != state:
            states[fact] = "ambiguous"
        else:
            states[fact] = state
    return {**states_by_turn[0], **states_by_turn[1]}


def stated_unavailable_facts(text: str, facts: Iterable[str]) -> dict[str, str]:
    """Recover an explicit unavailable statement when B2 omitted its row."""
    clauses = (
        part[match.end():] for part in re.split(r"[.!?;,\n]", text)
        if not _OTHER_SUBJECT.search(part) for match in _UNAVAILABLE.finditer(part)
    )
    tails = list(clauses)
    return {fact: "unavailable" for fact, cue in _UNAVAILABLE_FACT_CUES.items() if fact in facts
            and any(cue.search(tail[:42]) for tail in tails)}


def classify_missing_facts(
    missing_facts: Iterable[Any] | None,
    *,
    confirmed_facts: Iterable[Any] | None = None,
    vehicle_known: bool = False,
) -> dict[str, list[str]]:
    """Split the flat missing-fact list into blocking and advisory parts.

    `confirmed_facts` are facts the CONVERSATION already established. They
    are removed from the missing list entirely: asking for a fact the user
    has already given is the L6-02 bug.

    `vehicle_known` is a convenience shortcut for the most common case.
    """
    confirmed = {
        _norm_fact(f) for f in (confirmed_facts or []) if _norm_fact(f)
    }
    if vehicle_known:
        confirmed.add("vehicle_type")

    raw = [_norm_fact(f) for f in (missing_facts or []) if _norm_fact(f)]

    blocking: list[str] = []
    advisory: list[str] = []
    for fact in dict.fromkeys(raw):
        if fact in confirmed:
            # Established by the conversation -> not missing at all.
            continue
        if fact in ADVISORY_FACTS:
            advisory.append(fact)
        elif fact in BLOCKING_FACTS:
            blocking.append(fact)
        else:
            # An unknown fact name is treated as advisory: it must not
            # block an answer on a fact the pipeline does not understand.
            advisory.append(fact)

    return {
        "blocking": blocking,
        "advisory": advisory,
        "confirmed": sorted(confirmed),
        "all": blocking + advisory,
    }


def clarification_request(
    classification: dict[str, list[str]], *, question: str = "", unavailable_facts: Iterable[str] = (),
) -> str:
    """A short Vietnamese request for the blocking facts.

    Returns "" when nothing blocks the answer.
    """
    blocking = classification.get("blocking") or []
    if not blocking:
        return ""
    from app.rag.steps.policy import alcohol_measurement_unavailable

    unavailable = set(unavailable_facts)
    parts = []
    if "measured_alcohol_level" in blocking:
        parts.append("Lượng bia hoặc rượu đã uống không cho biết kết quả đo nồng độ cồn.")
        if "measured_alcohol_level" in unavailable or alcohol_measurement_unavailable(question):
            unavailable.add("measured_alcohol_level")
            parts.append("Khi chưa có số đo, chỉ có thể đối chiếu các trường hợp theo điều kiện.")
    labels = [FACT_LABELS[fact] for fact in blocking if fact in FACT_LABELS and fact not in unavailable][:4]
    if labels:
        parts.append(f"Để xác định trường hợp áp dụng, bạn có thể cho biết {' và '.join(labels)} không?")
    return " ".join(parts)


def grounding_handoff(
    classification: dict[str, list[str]],
    *,
    has_scope_conflict: bool = False,
    has_wrong_scope_evidence: bool = False,
) -> dict[str, Any]:
    """The instruction handed to B6 so it cannot speculate.

    The handoff says three things:
      * which facts are missing and which of them block the answer,
      * that a blocking fact means a CONDITIONAL answer or a clarification
        request, not a guess,
      * that evidence about a different subject must not be used to conclude.
    """
    blocking = classification.get("blocking") or []
    advisory = classification.get("advisory") or []

    lines: list[str] = []
    if blocking:
        lines.append(
            "Còn thiếu dữ kiện quyết định: "
            + ", ".join(blocking[:8])
            + ". Chỉ trả lời có điều kiện theo đúng các căn cứ được cung cấp, "
            "hoặc yêu cầu người dùng làm rõ; TUYỆT ĐỐI không tự suy đoán "
            "mức phạt hoặc nghĩa vụ khi chưa có căn cứ cho phương tiện đó."
        )
    else:
        lines.append(
            "Các dữ kiện cần thiết đã được xác định từ câu hỏi và hội thoại."
        )
    if advisory:
        lines.append(
            "Dữ kiện phụ còn thiếu (không chặn kết luận, cần nêu rõ điều kiện khi trả lời): "
            + ", ".join(advisory[:8])
            + "."
        )
    if has_scope_conflict:
        lines.append(
            "Có sự xung đột về phạm vi phương tiện giữa câu hỏi và nguồn; "
            "chỉ dùng nguồn đúng đối tượng và nói rõ nếu chưa đủ căn cứ."
        )
    if has_wrong_scope_evidence:
        lines.append(
            "KHÔNG dùng căn cứ của phương tiện khác để kết luận cho phương tiện "
            "của người dùng."
        )

    return {
        "blocking_facts": blocking,
        "advisory_facts": advisory,
        "instructions": " ".join(lines),
        "may_conclude": not blocking and not has_wrong_scope_evidence,
        "must_not_speculate": bool(blocking or has_wrong_scope_evidence),
    }
