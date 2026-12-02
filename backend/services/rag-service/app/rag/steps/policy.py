"""
B2 - Retrieval Policy Decision.

Quyết định CHÍNH SÁCH truy xuất cho B4 dựa trên:
  - intent (penalty / rule / procedure / list_chapters / ...)
  - missing_facts (gợi ý từ B2 rằng user câu hỏi đang thiếu dữ kiện)
  - expansion_hint (broad / focused / list_view)

Theo PDF "tổng hợp sửa đổi các bước":
  - Rule mặc định:
      UP: 1 cấp; DOWN: 1 cấp; HORIZONTAL: mở rộng Khoản cùng Điều
  - Query cấu trúc/danh sách có thể override:
      Hỏi các chương → Document → Chapter
      Hỏi các điều trong chương → Chapter → Article
      Hỏi các khoản trong điều → Article → Clause
  - Không deep traversal mặc định

Đây là **default policy, không phải luật cứng**: B4 có thể override nếu có tín hiệu mạnh hơn.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Literal

from app.rag.steps.vehicle_scope import normalise_vehicle_scope, strip_vi_diacritics

log = logging.getLogger("rag-service")


# ============================================================
# TYPE ALIASES (cũng dùng cho test/docstring)
# ============================================================
Intent = Literal[
    "penalty_lookup",
    "rule_lookup",
    "procedure_lookup",
    "general_info",
    "list_chapters",
    "list_articles",
    "list_clauses",
    "missing_fact_query",
]
Intensity = Literal["default", "deep", "list"]
Expansion = Literal["none", "siblings", "parent", "neighbors"]


# ============================================================
# INTENT DETECTION (heuristic fallback - mở rộng so với bản cũ)
# ============================================================
_HEURISTIC_INTENT_PATTERNS: list[tuple[Intent, tuple[str, ...]]] = [
    # List intents (ưu tiên cao — match phrase có "những ... nào")
    (
        "list_clauses",
        (
            "có những khoản nào", "gồm những khoản", "liệt kê các khoản",
            "các khoản của điều", "khoản nào của điều",
        ),
    ),
    (
        "list_articles",
        (
            "có những điều nào", "gồm những điều", "liệt kê các điều",
            "các điều của chương", "điều nào trong chương",
            "có những điều luật nào", "những điều luật nào",
        ),
    ),
    (
        "list_chapters",
        (
            "có những chương nào", "gồm những chương", "liệt kê các chương",
            "cấu trúc văn bản", "tổng quan văn bản", "tổng quan nghị định",
            "nội dung gì", "gồm những nội dung nào",
        ),
    ),
    # Lookup intents (giữ từ bản gốc)
    (
        "penalty_lookup",
        (
            "phạt bao nhiêu", "mức phạt", "tiền phạt", "xử phạt", "phạt tiền",
            "bị phạt", "phạt như thế nào", "bị xử phạt", "mức xử phạt",
            "tước giấy phép", "bị tước",
        ),
    ),
    (
        "rule_lookup",
        (
            "quy tắc", "được phép", "không được", "có được phép",
            "có quyền", "nghĩa vụ",
            "tốc độ tối đa", "tốc độ cho phép", "thời hạn bao lâu",
            "được quyền ưu tiên", "ưu tiên đi trước", "bao nhiêu km/h",
            "điều kiện được phép",
        ),
    ),
    (
        "procedure_lookup",
        (
            "thủ tục", "đăng ký", "thi ", "cấp ", "đổi ", "làm thế nào để",
            "trình tự",
            "gồm những bước", "cần những giấy tờ",
            "khiếu nại",
        ),
    ),
]

# ============================================================
# HIGH-PRIORITY SIGNALS (thắng các pattern tổng quát bên dưới)
# ============================================================
# Ví dụ "Khi bị phạt oan, tôi có quyền khiếu nại ở đâu?" chứa cả "bị phạt"
# (→ penalty_lookup) lẫn "khiếu nại" (→ procedure_lookup). Câu hỏi thực chất
# hỏi về THỦ TỤC khiếu nại → phải ưu tiên procedure_lookup.
_PRIORITY_INTENT_PATTERNS: list[tuple[Intent, tuple[str, ...]]] = [
    (
        "procedure_lookup",
        (
            "khiếu nại", "thủ tục khiếu nại", "khiếu nại ở đâu",
            "quyền khiếu nại", "tốc độ xử lý vụ vi phạm",
        ),
    ),
]

# ============================================================
# BIỆN PHÁP XỬ PHẠT (sanction) — câu hỏi về hình thức xử phạt
# ============================================================
# "Bị tước giấy phép lái xe tối đa bao nhiêu tháng?" là câu hỏi về MỨC XỬ PHẠT
# (penalty_lookup), không phải về "quy tắc" (rule_lookup) — dù LLM đôi khi
# xếp nhầm vì có chữ "giấy phép"/"tối đa".
_SANCTION_KEYWORDS: tuple[str, ...] = (
    "tước giấy phép lái", "tước quyền sử dụng", "bị tước", "tước giấy phép",
    "thu hồi giấy phép", "đình chỉ hoạt động", "tịch thu phương tiện",
    "trừ điểm giấy phép", "xử phạt", "mức phạt", "mức xử phạt",
)

# ============================================================
# CÂU HỎI CHUNG CHUNG VỀ "VI PHẠM GIAO THÔNG"
# ============================================================
# "Vi phạm giao thông bị phạt bao nhiêu?" KHÔNG nêu hành vi cụ thể → không
# tra được điều luật cụ thể → general_info (mở rộng đa hướng) thay vì
# penalty_lookup (chỉ mở rộng siblings 1 điều).
_GENERIC_VIOLATION_PHRASES: tuple[str, ...] = (
    "vi phạm giao thông",
    "lỗi giao thông",
    "vi phạm",
)

# Hành vi cụ thể — nếu câu hỏi có 1 trong các cụm này thì KHÔNG phải câu hỏi
# chung chung (dù câu có chứa "vi phạm giao thông").
_SPECIFIC_VIOLATION_ACTS: tuple[str, ...] = (
    "không nhường đường", "nhường đường",
    "vượt đèn đỏ", "đèn đỏ",
    "quá tốc độ", "vượt tốc độ", "chạy quá tốc độ",
    "nồng độ cồn", "cồn",
    "mũ bảo hiểm", "đội mũ",
    "ngược chiều", "một chiều",
    "dừng xe", "đậu xe", "tạm dừng",
    "chở quá số người", "chở người",
    "người đi bộ",
    "tước giấy phép lái", "thu hồi giấy phép", "tịch thu", "trừ điểm",
    "đi sai làn", "chuyển làn",
    "rú ga", "còi", "đèn chiếu xa",
    "lạng lách", "đánh võng",
    "tai nạn giao thông",
    "giấy phép lái xe hạng",
)


def detect_intent_heuristic(question: str) -> Intent:
    """
    Heuristic intent detection (khi LLM không khả dụng).
    Mở rộng: thêm list_chapters / list_articles / list_clauses.
    """
    q = question.lower().strip()
    if not q:
        return "general_info"
    # Signal đặc thù (ưu tiên cao) — ví dụ "khiếu nại" trong câu hỏi về
    # thủ tục khiếu nại, dù câu đó cũng chứa "bị phạt".
    for intent, keywords in _PRIORITY_INTENT_PATTERNS:
        if any(kw in q for kw in keywords):
            return intent
    # Câu hỏi chung chung về "vi phạm giao thông" mà KHÔNG nêu hành vi cụ thể
    # → general_info (không đủ dữ kiện để khoanh vùng điều luật).
    if any(p in q for p in _GENERIC_VIOLATION_PHRASES) and not any(
        a in q for a in _SPECIFIC_VIOLATION_ACTS
    ):
        return "general_info"
    # Match theo thứ tự ưu tiên (list_* trước, lookup sau)
    for intent, keywords in _HEURISTIC_INTENT_PATTERNS:
        if any(kw in q for kw in keywords):
            return intent
    return "general_info"


def reconcile_intent(llm_intent: str, heuristic_intent: str, query: str) -> str:
    """
    Đối chiếu intent từ LLM với intent từ heuristic để chọn cái đúng.

    LLM thường đúng, nhưng có 2 lỗi lặp lại:
      1. Câu hỏi về BIỆN PHÁP XỬ PHẠT ("bị tước giấy phép lái xe tối đa bao nhiêu
         tháng?") bị xếp thành rule_lookup vì có chữ "giấy phép"/"tối đa".
      2. Câu hỏi CHUNG CHUNG ("vi phạm giao thông bị phạt bao nhiêu?") bị xếp
         thành penalty_lookup dù không nêu hành vi cụ thể → không tra được điều luật.

    Args:
        llm_intent:      intent LLM trả về.
        heuristic_intent: intent từ detect_intent_heuristic.
        query:           câu hỏi (đã resolve history nếu có).

    Returns:
        intent đã hiệu chỉnh.
    """
    if llm_intent not in _INTENSITY_BY_INTENT:
        llm_intent = heuristic_intent
    q = (query or "").lower()
    if not q:
        return llm_intent or heuristic_intent

    # 1) Câu hỏi chung chung về "vi phạm giao thông" → general_info.
    if any(p in q for p in _GENERIC_VIOLATION_PHRASES) and not any(
        a in q for a in _SPECIFIC_VIOLATION_ACTS
    ):
        return "general_info"

    # 2) Câu hỏi về biện pháp xử phạt → penalty_lookup (không phải rule_lookup).
    if llm_intent == "rule_lookup" and heuristic_intent == "penalty_lookup":
        if any(kw in q for kw in _SANCTION_KEYWORDS):
            return "penalty_lookup"

    return llm_intent or heuristic_intent


# ============================================================
# MISSING FACT DETECTION (mới)
# ============================================================
_MISSING_FACT_HINTS: dict[str, tuple[str, ...]] = {
    # vehicle_type: câu hỏi phạt mà thiếu "xe gì"
    "vehicle_type": (
        # các cụm từ mơ hồ không chỉ rõ xe gì
        "đi như thế nào", "vi phạm", "lỗi", "phạt bao nhiêu", "mức phạt",
    ),
    # document_scope: "nghị định nào quy định", "văn bản nào"
    "document_scope": (
        "văn bản nào", "nghị định nào", "luật nào", "thông tư nào",
    ),
    # specific_article: câu chỉ rõ điều luật
    # (helper - thường KHÔNG bị missing)
    "time_period": (
        "từ năm", "trước năm", "sau năm", "hiện nay", "hiện tại",
    ),
}

# ============================================================
# VEHICLE TYPES (đủ để nhận diện "đã nêu loại xe")
# ============================================================
# TASK07G4O A1: the authoritative vehicle vocabulary now lives in
# `app.rag.steps.vehicle_scope`, which also understands the
# diacritic-free / colloquial spellings users actually type
# ("oto", "xe may"). The tuple below is kept as a compatibility
# list for callers that still import it.
_VEHICLE_TYPES: tuple[str, ...] = (
    "xe máy", "xe ô tô", "ô tô", "mô tô", "xe gắn máy", "xe đạp",
    "xe đạp máy", "xe tải", "container", "xe khách", "xe buýt",
    "xe máy chuyên dùng", "xe thô sơ", "xe cơ giới", "mô tô",
)

# ============================================================
# VIOLATION-SPECIFIC BEHAVIOURS (mức phạt phụ thuộc loại xe)
# ============================================================
# Dấu hiệu cho các câu hỏi mức phạt cần đối chiếu theo loại phương tiện.
_VEHICLE_SPECIFIC_VIOLATIONS: tuple[str, ...] = (
    "vượt đèn đỏ",
    "qua đèn đỏ",
    "không chấp hành hiệu lệnh của đèn tín hiệu",
    "không đội mũ bảo hiểm",
    "đội mũ bảo hiểm",
    "chở quá số người",
    "chở hàng",
    "chạy quá tốc độ",
    "vượt tốc độ",
    "nồng độ cồn",
    "không nhường đường",
    "đi ngược chiều",
    "đi sai làn",
    "dừng xe",
    "đậu xe",
    "đỗ xe",
    "tạm dừng",
)


def mentions_vehicle_type(query: str) -> bool:
    """True when the question names a vehicle (in any common spelling).

    TASK07G4O A1: this used to be a plain substring test against
    `_VEHICLE_TYPES`, which missed the diacritic-free forms the users
    actually type ("oto chạy qua toc 12km/h"). It now delegates to the
    shared vehicle vocabulary so B2 and B4 agree on what a vehicle is.
    """
    if any(vehicle in query.casefold() for vehicle in _VEHICLE_TYPES):
        return True
    try:
        return normalise_vehicle_scope(query)["status"] != "absent"
    except Exception:  # noqa: BLE001 - never break a request on a heuristic
        return False


ALCOHOL_TOPIC = "nồng độ cồn"
_ALCOHOL_DETAILS = ("alcohol_measurement_unit", "alcohol_measurement_medium")
_DRINKING = re.compile(
    r"\buong\s+(?:(?:\d+|mot|hai|ba|bon|nam|vai|may|nhieu|mot it|chut)\s+)?"
    r"(?:(?:lon|chai|ly|coc|chen)\s+)?(?:bia|ruou)\b"
)
_DRIVING = re.compile(r"\b(?:lai|chay|di|dieu khien)\s+(?:xe\b|o to\b|mo to\b|phuong tien\b)")
_GENERAL_REQUEST = re.compile(
    r"\b(?:quy dinh chung|nguyen tac|tong quat|(?:cac|toan bo|tat ca|liet ke)\s+(?:cac\s+)?(?:khung|muc)\s+(?:phat|xu phat))\b"
)
_PERSONAL_INCIDENT = re.compile(r"\b(?:toi|minh|em|chau)\s+(?:da\s+)?(?:uong|lai|di|chay|do|dau|dung|bi)\b")
_SPEED_EXCESS = re.compile(
    r"\b(?:(?:vuot(?: qua)?(?: (?:toc do|muc))?|qua toc do)(?: (?:quy dinh|cho phep|toi da))?\s+"
    r"(\d+(?:[.,]\d+)?)\s*km\s*/\s*h\b|"
    r"(\d+(?:[.,]\d+)?)\s*km\s*/\s*h\s+(?:cao\s+)?hon\s+muc\b)"
)
_ALCOHOL_VALUE = re.compile(
    r"\b(?:(?:nong do con|ket qua (?:do|dung)|do(?: duoc)?)\s*(?:trong\s+)?"
    r"(?P<before>mau|khi tho|hoi tho)?\s*(?:la|duoc|:)?\s*)?"
    r"(?P<value>\d+(?:[.,]\d+)?)\s*(?P<unit>mg\s*/\s*(?:100\s*ml|dl|l)|g\s*/\s*l|‰|phan nghin)?"
    r"\s*(?:trong\s+)?(?P<after>mau|khi tho|hoi tho)?",
)
_ALCOHOL_UNAVAILABLE = re.compile(r"\b(?:chua (?:co ket qua do|do(?: duoc)?|kiem tra)|khong (?:co|biet) ket qua do)\b")
_OTHER_MEASUREMENT_SUBJECT = re.compile(
    r"\b(?:(?:ket qua do|nong do con|so do|khi tho|hoi tho|mau)\s+cua\s+(?!(?:toi|minh|em)\b)\w+"
    r"|(?:ban|anh|chi|em|bo|me|vo|chong)\s+(?:cua\s+)?(?:toi|minh|em)\b)"
)
FACT_CORRECTION_PREFIX = re.compile(
    r"^(?:(?:(?:toi|minh|em)\s+)?(?:dinh chinh|sua lai)\s*[:;,]?\s*"
    r"|(?:a\s+)?(?:toi|minh|em)\s+nham\s*[:;,]\s*)"
)
_MEASUREMENT_STATEMENT = re.compile(
    r"^(?:(?:toi|minh|em)\s+)?(?:ket qua (?:do|dung)\b|do(?: duoc)?\s+(?=\d|trong\b)|"
    r"nong do con\b|chua (?:co ket qua do|do\b)|khong (?:co|biet) ket qua do\b|"
    r"(?:(?:khong phai|ma la|dung la)\s+)?(?=\d))"
)
_NEGATED_VALUE = re.compile(r"\b(?:khong (?:phai|qua|den|toi)|chua toi)(?: la)?\s*$")
_CLAUSE_BREAK = re.compile(r"[;!?\n]|(?<!\d)[.,]|[.,](?!\d)")


def _drinking_and_driving(question: str, plain: str) -> bool:
    # Stripping the accent from "nhậu" conflates it with "nhau".
    drinking = _DRINKING.search(plain) or re.search(r"\bnhậu\b", question.casefold())
    return bool(drinking and _DRIVING.search(plain))


def alcohol_retrieval_topic(question: str) -> str:
    plain = strip_vi_diacritics(question)
    measured_breath = re.search(r"\d+(?:[.,]\d+)?\s*mg\s*/\s*l\s*(?:khi tho|hoi tho)\b", plain)
    if "nong do con" in plain or _drinking_and_driving(question, plain):
        return ALCOHOL_TOPIC
    if measured_breath and (_DRIVING.search(plain) or is_alcohol_measurement_update(question)):
        reading = _alcohol_measurement(question)
        if reading and (reading["before"] or reading["after"]) in ("khi tho", "hoi tho"):
            return ALCOHOL_TOPIC
    return ""


def is_alcohol_measurement_update(question: str) -> bool:
    """Recognize short reports that may update the preceding alcohol case."""
    plain = FACT_CORRECTION_PREFIX.sub("", strip_vi_diacritics(question).strip())
    clause = _CLAUSE_BREAK.split(plain, maxsplit=1)[0]
    prefix = _MEASUREMENT_STATEMENT.match(clause)
    if not prefix or _OTHER_MEASUREMENT_SUBJECT.search(clause):
        return False
    if clause.startswith("nong do con"):
        return bool(_ALCOHOL_VALUE.match(clause))
    return not clause[prefix.end():prefix.end() + 1].isdigit() or any(
        match["unit"] or match.start("value") > match.start()
        for match in _ALCOHOL_VALUE.finditer(clause)
    )


def _alcohol_measurement_status(question: str) -> tuple[re.Match[str] | None, bool]:
    """Accept an unambiguous reading from the user's own report."""
    candidates: dict[tuple[str, str, str], re.Match[str]] = {}
    unavailable = False
    for clause in _CLAUSE_BREAK.split(strip_vi_diacritics(question)):
        clause = clause.strip()
        corrected = FACT_CORRECTION_PREFIX.sub("", clause)
        if _OTHER_MEASUREMENT_SUBJECT.search(corrected):
            continue
        reported = _MEASUREMENT_STATEMENT.match(corrected)
        if not reported and not re.match(r"^(?:(?:toi|minh|em)\s+(?:di|lai|dieu khien)|dieu khien)\b", corrected):
            continue
        if _ALCOHOL_UNAVAILABLE.search(corrected):
            unavailable = True
            continue
        correction = corrected != clause
        previous_end = 0
        for match in _ALCOHOL_VALUE.finditer(corrected):
            before = corrected[previous_end:match.start()].rstrip()
            reported_prefix = corrected[previous_end:match.start("value")]
            previous_end = match.end()
            if _NEGATED_VALUE.search(before):
                continue
            if re.match(r"\s*(?:lon|chai|ly|coc|chen|lit|tuoi|nam)\b", corrected[match.end():]):
                continue
            if not match["unit"] and match.start("value") == match.start():
                continue
            if correction or re.search(r"\b(?:ket qua dung|dung la|ma la)\b", reported_prefix):
                candidates.clear()
                correction = False
            medium = match["before"] or match["after"] or ""
            key = (
                match["value"].replace(",", "."),
                re.sub(r"\s+", "", match["unit"] or ""),
                "khi tho" if medium == "hoi tho" else medium,
            )
            candidates[key] = match
    if len(candidates) == 1:
        return next(iter(candidates.values())), False
    return None, unavailable and not candidates


def _alcohol_measurement(question: str) -> re.Match[str] | None:
    return _alcohol_measurement_status(question)[0]


def alcohol_measurement_for_retrieval(question: str) -> str:
    """Keep only the affirmative reading for numerical range matching."""
    reading = _alcohol_measurement(question)
    if reading and reading["unit"]:
        unit = re.sub(r"\s+", "", reading["unit"])
        return f"{reading['value']} {unit}"
    return ""


def without_previous_alcohol_measurement(question: str) -> str:
    """Remove an established reading when rebuilding a case after a correction."""
    reading = _alcohol_measurement(question)
    if not reading:
        return question
    parts = re.split(f"({_CLAUSE_BREAK.pattern})", question)
    for index in range(0, len(parts), 2):
        clause = parts[index].strip()
        plain = strip_vi_diacritics(clause)
        if len(clause) == len(plain) and plain == reading.string:
            updated = clause[:reading.start()] + clause[reading.end():]
            parts[index] = f" {updated.strip()} " if updated.strip() else ""
            if not updated.strip() and index > 0:
                parts[index - 1] = ""
    return "".join(parts).strip()


def alcohol_measurement_unavailable(question: str) -> bool:
    return _alcohol_measurement_status(question)[1]


def alcohol_measurement_facts(question: str) -> list[str]:
    """Recognize a reported measurement without treating drink counts as measurements."""
    match = _alcohol_measurement(question)
    if not match:
        return []
    confirmed = ["measured_alcohol_level"]
    if match["unit"]:
        confirmed.append("alcohol_measurement_unit")
    if match["before"] or match["after"]:
        confirmed.append("alcohol_measurement_medium")
    return confirmed


def general_application_request(query: str) -> bool:
    plain = strip_vi_diacritics(query)
    return bool(_GENERAL_REQUEST.search(plain) and not _PERSONAL_INCIDENT.search(plain))


def speed_excess_for_application(text: str) -> str:
    """Use only a literal relative excess, not the vehicle's absolute speed."""
    values = set()
    for clause in _CLAUSE_BREAK.split(strip_vi_diacritics(text)):
        if (_OTHER_MEASUREMENT_SUBJECT.search(clause)
                or re.search(r"\b(?:khong (?:biet|ro|nho)|chua (?:biet|ro)|khoang|uoc chung)\b", clause)):
            continue
        for match in _SPEED_EXCESS.finditer(clause):
            if not _NEGATED_VALUE.search(clause[:match.start()]):
                values.add(match[1] or match[2])
    return f"{values.pop()} km/h" if len(values) == 1 else ""


def application_missing_facts(
    query: str, intent: str, *, vehicle_known: bool, measurement_text: str, speed_excess_known: bool = False,
) -> tuple[list[str], set[str]]:
    """Return reliable gaps and model hints that do not fit the requested answer."""
    plain = strip_vi_diacritics(query)
    measurement_slots = {"measured_alcohol_level", *_ALCOHOL_DETAILS}
    if general_application_request(query):
        return [], {"vehicle_type", "speed_excess", "location_context", *measurement_slots}

    personal = bool(re.search(r"\b(?:toi|minh|em)\b", plain))
    if alcohol_retrieval_topic(query):
        incident = personal or _drinking_and_driving(query, plain) or is_alcohol_measurement_update(measurement_text)
        if not incident and intent != "penalty_lookup":
            return [], {"vehicle_type", *measurement_slots}
        missing = [] if vehicle_known else ["vehicle_type"]
        if incident or _alcohol_measurement(measurement_text):
            confirmed = alcohol_measurement_facts(measurement_text)
            if "measured_alcohol_level" not in confirmed:
                return missing + ["measured_alcohol_level"], set(_ALCOHOL_DETAILS)
            missing.extend(fact for fact in _ALCOHOL_DETAILS if fact not in confirmed)
            return missing, set()
        return missing, measurement_slots

    applicable_penalty = intent == "penalty_lookup" or (personal and intent == "general_info")
    speeding = re.search(r"\b(?:qua|vuot) toc do\b", plain)
    vehicle_issue = speeding or any(strip_vi_diacritics(act) in plain for act in _VEHICLE_SPECIFIC_VIOLATIONS)
    unlicensed = bool(re.search(r"\bkhong co (?:bang lai|giay phep lai xe)\b", plain))
    missing = ["vehicle_type"] if applicable_penalty and not vehicle_known and (vehicle_issue or unlicensed) else []
    if applicable_penalty and personal:
        if speeding and not speed_excess_known:
            missing.append("speed_excess")
        if re.search(r"\b(?:dung|do|dau) xe sai quy dinh\b", plain) and not re.search(r"\b(?:tai|tren|o)\s+\w+", plain):
            missing.append("location_context")
    return missing, measurement_slots


def detect_missing_facts(
    cleaned_query: str,
    intent: Intent,
    key_terms: list[str],
) -> list[str]:
    """
    Phát hiện các dữ kiện có thể thiếu trong câu hỏi.

    Heuristic:
      - penalty_lookup thiếu loại xe với hành vi cần đối chiếu theo phương tiện
      - list_* intent không trigger missing (user muốn list tổng quát)
      - Các intent khác: check keyword mơ hồ

    Returns:
        list[str]: danh sách tên fact bị missing (vd ["vehicle_type", "document_scope"]).
                   Danh sách rỗng nếu heuristic không phát hiện dữ kiện thiếu.
    """
    missing: list[str] = []
    q = cleaned_query.lower()

    # List intents không tính missing - user muốn overview
    if intent.startswith("list_"):
        return missing

    # Penalty lookup thường cần vehicle_type rõ ràng — NHƯNG chỉ khi mức phạt
    # thực sự phụ thuộc loại xe. Câu hỏi đã nêu loại xe → không thiếu.
    if intent == "penalty_lookup":
        has_vehicle_specific_violation = any(
            v in q for v in _VEHICLE_SPECIFIC_VIOLATIONS
        )
        if not mentions_vehicle_type(q) and has_vehicle_specific_violation:
            missing.append("vehicle_type")

    # Các intent khác: detect chung
    for fact_name, hints in _MISSING_FACT_HINTS.items():
        if fact_name == "vehicle_type":
            continue  # đã xử lý ở trên
        if any(hint in q for hint in hints) and len(key_terms) <= 1:
            missing.append(fact_name)

    return missing


# ============================================================
# POLICY BUILDER (chính)
# ============================================================
_INTENSITY_BY_INTENT: dict[Intent, Intensity] = {
    "penalty_lookup": "default",
    "rule_lookup": "default",
    "procedure_lookup": "default",
    "general_info": "default",
    "list_chapters": "list",
    "list_articles": "list",
    "list_clauses": "list",
    "missing_fact_query": "deep",
}


_EXPANSION_BY_INTENT: dict[Intent, Expansion] = {
    "penalty_lookup": "siblings",    # mặc định: lấy các Khoản cùng Điều
    "rule_lookup": "siblings",
    "procedure_lookup": "parent",      # thủ tục thường nằm ở level cao hơn
    # Câu hỏi chung chung ("vi phạm giao thông bị phạt bao nhiêu?") không
    # xác định được điều luật → cần mở rộng đa hướng để không bỏ sót.
    "general_info": "neighbors",
    "list_chapters": "none",          # list, không mở rộng
    "list_articles": "none",
    "list_clauses": "none",
    "missing_fact_query": "neighbors", # thiếu dữ kiện → mở rộng đủ hướng
}


_MAX_EVIDENCE_BY_INTENT: dict[Intent, int] = {
    "penalty_lookup": 10,
    "rule_lookup": 10,
    "procedure_lookup": 8,
    "general_info": 10,
    "list_chapters": 5,
    "list_articles": 20,
    "list_clauses": 20,
    "missing_fact_query": 15,
}


_FILTERS_BY_INTENT: dict[Intent, dict[str, Any]] = {
    # Penalty thường nằm ở Nghị định; cần filter active
    "penalty_lookup": {
        "require_active": True,
        "document_type": "Nghị định",
    },
    # Intent quy tắc, thủ tục hoặc giải thích chưa xác định loại văn bản.
    # Khi có trích dẫn cụ thể, B4 dùng phạm vi văn bản đã xác minh từ graph.
    "rule_lookup": {
        "require_active": True,
        "document_type": None,
    },
    "procedure_lookup": {
        "require_active": True,
        "document_type": None,
    },
    # List overview → không filter active (xem cả structure)
    "list_chapters": {
        "require_active": False,
        "document_type": None,
    },
    "list_articles": {
        "require_active": False,
        "document_type": None,
    },
    "list_clauses": {
        "require_active": False,
        "document_type": None,
    },
    # Thiếu fact → không filter (lấy rộng, để B7 + user tự chọn)
    "missing_fact_query": {
        "require_active": False,
        "document_type": None,
    },
    "general_info": {
        "require_active": True,
        "document_type": None,
    },
}


def build_retrieval_policy(
    intent: str,
    *,
    missing_facts: list[str] | None = None,
    expansion_hint: str = "default",
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """
    Build retrieval policy cho B4.

    Args:
        intent:           intent từ B2
        missing_facts:    list fact bị thiếu (nếu không rỗng → boost expansion)
        expansion_hint:   "broad" | "focused" | "list_view" (gợi ý từ B2)
        overrides:        dict cho phép override 1 phần policy
                          (vd: {"intensity": "deep"} nếu LLM tự tin).

    Returns:
        dict policy:
            {
                "intensity": "default"|"deep"|"list",
                "expansion": "none"|"siblings"|"parent"|"neighbors",
                "max_evidence_hint": int,
                "filters": {"require_active": bool, "document_type": str|None},
                "missing_facts": list[str],
                "source_intent": str,           # để debug
            }
    """
    # Validate intent — fallback về general_info nếu không hợp lệ
    valid_intents = set(_INTENSITY_BY_INTENT.keys())
    safe_intent: Intent = intent if intent in valid_intents else "general_info"

    policy: dict[str, Any] = {
        "intensity": _INTENSITY_BY_INTENT[safe_intent],
        "expansion": _EXPANSION_BY_INTENT[safe_intent],
        "max_evidence_hint": _MAX_EVIDENCE_BY_INTENT[safe_intent],
        "filters": dict(_FILTERS_BY_INTENT[safe_intent]),
        "missing_facts": list(missing_facts or []),
        "source_intent": safe_intent,
    }

    # Nếu có missing_facts → boost lên neighbors để lấy đủ context
    if policy["missing_facts"] and safe_intent != "missing_fact_query":
        if policy["expansion"] == "siblings":
            policy["expansion"] = "neighbors"

    # Áp dụng expansion_hint.
    # Chỉ "list_view" được phép override, và chỉ khi intent thực sự là list_*.
    # "broad"/"focused" KHÔNG override expansion: intent đã quyết định mức mở
    # rộng, còn hint chỉ là gợi ý mờ — override ở đây làm policy lệch khỏi
    # intent (vd penalty_lookup bị đổi sang neighbors chỉ vì hint="broad").
    if expansion_hint == "list_view" and safe_intent.startswith("list_"):
        policy["expansion"] = "none"
        policy["intensity"] = "list"

    # Áp dụng overrides (nếu có)
    if overrides:
        for key in ("intensity", "expansion", "max_evidence_hint"):
            if key in overrides and overrides[key] is not None:
                policy[key] = overrides[key]
        if "filters" in overrides and isinstance(overrides["filters"], dict):
            policy["filters"].update(overrides["filters"])

    return policy


def merge_policy_with_env(
    policy: dict[str, Any],
    *,
    default_max_evidence: int | None = None,
    default_intensity: str | None = None,
) -> dict[str, Any]:
    """
    Áp dụng ENV default (nếu có) làm fallback an toàn — không bao giờ downscale
    `max_evidence_hint` xuống dưới ENV default.
    """
    if default_max_evidence is not None:
        policy["max_evidence_hint"] = max(
            int(policy.get("max_evidence_hint", 10)),
            int(default_max_evidence),
        )
    return policy
