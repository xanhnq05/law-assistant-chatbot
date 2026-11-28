"""Check high-impact claims against the legal passages B6 actually received."""
import re
from decimal import Decimal

from app.rag.steps.lexical import article_vehicle_group
from app.rag.steps.vehicle_scope import normalise_vehicle_scope, scope_matches_group


_PLATE = re.compile(r"\bbiển\s+(?:số|(?:đăng ký|gắn\s+(?:trên|vào))|(?:không\s+)?khớp)\b", re.I)
_PLATE_MISMATCH = re.compile(r"không (?:khớp|đúng|phù hợp|trùng)|sai (?:so với|với|thông tin)|khác (?:với|so với)", re.I)
_SOURCE_PLATE = re.compile(
    r"\bbiển (?:số|đăng ký)\b[^.;\n]{0,75}\b(?:không (?:đúng|phù hợp|khớp|trùng)|khác với)\b"
    r"[^.;\n]{0,95}\b(?:đăng ký|giấy tờ)\b|"
    r"\bgắn\b[^.;\n]{0,60}\bbiển (?:số|đăng ký)\b[^.;\n]{0,45}\bkhông đúng\b", re.I,
)
_INDEX = re.compile(r"\[(\d+)\]")
_VALUE = r"\d+(?:[.,]\d+)*"
_MONEY = re.compile(
    rf"(?<![\d./])(?:({_VALUE})\s*(triệu|nghìn|ngàn)?\s*(?:đồng\s*)?(?:đến|[-–—])\s*)?"
    rf"({_VALUE})\s*(triệu|nghìn|ngàn)?\s*(?:đồng|vnđ|vnd)\b", re.I,
)
_CONSEQUENCES = re.compile(r"tịch thu|trừ\s+(?:\d+\s+)?điểm|tước quyền sử dụng|buộc thu hồi|đình chỉ", re.I)
_ASSERTED_SANCTION = re.compile(r"\b(?:bị|phải|sẽ|áp dụng|xử phạt)\b", re.I)
_QUALIFIED = re.compile(r"chưa (?:có|đủ|thể|tìm thấy|xác minh)|không đủ|không thể (?:kết luận|xác định)"
                        r"|không có (?:đủ )?căn cứ|cần (?:kiểm tra|đối chiếu|xác minh)|nếu\s", re.I)
_ONLY_CONDITION = re.compile(r"\b(?:chỉ khi|chỉ áp dụng\s+khi|với điều kiện|trong trường hợp|trừ trường hợp|trừ khi|ngoại lệ)\b", re.I)
_COMPLETENESS = re.compile(r"bản hợp nhất (?:đầy đủ|chính thức)|đã hợp nhất (?:đầy đủ|toàn bộ)|"
                           r"\bkhông (?:có|tồn tại) (?:bất kỳ )?(?:quy định|điều khoản|việc bãi bỏ)\b", re.I)
DETERMINISTIC_ISSUES = frozenset({
    "UNSUPPORTED_CORPUS_OR_CONSOLIDATION_CLAIM", "CITATION_PASSAGE_MISMATCH", "TEMPORAL_OVERCLAIM",
    "UNSUPPORTED_AMOUNT", "UNSUPPORTED_LEGAL_CONSEQUENCE", "UNSUPPORTED_CONDUCT", "OMITTED_APPLICABILITY_CONDITION",
})

_TEMPORAL_CONCLUSION = re.compile(r"đã (?:có hiệu lực|áp dụng)|(?:đang|vẫn) (?:có hiệu lực|áp dụng)|"
                                  r"chịu trách nhiệm|có thẩm quyền", re.I)


def legal_passages(block, rendered):
    """Exclude presentation metadata and annotations from proof of a claim."""
    segments = block.get("raw_legal_segments") or []
    return [p["text"] for p in segments if p.get("node_id") and p.get("text") and p["text"] in rendered]


def plate_registration_mismatch(question):
    return bool(_PLATE.search(question) and _PLATE_MISMATCH.search(question)
                and re.search(r"đăng ký|giấy tờ", question, re.I))


def plate_conduct_in_scope(block, passages, question):
    group = article_vehicle_group(block.get("article_title") or "")
    scope = normalise_vehicle_scope(question)
    if scope.get("groups") and (not group or not scope_matches_group(scope, group)):
        return False
    return any(_SOURCE_PLATE.search(passage) for passage in passages)


def _amount(value, unit):
    if re.fullmatch(r"\d{1,3}(?:[.,]\d{3})+", value):
        value = value.replace(".", "").replace(",", "")
    else:
        value = value.replace(",", ".")
        if value.count(".") > 1:
            return None
    return Decimal(value) * {"triệu": 1000000, "nghìn": 1000, "ngàn": 1000}.get(unit, 1)


def money_values(text):
    result = set()
    for start, start_unit, end, unit in _MONEY.findall(text.casefold()):
        result.add(_amount(end, unit))
        if start:
            result.add(_amount(start, start_unit or unit))
    return result - {None}


def _consequences(text):
    return {re.sub(r"trừ\s+\d+\s+điểm", "trừ điểm", item.casefold()) for item in _CONSEQUENCES.findall(text)}


def receipt_issues(answer, question, context_blocks, coverage, trace, citations, matches_citation):
    """Return only deterministic conflicts. The existing judge handles inference."""
    by_idx = {str(block["citation_index"]): block for block in context_blocks if block.get("citation_index")}
    issues = set()
    incomplete = (coverage.get("state") == "INCOMPLETE" or trace.get("relationship_proof_missing")
                  or re.search(r"\bhợp nhất\b", question, re.I))
    focuses_plate = plate_registration_mismatch(question)
    # A citation on its own line belongs to the immediately preceding claim.
    text = re.sub(r"\n\s*(?=\[\d+\])", " ", answer)
    for claim in re.split(r"\n+|(?<=[.!?;])\s+(?=[A-ZÀ-Ỹ])", text):
        indexes = _INDEX.findall(claim)
        cited = [by_idx[i] for i in indexes if i in by_idx]
        passages = {id(block): legal_passages(block, block.get("context_block") or "") for block in cited}
        bodies = "\n".join(p for group in passages.values() for p in group)
        qualified = bool(_QUALIFIED.search(claim))
        if incomplete and _COMPLETENESS.search(claim) and not qualified:
            issues.add("UNSUPPORTED_CORPUS_OR_CONSOLIDATION_CLAIM")
        if any(not matches_citation(cited, c) for c in citations(claim)) and cited:
            issues.add("CITATION_PASSAGE_MISMATCH")
        if cited and all((b.get("applicability") or {}).get("conclusion_allowed") is False for b in cited):
            later = all((b.get("applicability") or {}).get("temporal_position") in {"LATER_SOURCE", "OUTSIDE_WINDOW"} for b in cited)
            source_attribution = re.search(r"nguyên văn|ghi rằng|quy định ghi|theo (?:nội dung|khoản|điểm|điều)", claim, re.I)
            if _TEMPORAL_CONCLUSION.search(claim) and not qualified and (later or not source_attribution):
                issues.add("TEMPORAL_OVERCLAIM")
        amounts = money_values(claim)
        consequences = _consequences(claim)
        if amounts and (indexes or _ASSERTED_SANCTION.search(claim)) and not amounts <= money_values(bodies):
            issues.add("UNSUPPORTED_AMOUNT")
        if consequences and not qualified and _ASSERTED_SANCTION.search(claim) and not consequences <= _consequences(bodies):
            issues.add("UNSUPPORTED_LEGAL_CONSEQUENCE")
        if focuses_plate and amounts and not qualified:
            if not any(plate_conduct_in_scope(b, passages[id(b)], question) for b in cited):
                issues.add("UNSUPPORTED_CONDUCT")
        if (amounts or consequences or _ASSERTED_SANCTION.search(claim)) and not qualified:
            if len(cited) == 1 and _ONLY_CONDITION.search(bodies) and not _ONLY_CONDITION.search(claim):
                # Limit this check to the operative source sentence sharing the
                # asserted amount or consequence, not exceptions in siblings.
                for passage in passages[id(cited[0])]:
                    if (_ONLY_CONDITION.search(passage)
                            and (amounts & money_values(passage) or consequences & _consequences(passage))):
                        issues.add("OMITTED_APPLICABILITY_CONDITION")
    return sorted(issues)
