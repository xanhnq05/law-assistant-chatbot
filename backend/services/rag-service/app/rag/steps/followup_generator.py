"""
B8 - Intelligent Follow-up Question Generator (TASK08A2).

4-layer pipeline:
  B8.1 Context Preparation   — structured, token-aware context from delivered B6 evidence,
                               final user-visible answer (head + limitation/conclusion tail),
                               B2 resolved/confirmed/missing facts, and bounded recent user turns.
                               Never leaks unadmitted evidence when b6_admission receipt exists.
  B8.2 Candidate Generation  — single LLM call (<= 1 call/turn, 0..num candidates), consistent
                               "0 to max N" prompt, user-perspective send vs prefill clarification.
  B8.3 Candidate Validation  — honest deterministic guardrails (JSON/schema, exact & near-dup,
                               original/history/confirmed-fact re-ask, invalid article refs,
                               high-risk ungrounded sanctions/premises inherited from B6,
                               source-only/temporal conflicts, clarification prefill safety).
                               Not a second B7 and not a claim of complete legal semantic verification.
  B8.4 Ranking & Selection   — priority ranking (blocking missing facts > intent relevance >
                               grounding > usefulness/novelty > diversity), caps at <= num
                               without generic filler, heuristic score clearly documented.

Failure handling:
  - Never breaks B6 answer.
  - On provider error / 429 / timeout / malformed JSON: returns [] unless reliable structured
    blocking_facts exist (in which case emits 1-2 deterministic prefill clarification prompts).
  - Records safe status/reason diagnostics (no secrets) in optional debug_out dict.
"""
from __future__ import annotations

import json
import logging
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.core.config import (
    FOLLOWUP_ANSWER_CHAR_BUDGET,
    FOLLOWUP_CONTEXT_CHAR_BUDGET,
    FOLLOWUP_NUM_DEFAULT,
    FOLLOWUP_NUM_MAX,
)
from app.core.models import VerificationStatus
from app.rag.grounding import FACT_LABELS
from app.rag.groq_rate_limit import LLMRateLimited
from app.rag.prompts.followup import SYSTEM_FOLLOWUP_GENERATION
from app.rag.steps.lexical import canonical_phrases
from app.rag.steps.vehicle_scope import normalise_vehicle_scope
from app.rag.verification_inputs import addresses
from app.rag.verification_rules import money

if TYPE_CHECKING:
    from app.core.models import VerificationResult
    from app.rag.schemas.legal_context import LegalContext

log = logging.getLogger("rag-service")

# ============================================================
# CONSTANTS
# ============================================================
DEFAULT_NUM_FOLLOWUPS = FOLLOWUP_NUM_DEFAULT
MAX_NUM_FOLLOWUPS = FOLLOWUP_NUM_MAX
FOLLOWUP_TIMEOUT_MSG = (
    "Xin lỗi, hệ thống không thể gợi ý câu hỏi tiếp theo lúc này."
)

ALLOWED_KINDS = frozenset({
    "clarification",
    "conditional",
    "temporal",
    "exploration",
    "next_action",
})

_EMPTY_PATTERNS = (
    re.compile(r"^\s*$"),
    re.compile(r"^[?.!,\s]+$"),
)

_LOW_QUALITY_HINTS = (
    "chưa rõ",
    "không biết",
    "có lẽ",
    "tuỳ trường hợp",
    "tùy trường hợp",
    "bạn có muốn biết thêm gì không",
    "còn câu hỏi nào khác không",
)

_VI_STOPWORDS = frozenset({
    "la", "gi", "nao", "co", "khong", "duoc", "cua", "va", "voi", "cho",
    "trong", "khi", "neu", "thi", "ve", "tai", "theo", "cac", "nhung",
    "mot", "nhu", "the", "bao", "nhieu", "bi", "phai", "hay", "hoac",
    "toi", "ban", "minh", "nay", "do", "sau", "truoc", "tu", "den",
    "se", "da", "dang", "con", "de", "bo", "quy", "dinh",
})

_BOT_OFFER_PREFIX_RE = re.compile(
    r"^(?:bạn\s+có\s+muốn\s+biết\s+(?:thêm\s+(?:chi\s+tiết\s+|thông\s+tin\s+)?(?:về\s+)?)?|"
    r"bạn\s+muốn\s+biết\s+(?:thêm\s+(?:chi\s+tiết\s+|thông\s+tin\s+)?(?:về\s+)?)?|"
    r"bạn\s+có\s+cần\s+(?:biết\s+|thông\s+tin\s+về\s+)?|"
    r"bạn\s+muốn\s+tìm\s+hiểu\s+(?:thêm\s+)?(?:về\s+)?)",
    re.I,
)

_FACT_GATHERING_PREFIXES = (
    "vui lòng cho biết",
    "bạn có thể cung cấp",
    "bạn vui lòng cung cấp",
    "bạn cần cung cấp",
    "bạn đang ",
    "bạn đã ",
    "ngày xảy ra",
    "ngày cấp",
    "giấy phép được cấp ngày nào",
    "việc vi phạm",
    "xe ưu tiên thuộc loại nào",
    "thời hạn còn lại",
)

_FACT_GATHERING_RE = re.compile(
    r"(?:của\s+bạn|của\s+mình|ngày\s+cấp\s+giấy\s+phép|ngày\s+vi\s+phạm|ngày\s+ghi\s+hình|"
    r"đã\s+được\s+tiếp\s+nhận.*chưa|thuộc\s+loại\s+nào)",
    re.I,
)


# ============================================================
# STRUCTURED CONTEXT (B8.1)
# ============================================================
@dataclass
class PreparedFollowupContext:
    question: str
    resolved_query: str
    intent: str
    answer_digest: str
    evidence_text: str
    evidence_count: int
    evidence_meta: list[str] = field(default_factory=list)
    allowed_articles: set[str] = field(default_factory=set)
    allowed_doc_numbers: set[str] = field(default_factory=set)
    allowed_article_clauses: set[tuple[str, str]] = field(default_factory=set)
    article_corpus_ascii: dict[str, str] = field(default_factory=dict)
    evidence_corpus_lower: str = ""
    confirmed_facts: list[str] = field(default_factory=list)
    blocking_facts: list[str] = field(default_factory=list)
    missing_facts: list[str] = field(default_factory=list)
    unavailable_facts: set[str] = field(default_factory=set)
    asked_facts: set[str] = field(default_factory=set)
    vehicle_groups: tuple[str, ...] = ()
    answer_strategy: str = ""
    answered_amount: bool = False
    answered_sanctions: set[str] = field(default_factory=set)
    cited_legal_text: str = ""
    admitted_addresses: set[tuple[str, str | None, str | None]] = field(default_factory=set)
    has_admission: bool = False
    clarification_request: str = ""
    recent_user_questions: list[str] = field(default_factory=list)
    as_of_dates: list[str] = field(default_factory=list)
    has_source_only: bool = False
    has_corpus_limitation: bool = False
    is_verified: bool = False
    verification_status: str = "unknown"
    skipped_reason: str | None = None


def _strip_accents(text: str) -> str:
    text = text.replace("đ", "d").replace("Đ", "D")
    nfkd = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch))


def _normalize_text(text: str) -> str:
    """Lowercase + strip + collapse whitespace."""
    return re.sub(r"\s+", " ", (text or "").lower().strip())


def _content_tokens(text: str) -> set[str]:
    ascii_low = _strip_accents((text or "").lower())
    toks = re.findall(r"[a-z0-9]+", ascii_low)
    return {t for t in toks if t not in _VI_STOPWORDS}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _digest_answer(answer: str, max_chars: int = FOLLOWUP_ANSWER_CHAR_BUDGET) -> str:
    """Token-aware answer digest preserving BOTH opening caveats and tail conclusions/limitations."""
    text = (answer or "").strip()
    if len(text) <= max_chars:
        return text

    head_budget = int(max_chars * 0.45)
    tail_budget = int(max_chars * 0.35)
    mid_budget = max(120, max_chars - head_budget - tail_budget - 30)

    head = text[:head_budget].rstrip()
    tail = text[-tail_budget:].lstrip()
    middle = text[head_budget : len(text) - tail_budget]

    # Extract high-signal lines from the middle (limitations, repeals, delayed dates, missing facts)
    signal_re = re.compile(
        r"(kết luận|lưu ý|giới hạn|dữ kiện còn thiếu|bãi bỏ|chưa có hiệu lực|"
        r"01/07/202\d|chỉ đối chiếu|ngoại lệ|phạt tiền|tịch thu)",
        re.I,
    )
    highlights: list[str] = []
    used = 0
    for line in middle.splitlines():
        s = line.strip()
        if not s or not signal_re.search(s):
            continue
        if used + len(s) + 1 > mid_budget:
            break
        highlights.append(s)
        used += len(s) + 1

    parts = [head]
    if highlights:
        parts.append("[...trích yếu...]\n" + "\n".join(highlights))
    else:
        parts.append("[...]")
    parts.append(tail)
    return "\n".join(parts)[:max_chars]


def _compact_evidence_block(idx: int, ev: Any, max_chars: int) -> str:
    """Strip repetitive provenance/header boilerplate while keeping legal identity & operative text."""
    meta = getattr(ev, "metadata", None) or {}
    raw_block = (getattr(ev, "context_block", None) or "").strip()
    citation = str(meta.get("citation") or "").strip()
    if not citation and getattr(ev, "hierarchy_path", None):
        citation = " - ".join(str(x) for x in ev.hierarchy_path if x)

    # Strip boilerplate lines that waste B8 tokens without adding legal substance
    cleaned_lines: list[str] = []
    for line in raw_block.splitlines():
        s = line.strip()
        if not s:
            continue
        if s.startswith("[Chưa xác minh phiên bản") or s.startswith("Cơ quan ban hành:"):
            continue
        if re.match(r"^Chương\s+[IVXLC0-9]+:", s, re.I):
            continue
        cleaned_lines.append(s)

    body = "\n".join(cleaned_lines) if cleaned_lines else raw_block
    # Avoid duplicating long decree title if citation already carries doc number + provision
    eff = str(getattr(ev, "effective_from", None) or meta.get("law_date_effective") or "").strip()
    scope = meta.get("applicability") if isinstance(meta.get("applicability"), dict) else {}
    flags: list[str] = []
    if eff:
        flags.append(f"hl:{eff}")
    if scope.get("conclusion_allowed") is False:
        flags.append("source_only")
    flag_str = f" ({', '.join(flags)})" if flags else ""
    header = f"[{idx}] {citation}{flag_str}" if citation else f"[{idx}]{flag_str}"

    # If body starts with the full decree number+long title line, drop just the title bloat
    body_lines = body.splitlines()
    if len(body_lines) >= 2 and citation and body_lines[0].startswith(("Nghị định ", "Luật ", "Thông tư ")):
        body = "\n".join(body_lines[1:])

    avail = max(120, max_chars - len(header) - 2)
    if len(body) > avail:
        body = body[: avail - 3].rstrip() + "..."
    return f"{header}\n{body}"


def _extract_article_refs(text: str) -> set[str]:
    return set(re.findall(r"(?:điều|dieu)\s+(\d+[a-z]?)", _strip_accents((text or "").lower())))


def _extract_article_clause_pairs(text: str) -> set[tuple[str, str]]:
    s = _strip_accents((text or "").lower())
    pairs: set[tuple[str, str]] = set()
    for art, cl in re.findall(r"dieu\s+(\d+[a-z]?)\s*,?\s*khoan\s+(\d+)", s):
        pairs.add((art, cl))
    for cl, art in re.findall(r"khoan\s+(\d+)\s*,?\s*dieu\s+(\d+[a-z]?)", s):
        pairs.add((art, cl))
    return pairs


def _extract_doc_numbers(text: str) -> set[str]:
    return set(re.findall(r"\b(\d{1,4}/\d{4}/(?:nđ-cp|nd-cp|qh\d+|tt-[a-z]+))\b", _strip_accents((text or "").lower())))


def _normalize_confirmed_facts(cleaned: dict[str, Any] | None, legal_context: "LegalContext | None") -> list[str]:
    out: list[str] = []
    sources: list[Any] = []
    if isinstance(cleaned, dict):
        sources.append(cleaned.get("confirmed_facts"))
        vs = cleaned.get("explicit_vehicle_scope") or cleaned.get("vehicle_scope") or {}
        if isinstance(vs, dict) and vs.get("status") == "single" and vs.get("groups"):
            out.append(f"phương tiện: {vs['groups'][0]}")
    if legal_context and getattr(legal_context, "request", None):
        req = legal_context.request
        sources.append(req.missing_fact_classification.get("confirmed"))
        sources.append(req.grounding.get("confirmed_facts"))
    for src in sources:
        if isinstance(src, list):
            for item in src:
                if isinstance(item, dict):
                    k = str(item.get("fact") or item.get("key") or item.get("name") or "").strip()
                    v = str(item.get("value") or "").strip()
                    label = f"{k}: {v}" if k and v else (k or v)
                else:
                    label = str(item or "").strip()
                if label and label not in out:
                    out.append(label)
        elif isinstance(src, dict):
            for k, v in src.items():
                if v:
                    label = f"{k}: {v}"
                    if label not in out:
                        out.append(label)
    return out[:10]


def prepare_followup_context(
    *,
    question: str,
    answer: str,
    legal_context: "LegalContext | None" = None,
    verification: "VerificationResult | None" = None,
    history: list[dict[str, str]] | None = None,
    cleaned: dict[str, Any] | None = None,
    context_budget: int = FOLLOWUP_CONTEXT_CHAR_BUDGET,
    answer_budget: int = FOLLOWUP_ANSWER_CHAR_BUDGET,
) -> PreparedFollowupContext:
    """B8.1 — Build structured, token-aware context strictly from B6-delivered evidence."""
    ver_status = verification.status.value if verification is not None else "none"
    is_verified = verification is not None and verification.status == VerificationStatus.PASS

    # 1. Strict delivered-evidence selection: NEVER leak unadmitted evidence if receipt exists
    evidence_items: list[Any] = []
    receipt_present = False
    if legal_context is not None:
        stats = legal_context.stats or {}
        receipt = stats.get("b6_admission")
        if isinstance(receipt, dict) and (receipt.get("invoked") or "items" in receipt):
            receipt_present = True
            from app.rag.admission import delivered_evidence
            evidence_items = delivered_evidence(legal_context)
        else:
            evidence_items = list(legal_context.evidence or [])

    if not evidence_items:
        return PreparedFollowupContext(
            question=question,
            resolved_query=question,
            intent="",
            answer_digest=_digest_answer(answer, answer_budget),
            evidence_text="",
            evidence_count=0,
            is_verified=is_verified,
            verification_status=ver_status,
            skipped_reason="no_admitted_evidence" if receipt_present else "no_evidence",
        )

    # 2. Index ALL delivered evidence (even beyond index 6!) for grounding & prioritization
    cited_indices = {int(x) for x in re.findall(r"\[(\d+)\]", answer or "")}
    allowed_articles: set[str] = set()
    allowed_doc_numbers: set[str] = set()
    allowed_article_clauses: set[tuple[str, str]] = set()
    article_corpus_ascii: dict[str, str] = {}
    evidence_meta: list[str] = []
    corpus_chunks: list[str] = []
    as_of_dates_set: set[str] = set()
    has_source_only = False
    admitted_addresses = set()
    cited_passages = []

    scored_items: list[tuple[int, int, Any]] = []
    for position, ev in enumerate(evidence_items, start=1):
        meta = getattr(ev, "metadata", None) or {}
        idx = meta.get("citation_index") or position
        block = (getattr(ev, "context_block", None) or "").strip()
        cit = str(meta.get("citation") or "")
        doc_num = str(meta.get("law_document_number") or "")
        art_num = str(meta.get("article_number") or "").strip().lower()
        clause_num = str(meta.get("clause_number") or "").strip().lower()
        point_num = str(meta.get("point_number") or "").strip().lower().rstrip(".)")
        if art_num:
            admitted_addresses.add((art_num, clause_num or None, point_num or None))

        item_arts: set[str] = set()
        if art_num:
            allowed_articles.add(art_num)
            item_arts.add(art_num)
            if clause_num:
                allowed_article_clauses.add((art_num, clause_num))
        cit_arts = _extract_article_refs(cit)
        blk_arts = _extract_article_refs(block)
        allowed_articles.update(cit_arts)
        allowed_articles.update(blk_arts)
        item_arts.update(cit_arts)
        allowed_article_clauses.update(_extract_article_clause_pairs(cit))
        allowed_article_clauses.update(_extract_article_clause_pairs(block))
        if art_num:
            for cl in re.findall(r"\bkhoan\s+(\d+)\b", _strip_accents(f"{cit}\n{block}".lower())):
                allowed_article_clauses.add((art_num, cl))
        blk_ascii = _strip_accents(f"{cit}\n{block}".lower())
        for a_ref in item_arts:
            article_corpus_ascii[a_ref] = article_corpus_ascii.get(a_ref, "") + "\n" + blk_ascii
        if doc_num:
            allowed_doc_numbers.add(_strip_accents(doc_num.lower()))
        allowed_doc_numbers.update(_extract_doc_numbers(cit))
        allowed_doc_numbers.update(_extract_doc_numbers(block))

        if getattr(ev, "hierarchy_path", None):
            evidence_meta.extend(str(x) for x in ev.hierarchy_path if x)
        if cit:
            evidence_meta.append(cit)
        corpus_chunks.append(f"{cit}\n{block}")

        scope = meta.get("applicability") if isinstance(meta.get("applicability"), dict) else {}
        if idx in cited_indices and scope.get("conclusion_allowed") is not False:
            for segment in meta.get("raw_legal_segments") or []:
                passage = segment.get("text") or ""
                if passage and passage in block:
                    cited_passages.append(passage)
            if not receipt_present and getattr(ev, "content", ""):
                cited_passages.append(ev.content)
        if scope.get("conclusion_allowed") is False:
            has_source_only = True
        if scope.get("as_of_date"):
            as_of_dates_set.add(str(scope["as_of_date"]).strip())

        # Prioritize cited sources, repeal/amendment/exception/delayed-commencement, source_only
        prio = 0
        if idx in cited_indices:
            prio += 5
        low = block.lower()
        if any(k in low for k in ("bãi bỏ", "sửa đổi", "chuyển tiếp", "hiệu lực thi hành", "trừ ", "ngoại lệ")):
            prio += 4
        if meta.get("amendment_passages") or getattr(ev, "amendments", None):
            prio += 3
        if scope.get("conclusion_allowed") is False:
            prio += 3
        if idx <= 3:
            prio += 1
        scored_items.append((prio, idx, ev))

    # Select highest-priority items within context_budget (so important items at #7/#8/#9 are NEVER dropped!)
    scored_items.sort(key=lambda t: (-t[0], t[1]))
    chosen: list[tuple[int, str]] = []
    used_chars = 0
    # Allocate fair per-item cap so more distinct high-priority provisions fit cleanly
    target_items = min(len(scored_items), 8)
    base_cap = max(260, min(520, context_budget // max(1, target_items)))

    for prio, idx, ev in scored_items:
        remaining = context_budget - used_chars
        if remaining < 140:
            break
        cap = min(base_cap if prio >= 4 else int(base_cap * 0.8), remaining)
        compact = _compact_evidence_block(idx, ev, max_chars=cap)
        if compact.strip():
            chosen.append((idx, compact))
            used_chars += len(compact) + 5

    # Restore original citation index order [1], [2], ... for LLM readability
    chosen.sort(key=lambda t: t[0])
    evidence_text = "\n\n".join(text for _, text in chosen)

    # 3. Extract B2 & conversation metadata
    resolved_query = question
    intent = ""
    blocking_facts: list[str] = []
    missing_facts: list[str] = []
    clarification_request = ""
    has_corpus_limitation = has_source_only
    unavailable_facts: set[str] = set()
    vehicle_groups: tuple[str, ...] = ()
    answer_strategy = ""

    if isinstance(cleaned, dict):
        if cleaned.get("resolved_query"):
            resolved_query = str(cleaned["resolved_query"]).strip()
        if cleaned.get("intent"):
            intent = str(cleaned["intent"]).strip()
        if cleaned.get("as_of_date"):
            as_of_dates_set.add(str(cleaned["as_of_date"]).strip())
        for mf in cleaned.get("missing_facts") or []:
            s = str(mf or "").strip()
            if s and s not in missing_facts:
                missing_facts.append(s)
        unavailable_facts.update(fact for fact, state in (cleaned.get("fact_availability") or {}).items()
                                 if state == "unavailable")

    if legal_context is not None:
        req = getattr(legal_context, "request", None)
        if req is not None:
            if getattr(req, "resolved_query", None):
                resolved_query = str(req.resolved_query).strip()
            if not intent and getattr(req, "intent", None):
                intent = str(req.intent).strip()
            grounding = getattr(req, "grounding", None) or {}
            if isinstance(grounding, dict):
                unavailable_facts.update(grounding.get("unavailable_facts") or ())
                for bf in grounding.get("blocking_facts") or []:
                    s = str(bf or "").strip()
                    if s and s not in blocking_facts:
                        blocking_facts.append(s)
                if grounding.get("clarification_request"):
                    clarification_request = str(grounding["clarification_request"]).strip()
            vehicle_groups = tuple(req.vehicle_scope.get("groups") or ())
            rp = getattr(req, "retrieval_policy", None) or {}
            for mf in rp.get("missing_facts") or []:
                s = str(mf or "").strip()
                if s and s not in missing_facts:
                    missing_facts.append(s)
        stats = legal_context.stats or {}
        answer_strategy = str(stats.get("answer_strategy") or "")
        coverage = (stats.get("b6_admission") or {}).get("required_coverage") or {}
        if stats.get("missing_document_references") or coverage.get("state") == "INCOMPLETE":
            has_corpus_limitation = True
        if re.search(r"\bhợp nhất\b", resolved_query, re.I):
            has_corpus_limitation = True

    confirmed_facts = _normalize_confirmed_facts(cleaned, legal_context)

    # Recent user questions only (bounded, excluding current question; assistant messages NOT treated as law)
    recent_user_questions: list[str] = []
    cur_norm = _normalize_text(question)
    for msg in reversed(history or []):
        if str(msg.get("role", "")).lower() != "user":
            continue
        c = str(msg.get("content") or "").strip()
        if not c or _normalize_text(c) == cur_norm:
            continue
        recent_user_questions.append(c[:140])
        if len(recent_user_questions) >= 2:
            break
    recent_user_questions.reverse()

    if not vehicle_groups:
        vehicle_groups = tuple(normalise_vehicle_scope(resolved_query).get("groups") or ())
    confirmed_ids = _confirmed_fact_ids(confirmed_facts)
    if len(vehicle_groups) == 1:
        confirmed_ids.add("vehicle_type")
    blocked = {_fact_key(label) for label in unavailable_facts} - confirmed_ids
    if "measured_alcohol_level" in blocked:
        blocked.update(("alcohol_measurement_unit", "alcohol_measurement_medium"))
    asked_facts = _facts_requested_in_answer(answer)

    return PreparedFollowupContext(
        question=question.strip(),
        resolved_query=resolved_query,
        intent=intent,
        answer_digest=_digest_answer(answer, answer_budget),
        evidence_text=evidence_text,
        evidence_count=len(chosen),
        evidence_meta=evidence_meta,
        allowed_articles=allowed_articles,
        allowed_doc_numbers=allowed_doc_numbers,
        allowed_article_clauses=allowed_article_clauses,
        article_corpus_ascii=article_corpus_ascii,
        evidence_corpus_lower="\n".join(corpus_chunks).lower(),
        confirmed_facts=confirmed_facts,
        blocking_facts=blocking_facts,
        missing_facts=missing_facts,
        unavailable_facts=blocked,
        asked_facts=asked_facts,
        vehicle_groups=vehicle_groups,
        answer_strategy=answer_strategy,
        answered_amount=bool(money(_normalize_text(answer))),
        answered_sanctions=_sanctions_answered(answer),
        cited_legal_text="\n".join(cited_passages),
        admitted_addresses=admitted_addresses,
        has_admission=receipt_present,
        clarification_request=clarification_request,
        recent_user_questions=recent_user_questions,
        as_of_dates=sorted(d for d in as_of_dates_set if d),
        has_source_only=has_source_only,
        has_corpus_limitation=has_corpus_limitation,
        is_verified=is_verified,
        verification_status=ver_status,
    )


def _build_user_prompt(ctx: PreparedFollowupContext, num: int) -> str:
    """Build compact, structured B8.2 user prompt."""
    lines: list[str] = [f"Câu hỏi gốc: {ctx.question}"]
    if ctx.resolved_query and ctx.resolved_query.split() != ctx.question.split():
        lines.append(f"Câu hỏi đã làm rõ (B2): {ctx.resolved_query}")
    if ctx.intent:
        lines.append(f"Intent: {ctx.intent}")
    if ctx.recent_user_questions:
        lines.append("Các lượt người dùng đã hỏi trước đó (không lặp lại): " + " | ".join(ctx.recent_user_questions))
    if ctx.confirmed_facts:
        lines.append("Tình tiết người dùng ĐÃ XÁC NHẬN (KHÔNG hỏi lại): " + "; ".join(ctx.confirmed_facts))
    if ctx.as_of_dates:
        lines.append("Mốc thời điểm đang xét: " + ", ".join(ctx.as_of_dates))

    notes: list[str] = []
    askable = _askable_facts(ctx)
    if askable:
        bf_str = ", ".join(_humanize_fact_label(fact) for fact in sorted(askable)[:5])
        notes.append(
            f"Câu hỏi đang thiếu tình tiết quyết định ({bf_str}): ưu tiên gợi ý mục clarification "
            "với interaction_mode='prefill' và prefill_template có chỗ trống '...' để người dùng tự điền."
        )
    if ctx.unavailable_facts:
        notes.append("Người dùng xác nhận chưa có các dữ kiện này, không hỏi lại: "
                     + ", ".join(_humanize_fact_label(fact) for fact in sorted(ctx.unavailable_facts)))
    if ctx.asked_facts:
        notes.append("Câu trả lời đã hỏi các dữ kiện này, không lặp lại: "
                     + ", ".join(_humanize_fact_label(fact) for fact in sorted(ctx.asked_facts)))
    if ctx.answer_strategy:
        notes.append(f"Chiến lược của câu trả lời chính: {ctx.answer_strategy}.")
    if ctx.has_corpus_limitation or ctx.has_source_only:
        notes.append(
            "Phạm vi căn cứ hiện có giới hạn/source_only (chưa xác minh hiệu lực toàn văn tại ngày hỏi): "
            "không đặt câu hỏi giả định cơ quan trong văn bản cũ còn thẩm quyền thực tế hay bản hợp nhất đã đầy đủ."
        )
    if notes:
        lines.append("Lưu ý ngữ cảnh:\n- " + "\n- ".join(notes))

    answer_label = (
        "Câu trả lời hiển thị (B7 đã kiểm chứng — chỉ dùng hiểu hội thoại, không thay thế căn cứ)"
        if ctx.is_verified
        else "Câu trả lời hiển thị (chưa qua bước kiểm chứng B7 — chỉ dùng hiểu hội thoại, không coi là nguồn pháp luật)"
    )
    lines.append(f"\n{answer_label}:\n{ctx.answer_digest}")
    lines.append(f"\nCăn cứ pháp lý đã gửi cho B6 (NGUỒN DUY NHẤT để grounding):\n{ctx.evidence_text}")
    lines.append(f"\nHãy gợi ý từ 0 đến tối đa {num} mục tiếp theo bằng JSON hợp lệ.")
    return "\n".join(lines)


# ============================================================
# JSON PARSING (Balanced multi-fallback)
# ============================================================
def _extract_balanced_json(text: str, open_ch: str, close_ch: str) -> str | None:
    start = text.find(open_ch)
    while start != -1:
        depth = 0
        in_str = False
        esc = False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                if esc:
                    esc = False
                elif ch == "\\":
                    esc = True
                elif ch == '"':
                    in_str = False
            else:
                if ch == '"':
                    in_str = True
                elif ch == open_ch:
                    depth += 1
                elif ch == close_ch:
                    depth -= 1
                    if depth == 0:
                        return text[start : i + 1]
        start = text.find(open_ch, start + 1)
    return None


def _parse_followup_json(content: str) -> list[dict[str, Any]] | None:
    """Parse JSON từ LLM output với balanced bracket extraction."""
    if not content:
        return None
    content = content.strip()

    if content.startswith("```"):
        parts = content.split("```")
        if len(parts) >= 2:
            content = parts[1]
            if content.startswith(("json", "JSON")):
                content = content[4:]
            content = content.strip()

    content = re.sub(r",\s*([}\]])", r"\1", content)

    data: Any = None
    try:
        data = json.loads(content)
    except Exception:
        for open_ch, close_ch in (("{", "}"), ("[", "]")):
            candidate = _extract_balanced_json(content, open_ch, close_ch)
            if candidate:
                candidate = re.sub(r",\s*([}\]])", r"\1", candidate)
                try:
                    data = json.loads(candidate)
                    break
                except Exception:
                    data = None

    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict):
        for key in ("followups", "follow_ups", "questions", "items"):
            val = data.get(key)
            if isinstance(val, list):
                return [x for x in val if isinstance(x, dict)]
        if data.get("question"):
            return [data]
    return None


# ============================================================
# B8.3 — DETERMINISTIC CANDIDATE VALIDATION
# ============================================================
_FACT_TERMS = {
    "vehicle_type": r"loai (?:xe|phuong tien)|phuong tien (?:gi|nao)|(?:lai|di) xe (?:gi|nao)",
    "measured_alcohol_level": r"ket qua do|so do|nong do con|muc do con|nong do do duoc",
    "alcohol_measurement_unit": r"don vi",
    "alcohol_measurement_medium": r"mau hay (?:khi |hoi )?tho|khi tho hay mau|phuong phap do",
    "speed_excess": r"muc vuot|vuot bao nhieu|(?:vuot|qua) toc do bao nhieu",
    "time_period": r"(?:ngay|thoi diem).{0,22}(?:vi pham|xay ra)|(?:vi pham|xay ra).{0,22}(?:ngay nao|khi nao)",
    "as_of_date": r"(?:moc|thoi diem|ngay) ap dung",
    "permit_issue_date": r"ngay cap|cap ngay nao",
    "location_context": r"dia diem|noi xay ra|vi pham o dau",
}
_ASK_USER = re.compile(r"\b(?:ban (?:co the |vui long )?(?:cho biet|cung cap|xac nhan)|"
                       r"vui long|xin cho biet|cung cap them|bo sung (?:thong tin|du kien))\b")
_SANCTION_TERMS = {
    "points": r"tru(?:\s+\d+|\s+bao nhieu)?\s+diem|diem tru|so diem.{0,18}bi tru",
    "revocation": r"tuoc (?:quyen su dung |quyen lai )?(?:giay phep|gplx|bang lai|xe)",
    "confiscation": r"tich thu (?:xe|phuong tien)\b",
}
_AMOUNT_QUERY = re.compile(r"\b(?:muc (?:tien )?phat|phat tien|phat bao nhieu|che tai nao)\b")
_NEW_SCENARIO = re.compile(r"\b(?:ngoai le|giam nhe|tang nang|tai nan|tai pham|"
                           r"khieu nai|nop phat|nop tien phat|thanh toan|thu tuc|bien ban)\b")


def _fact_key(label: str) -> str:
    label = _strip_accents(label.casefold()).strip()
    return next((fact for fact, terms in _FACT_TERMS.items() if re.fullmatch(terms, label)),
                label.replace(" ", "_"))


def _fact_ids(text: str) -> set[str]:
    plain = _strip_accents(_normalize_text(text))
    facts = {key for key, terms in _FACT_TERMS.items() if re.search(rf"\b(?:{terms})\b", plain)}
    return facts | {key for key, label in FACT_LABELS.items() if _strip_accents(label) in plain}


def _confirmed_fact_ids(labels: list[str]) -> set[str]:
    return {_fact_key(label.split(":", 1)[0]) for label in labels}


def _askable_facts(ctx: PreparedFollowupContext) -> set[str]:
    confirmed = _confirmed_fact_ids(ctx.confirmed_facts)
    if len(ctx.vehicle_groups) == 1:
        confirmed.add("vehicle_type")
    return ({_fact_key(fact) for fact in ctx.blocking_facts}
            - confirmed - ctx.unavailable_facts - ctx.asked_facts)


def _is_fact_request(text: str, facts: set[str]) -> bool:
    low = _normalize_text(text)
    plain = _strip_accents(low)
    return bool(_ASK_USER.search(plain) or _FACT_GATHERING_RE.search(low)
                or any(low.startswith(p) for p in _FACT_GATHERING_PREFIXES)
                or facts and re.search(r"\b(?:bao nhieu|khi nao|ngay nao|loai nao|xe gi|xe nao|o dau)\b", plain)
                and not re.search(r"\b(?:phat|duoc phep|quy dinh|thu tuc)\b", plain))


def _facts_requested_in_answer(answer: str) -> set[str]:
    facts: set[str] = set()
    for sentence in re.split(r"(?<=[?!])\s+|(?<!\.)\.(?!\.)\s+|\n", answer or ""):
        requested = _fact_ids(sentence)
        if sentence.rstrip().endswith("?") and _is_fact_request(sentence, requested):
            facts.update(requested)
    return facts


def _sanctions_answered(answer: str) -> set[str]:
    plain = _strip_accents(_normalize_text(answer))
    numerics = {"points": r"\d+\s+diem\b", "revocation": r"\d+\s+(?:thang|nam)\b",
                "confiscation": r"\b(?:bi|se)\s+tich thu\b"}
    return {key for key, terms in _SANCTION_TERMS.items() if re.search(terms, plain)
            and re.search(numerics[key], plain)}


def _context_issue(question: str, kind: str, template: str, ctx: PreparedFollowupContext) -> str | None:
    plain = _strip_accents(_normalize_text(question))
    facts = _fact_ids(question + "\n" + template)
    if kind == "clarification" or _is_fact_request(question, facts):
        confirmed = _confirmed_fact_ids(ctx.confirmed_facts)
        if len(ctx.vehicle_groups) == 1:
            confirmed.add("vehicle_type")
        resolved = _strip_accents(_normalize_text(ctx.resolved_query))
        # Keep compatibility for senders with no structured fact handoff.
        if re.search(r"\b\d{1,2}/\d{1,2}/\d{4}\b", resolved):
            confirmed.add("time_period")
        if re.search(r"\b\d+(?:[.,]\d+)?\s*km/h\b", resolved):
            confirmed.add("speed_excess")
        if facts & confirmed:
            return "reasks_confirmed_fact"
        if facts & ctx.unavailable_facts:
            return "reasks_unavailable_fact"
        if facts & ctx.asked_facts:
            return "duplicates_answer_clarification"
        askable = _askable_facts(ctx)
        if "measured_alcohol_level" in askable:
            askable |= {"alcohol_measurement_unit", "alcohol_measurement_medium"}
        if not facts or not facts <= askable:
            return "clarification_not_needed"
        return None

    groups = set(normalise_vehicle_scope(question)["groups"])
    if len(ctx.vehicle_groups) == 1 and groups - set(ctx.vehicle_groups):
        return "different_vehicle"
    current_acts = set(canonical_phrases(ctx.resolved_query, require_action=True))
    asked_acts = set(canonical_phrases(question, require_action=True))
    if current_acts and asked_acts - current_acts:
        return "different_conduct"

    sanctions = {key for key, terms in _SANCTION_TERMS.items() if re.search(terms, plain)}
    new_condition = _NEW_SCENARIO.search(plain) and not _NEW_SCENARIO.search(
        _strip_accents(_normalize_text(ctx.resolved_query))
    )
    if not new_condition and (sanctions & ctx.answered_sanctions
                              or ctx.answered_amount and not sanctions and _AMOUNT_QUERY.search(plain)):
        return "already_answered"
    neutral = bool(re.search(r"\b(?:co|lieu)\b.+\bkhong\s*\??$", plain)
                   or re.search(r"\b(?:co the|co hay khong|co quy dinh nao)\b", plain))
    if ctx.has_admission and new_condition and not neutral and re.search(
        r"\b(?:se|chac chan)\s+(?:tang nang|giam nhe|bi (?:phat|tru|tuoc|tich thu))\b", plain,
    ):
        return "unverified_change_in_penalty"
    if ctx.has_admission and sanctions and not neutral:
        proof = _strip_accents(_normalize_text(ctx.cited_legal_text))
        if (new_condition or ctx.answer_strategy in {"conditional", "partial", "insufficient"}
                or any(not re.search(_SANCTION_TERMS[key], proof) for key in sanctions)):
            return "unverified_sanction_premise"
    if ctx.answer_strategy in {"partial", "insufficient"} and re.search(
        r"\b(?:gioi han|nguong|muc) (?:duoc phep|cho phep|nay)\b", plain,
    ) and not neutral:
        return "unverified_rule_premise"
    if ctx.has_admission and ctx.intent == "penalty_lookup" and not new_condition:
        overlap = _content_tokens(question) & _content_tokens(ctx.resolved_query)
        if len(overlap) < 2 and not re.search(
            r"\b(?:vi pham|truong hop|hanh vi|quyet dinh|loi) (?:nay|do|tren)\b", plain,
        ) and not (sanctions and neutral):
            return "insufficient_topic_overlap"
    return None


def _has_unsafe_premise(question: str, ctx: PreparedFollowupContext) -> str | None:
    """Deterministic high-precision checks for unsafe premises inherited from B6 or violating limitations.

    Note: This is a targeted guardrail, NOT complete legal semantic verification.
    """
    q_low = _normalize_text(question)
    q_ascii = _strip_accents(q_low)
    ev_low = ctx.evidence_corpus_lower
    ev_ascii = _strip_accents(ev_low)

    # 1. Presupposing license point deduction when NOT present in delivered evidence
    #    Allow neutral existence questions ("có bị trừ điểm ... không?"),
    #    reject presuppositional magnitude questions ("mức điểm trừ", "mức phạt điểm trừ", "bị trừ bao nhiêu điểm").
    if "tru diem" not in ev_ascii and "diem tru" not in ev_ascii:
        asks_neutral = bool(re.search(r"\bco\b.{0,30}\b(?:tru diem|diem tru)\b.{0,35}\bkhong\b", q_ascii))
        presupposes_points = bool(
            re.search(
                r"((?:muc|so)\s+(?:phat\s+)?diem\s+tru|so\s+diem\s+(?:se\s+)?bi\s+tru|"
                r"bi\s+tru\s+bao\s+nhieu\s+diem|tru\s+bao\s+nhieu\s+diem|"
                r"diem\s+tru.{0,35}la\s+bao\s+nhieu|muc\s+tru\s+diem)",
                q_ascii,
            )
        )
        if presupposes_points and not asks_neutral:
            return "unsupported_point_deduction_premise"

    # 2. Presupposing vehicle confiscation when evidence only mentions plate confiscation
    if not re.search(_SANCTION_TERMS["confiscation"], ev_ascii):
        if re.search(r"(xe bi tich thu|tich thu phuong tien|tich thu xe|lay lai xe bi tich thu)", q_ascii) and not re.search(
            r"\b(?:co|lieu)\b.+\bkhong\s*\??$", q_ascii,
        ):
            return "unsupported_vehicle_confiscation_premise"

    # 3. Presupposing license revocation duration when not in delivered evidence
    if "tuoc quyen su dung giay phep" not in ev_ascii and "tuoc giay phep" not in ev_ascii:
        if re.search(r"(bi tuoc.*bao lau|thoi han tuoc giay phep|tuoc bang lai bao lau)", q_ascii):
            return "unsupported_license_revocation_premise"

    # 4. Presupposing combining/summing fines when user explicitly requested separate bases
    q_orig_ascii = _strip_accents(ctx.question.lower())
    if any(k in q_orig_ascii for k in ("tach can cu", "rieng cho hai", "theo tung nguoi")):
        if re.search(r"(tong muc phat|cong gop|tinh tong.*phat)", q_ascii):
            return "contradicts_separate_fines_request"

    # 5. Source-only historical operational authority presupposition (generic agency pattern)
    if ctx.has_source_only and ctx.as_of_dates:
        if re.search(
            r"\b(?:bo|co quan)\s+[a-z0-9\s]{2,40}\s+"
            r"(?:cu the phai thuc hien|cu the phai|con phai quan ly|van dang quan ly)",
            q_ascii,
        ):
            return "source_only_unverified_agency_premise"

    # 6. Temporal conflict: claiming a delayed-commencement provision already applies in an earlier as_of year
    as_of_years = [int(m.group(1)) for d in ctx.as_of_dates for m in [re.search(r"\b(20\d{2})\b", d)] if m]
    if as_of_years:
        min_as_of_year = min(as_of_years)
        delayed_years = [
            int(y)
            for y in re.findall(r"(?:hieu luc|ap dung)\s+(?:thi hanh\s+)?tu\s+ngay\s+\d{1,2}/\d{1,2}/(20\d{2})", ev_ascii)
            if int(y) > min_as_of_year
        ]
        if delayed_years and re.search(rf"(?:da|dang)\s+ap\s+dung.{{0,45}}\b{min_as_of_year}\b", q_ascii):
            return "temporal_delayed_commencement_conflict"

    # 7. Partial-vs-full repeal conflation: evidence repeals only specific clauses/articles,
    #    never assert that the entire decree/law was repealed.
    has_partial_repeal = bool(re.search(r"bai bo\s+(?:mot phan|khoan|dieu|diem)", ev_ascii))
    has_full_repeal = bool(re.search(r"(?:bai bo toan bo|het hieu luc toan bo|thay the toan bo)", ev_ascii))
    if has_partial_repeal and not has_full_repeal:
        if re.search(
            r"(?:khi|sau khi)\s+(?:nghi dinh|luat|thong tu)\s+[\w/\-]+\s+bi\s+bai\s+bo\b"
            r"|(?:nghi dinh|luat|thong tu)\s+[\w/\-]+\s+bi\s+bai\s+bo\s+toan\s+bo\b",
            q_ascii,
        ):
            return "partial_repeal_overstated_as_full"

    return None


_PROCEDURAL_TOPICS: tuple[tuple[re.Pattern[str], tuple[str, ...]], ...] = (
    (re.compile(r"\b(khieu nai|khang cao|khang nghi|khoi kien)\b"), ("khieu nai", "khang cao", "khang nghi", "khoi kien")),
    (re.compile(r"\b(nop tien phat|nop phat|thanh toan).{0,25}(ngan hang|truc tuyen|thoi han)\b"), ("ngan hang", "truc tuyen", "thoi han nop", "kho bac")),
    (re.compile(r"\bthoi han\s+(?:thanh toan|nop(?:\s+tien)?\s+phat)\b"), ("thoi han nop", "thoi han thanh toan", "ngay ke tu")),
    (re.compile(r"\b(?:nop (?:tien )?phat|thanh toan tien phat|bien ban)\b"), ("nop phat", "nop tien phat", "bien ban")),
)


def _sanitize_or_reject_references(
    question: str,
    related_article: str,
    ctx: PreparedFollowupContext,
) -> tuple[bool, str]:
    """Ensure cited doc/article/clause references exist in delivered B6 evidence and directly support procedural asks."""
    # Check explicit article references in the question itself
    if ctx.allowed_articles:
        q_arts = _extract_article_refs(question)
        if q_arts and not q_arts.issubset(ctx.allowed_articles):
            return False, ""

    # Sanitize related_article: keep only if every cited doc/article/clause exists in delivered evidence
    clean_ref = (related_article or "").strip()[:100]
    if clean_ref:
        ref_arts = _extract_article_refs(clean_ref)
        ref_docs = _extract_doc_numbers(clean_ref)
        ref_pairs = _extract_article_clause_pairs(clean_ref)
        if ref_arts and ctx.allowed_articles and not ref_arts.issubset(ctx.allowed_articles):
            clean_ref = ""
        if clean_ref and ref_docs and ctx.allowed_doc_numbers and not ref_docs.issubset(ctx.allowed_doc_numbers):
            clean_ref = ""
        if clean_ref and ref_pairs and ctx.allowed_article_clauses and not ref_pairs.issubset(ctx.allowed_article_clauses):
            clean_ref = ""
        if clean_ref and ctx.has_admission:
            stated = addresses(clean_ref)
            if not re.fullmatch(
                r"điều\s+\d+[a-zđ]?(?:\s*,?\s*khoản\s+\d+)?(?:\s*,?\s*điểm\s+[a-zđ])?",
                clean_ref, re.I,
            ) or not stated or any(not any(
                all(wanted is None or wanted == actual for wanted, actual in zip(ref, source))
                for source in ctx.admitted_addresses
            ) for ref in stated):
                clean_ref = ""
        # Do not attach a fine/substantive article to procedural questions (appeal/payment/deadline)
        # unless that cited article's delivered text actually mentions the procedure.
        if clean_ref and ref_arts and ctx.article_corpus_ascii:
            q_ascii = _strip_accents(question.lower())
            cited_text = "\n".join(ctx.article_corpus_ascii.get(a, "") for a in ref_arts)
            if cited_text.strip():
                for q_pat, support_terms in _PROCEDURAL_TOPICS:
                    if q_pat.search(q_ascii) and not any(t in cited_text for t in support_terms):
                        clean_ref = ""
                        break
    return True, clean_ref


def _strip_bot_offer_wrapper(question: str) -> str:
    """Convert accidental bot-offer phrasing ('Bạn có muốn biết X?') into user-perspective ('X?')."""
    q = (question or "").strip()
    m = _BOT_OFFER_PREFIX_RE.match(q)
    if not m:
        return q
    rest = q[m.end() :].strip()
    if len(rest) < 12:
        return q
    # Drop leading 'liệu ' if left dangling after stripping 'Bạn muốn biết '
    rest = re.sub(r"^liệu\s+", "", rest, flags=re.I).strip()
    if not rest:
        return q
    rest = rest[0].upper() + rest[1:]
    if not rest.endswith("?"):
        rest = rest.rstrip(".! ") + "?"
    return rest


def _normalize_interaction_mode(
    question: str,
    kind: str,
    interaction_mode: str,
    prefill_template: str,
    ctx: PreparedFollowupContext | None = None,
) -> tuple[str, str, str, str]:
    """Separate user-perspective 'send' questions from fact-gathering 'prefill' clarifications."""
    k = kind if kind in ALLOWED_KINDS else "exploration"
    mode = interaction_mode if interaction_mode in {"send", "prefill"} else "send"
    tpl = (prefill_template or "").strip()[:220]

    # Strip accidental bot-offer wrappers ("Bạn có muốn biết...") before mode classification
    clean_q = _strip_bot_offer_wrapper(question)
    q_low = _normalize_text(clean_q)

    asks_user_facts = _is_fact_request(q_low, _fact_ids(q_low))
    has_blocking = bool(ctx and (ctx.blocking_facts or ctx.clarification_request))
    has_real_prefill_slot = "..." in tpl and not tpl.startswith("Bổ sung thông tin (")

    if asks_user_facts or (has_blocking and (k == "clarification" or mode == "prefill")) or (
        k == "clarification" and mode == "prefill" and has_real_prefill_slot
    ):
        k = "clarification"
        mode = "prefill"
        if not tpl:
            base = clean_q.rstrip("?.! ").strip()
            tpl = f"Bổ sung thông tin ({base}): ..."
    else:
        if k == "clarification":
            k = "exploration"
        mode = "send"
        tpl = ""
    return clean_q, k, mode, tpl


def validate_followup_candidates(
    followups: list[dict[str, Any]],
    ctx: PreparedFollowupContext,
    *,
    rejected_log: list[dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """B8.3 — Deterministic validation and deduplication of candidate follow-ups."""
    valid: list[dict[str, Any]] = []
    seen_norms: set[str] = set()
    seen_tokens: list[set[str]] = []

    orig_norm = _normalize_text(ctx.question)
    resolved_norm = _normalize_text(ctx.resolved_query)
    orig_tokens = _content_tokens(ctx.question)
    resolved_tokens = _content_tokens(ctx.resolved_query)
    hist_norms = {_normalize_text(h) for h in ctx.recent_user_questions}
    hist_tokens = [_content_tokens(h) for h in ctx.recent_user_questions]

    def _reject(q_text: str, reason: str) -> None:
        if rejected_log is not None:
            rejected_log.append({"question": q_text[:100], "reason": reason})

    for fu in followups:
        if not isinstance(fu, dict):
            continue
        raw_q = str(fu.get("question") or "").strip()
        if any(p.match(raw_q) for p in _EMPTY_PATTERNS) or len(raw_q) < 8:
            _reject(raw_q, "empty_or_too_short")
            continue

        q, kind, mode, tpl = _normalize_interaction_mode(
            raw_q,
            str(fu.get("kind") or "").strip().lower(),
            str(fu.get("interaction_mode") or "").strip().lower(),
            str(fu.get("prefill_template") or ""),
            ctx=ctx,
        )
        norm = _normalize_text(q)
        q_toks = _content_tokens(q)

        # Duplicate with original question or resolved query
        if (
            norm in {orig_norm, resolved_norm}
            or _jaccard(q_toks, orig_tokens) >= 0.72
            or _jaccard(q_toks, resolved_tokens) >= 0.72
        ):
            _reject(q, "duplicate_original_question")
            continue

        # Duplicate with recent user turns
        if norm in hist_norms or any(_jaccard(q_toks, ht) >= 0.75 for ht in hist_tokens):
            _reject(q, "duplicate_recent_history")
            continue

        # Exact or near-duplicate within candidate list
        if norm in seen_norms or any(_jaccard(q_toks, st) >= 0.80 for st in seen_tokens):
            _reject(q, "duplicate_candidate")
            continue

        context_issue = _context_issue(q, kind, tpl, ctx)
        if context_issue:
            _reject(q, context_issue)
            continue

        # Unsafe premise / ungrounded sanction / temporal conflict
        premise_issue = _has_unsafe_premise(q, ctx)
        if premise_issue:
            _reject(q, premise_issue)
            continue

        # Reference check (question + related_article)
        ref_ok, clean_ref = _sanitize_or_reject_references(
            q, str(fu.get("related_article") or ""), ctx
        )
        if not ref_ok:
            _reject(q, "invalid_article_reference")
            continue
        if kind == "clarification" or (ctx.has_admission and _NEW_SCENARIO.search(_strip_accents(norm))):
            clean_ref = ""

        seen_norms.add(norm)
        seen_tokens.append(q_toks)
        valid.append({
            "question": q,
            "rationale": str(fu.get("rationale") or "").strip()[:200],
            "related_article": clean_ref,
            "kind": kind,
            "interaction_mode": mode,
            **({"prefill_template": tpl} if tpl else {}),
        })

    return valid


# Back-compat helper retained for any existing unit test importing it directly.
def _validate_and_dedupe(
    followups: list[dict[str, Any]],
    *,
    num: int = DEFAULT_NUM_FOLLOWUPS,
    original_question: str = "",
) -> list[dict[str, Any]]:
    ctx = PreparedFollowupContext(
        question=original_question,
        resolved_query=original_question,
        intent="",
        answer_digest="",
        evidence_text="",
        evidence_count=0,
    )
    out = validate_followup_candidates(followups, ctx)
    return out[:num]


# ============================================================
# B8.4 — HEURISTIC RANKING & DIVERSITY SELECTION
# ============================================================
def _compute_heuristic_score(candidate: dict[str, Any], ctx: PreparedFollowupContext) -> float:
    """Heuristic ranking score (0.0-1.0) — NOT a calibrated legal correctness probability.

    Priority weights:
      1. Blocking missing facts alignment (+0.30)
      2. Grounded related_article in delivered evidence (+0.20)
      3. Relevance to current query/evidence concepts (+0.15)
      4. Actionable specificity / novelty (+0.10, -0.25 for generic filler hints)
    """
    score = 0.35
    q = candidate["question"]
    q_low = q.lower()
    kind = candidate.get("kind", "exploration")

    if (ctx.blocking_facts or ctx.clarification_request) and kind == "clarification":
        score += 0.30
    elif kind in {"conditional", "temporal"}:
        score += 0.12

    if candidate.get("related_article"):
        score += 0.20
    q_toks = _content_tokens(q)
    ev_toks = _content_tokens(" ".join(ctx.evidence_meta)) | _content_tokens(ctx.resolved_query)
    if q_toks and ev_toks and len(q_toks & ev_toks) >= 2:
        score += 0.15
    elif q_toks and ev_toks and len(q_toks & ev_toks) >= 1:
        score += 0.08

    if len(q) >= 20:
        score += 0.05
    if any(hint in q_low for hint in _LOW_QUALITY_HINTS):
        score -= 0.25

    return max(0.0, min(1.0, round(score, 2)))


def _compute_confidence(
    question: str,
    rationale: str,
    evidence_titles: list[str],
) -> float:
    """Back-compat wrapper for legacy heuristic confidence helper."""
    score = 0.50
    q_low = (question or "").lower()
    if rationale and re.search(r"[Đđ]iều\s+\d+|[Kk]hoản\s+\d+", rationale):
        score += 0.20
    q_toks = _content_tokens(question)
    ev_toks = _content_tokens(" ".join(evidence_titles or []))
    if q_toks and ev_toks and (q_toks & ev_toks):
        score += 0.10
    if any(hint in q_low for hint in _LOW_QUALITY_HINTS) or "có thể" in q_low:
        score -= 0.15
    return max(0.0, min(1.0, round(score, 2)))


def rank_and_select_followups(
    candidates: list[dict[str, Any]],
    ctx: PreparedFollowupContext,
    *,
    num: int = DEFAULT_NUM_FOLLOWUPS,
) -> list[dict[str, Any]]:
    """B8.4 — Greedy priority + diversity selection up to `num` (0..num, no generic filler)."""
    if not candidates:
        return []

    scored: list[tuple[float, dict[str, Any]]] = []
    for cand in candidates:
        c = dict(cand)
        c["confidence"] = _compute_heuristic_score(c, ctx)
        scored.append((c["confidence"], c))

    selected: list[dict[str, Any]] = []
    used_kinds: set[str] = set()
    used_refs: set[str] = set()
    pool = list(scored)

    while pool and len(selected) < num:
        best_idx = 0
        best_val = -1.0
        for i, (base_score, item) in enumerate(pool):
            val = base_score
            # Diversity bonus for distinct category and distinct article reference
            if item.get("kind") and item["kind"] not in used_kinds:
                val += 0.08
            ref = item.get("related_article") or ""
            if ref and ref not in used_refs:
                val += 0.05
            # Blocking missing facts strictly take slot #1 when present
            if not selected and (ctx.blocking_facts or ctx.clarification_request) and item.get("kind") == "clarification":
                val += 0.25
            if val > best_val:
                best_val = val
                best_idx = i
        _, chosen = pool.pop(best_idx)
        selected.append(chosen)
        if chosen.get("kind"):
            used_kinds.add(chosen["kind"])
        if chosen.get("related_article"):
            used_refs.add(chosen["related_article"])

    return selected


# ============================================================
# DETERMINISTIC CLARIFICATION FALLBACK (ONLY FOR RELIABLE BLOCKING FACTS)
# ============================================================
_BLOCKING_FACT_LABELS: dict[str, str] = {
    "document_scope": "văn bản hoặc mốc thời gian áp dụng",
    "incident_date": "ngày xảy ra sự việc",
    "as_of_date": "mốc thời điểm áp dụng",
    "permit_issue_date": "ngày cấp giấy phép",
    "vehicle_type": "loại phương tiện",
    "recording_date": "ngày ghi hình/thu thập dữ liệu",
    "submission_date": "ngày gửi hoặc tiếp nhận hồ sơ",
    "remaining_validity": "thời hạn còn lại của giấy phép",
}


def _humanize_fact_label(raw: str) -> str:
    key = (raw or "").strip()
    if key.lower() in _BLOCKING_FACT_LABELS:
        return _BLOCKING_FACT_LABELS[key.lower()]
    if key.lower() in FACT_LABELS:
        return FACT_LABELS[key.lower()]
    if "_" in key and re.fullmatch(r"[a-z0-9_]+", key):
        return key.replace("_", " ")
    return key


def _deterministic_clarification_fallback(
    ctx: PreparedFollowupContext,
    *,
    num: int,
) -> list[dict[str, Any]]:
    """Only emit grounded prefill clarification when structured blocking_facts exist; never generic filler."""
    askable = sorted(_askable_facts(ctx))
    if not askable:
        return []
    facts_str = ", ".join(_humanize_fact_label(fact) for fact in askable[:3])
    return [{
        "question": f"Bổ sung dữ kiện còn thiếu ({facts_str})",
        "rationale": "Cần thêm tình tiết quyết định để áp dụng đúng quy định",
        "related_article": "",
        "kind": "clarification",
        "interaction_mode": "prefill",
        "prefill_template": f"Tôi bổ sung thông tin ({facts_str}): ...",
        "confidence": 0.65,
    }][:num]


def _classify_error_code(exc: Exception) -> str:
    msg = str(exc).lower()
    if any(kw in msg for kw in ("rate", "limit", "429", "quota", "tpm", "tpd")):
        return "rate_limited"
    if any(kw in msg for kw in ("timeout", "timed out", "504", "deadline")):
        return "timeout"
    if any(kw in msg for kw in ("auth", "api key", "401", "unauthorized")):
        return "auth_error"
    return f"provider_error:{type(exc).__name__}"


def _classify_followup_error(exc: Exception) -> str:
    """Back-compat error classifier returning user-friendly message."""
    code = _classify_error_code(exc)
    if code == "rate_limited":
        return "Hệ thống đang bận, vui lòng thử lại sau 30 giây."
    if code == "timeout":
        return "Yêu cầu mất thời gian xử lý quá lâu. Vui lòng thử lại."
    if code == "auth_error":
        return "Hệ thống gặp sự cố xác thực. Vui lòng thử lại sau."
    return FOLLOWUP_TIMEOUT_MSG


# ============================================================
# MAIN STEP
# ============================================================
def step_generate_followups(
    llm: Any,
    question: str,
    answer: str,
    legal_context: "LegalContext | None" = None,
    verification: "VerificationResult | None" = None,
    *,
    num: int = DEFAULT_NUM_FOLLOWUPS,
    force: bool = False,
    history: list[dict[str, str]] | None = None,
    cleaned: dict[str, Any] | None = None,
    debug_out: dict[str, Any] | None = None,
    context_budget: int = FOLLOWUP_CONTEXT_CHAR_BUDGET,
    answer_budget: int = FOLLOWUP_ANSWER_CHAR_BUDGET,
) -> list[dict[str, Any]]:
    """
    B8: Sinh 0..`num` mục follow-up theo 4 tầng (Context Prep -> Gen -> Validate -> Rank).

    Backward-compatible with all existing callers; new params are optional keyword args.
    """
    num = max(1, min(num, MAX_NUM_FOLLOWUPS))
    meta: dict[str, Any] = {
        "status": "init",
        "reason": "",
        "llm_called": False,
        "fallback_used": None,
        "candidates_parsed": 0,
        "candidates_rejected": 0,
        "selected_count": 0,
        "score_semantics": "heuristic_ranking_not_calibrated_probability",
    }

    def _finish(result: list[dict[str, Any]], status: str, reason: str = "") -> list[dict[str, Any]]:
        meta["status"] = status
        meta["reason"] = reason
        meta["selected_count"] = len(result)
        if isinstance(debug_out, dict):
            debug_out.update(meta)
        return result

    # ── B7 Compatibility Gate ─────────────────────────────────────────
    allowed_statuses = {
        VerificationStatus.PASS,
        VerificationStatus.DISABLED,
        VerificationStatus.SKIPPED,
    }
    if verification is not None and not force:
        if verification.status not in allowed_statuses:
            log.info(
                "[B8] Skipped: verification status=%s (not PASS/DISABLED/SKIPPED)",
                verification.status.value,
            )
            return _finish([], "skipped", f"verification_{verification.status.value}")

    # If B7 withheld/replaced the answer deterministically, skip B8 even if force=False
    if legal_context is not None and not force:
        receipt = (legal_context.stats or {}).get("b6_admission") or {}
        if isinstance(receipt, dict) and receipt.get("withheld_by_verification"):
            log.info("[B8] Skipped: answer withheld by B7 verification")
            return _finish([], "skipped", "answer_withheld_by_verification")

    if not (question or "").strip() or not (answer or "").strip():
        log.info("[B8] Skipped: empty question or answer")
        return _finish([], "skipped", "empty_question_or_answer")
    if (legal_context is not None and legal_context.stats.get("answer_strategy") == "clarification_only"
            or (cleaned or {}).get("request_scope") == "out_of_scope"):
        return _finish([], "skipped", "no_followups_for_answer_strategy")

    # ── B8.1 Context Preparation ──────────────────────────────────────
    ctx = prepare_followup_context(
        question=question,
        answer=answer,
        legal_context=legal_context,
        verification=verification,
        history=history,
        cleaned=cleaned,
        context_budget=context_budget,
        answer_budget=answer_budget,
    )
    meta["evidence_included"] = ctx.evidence_count
    meta["prompt_evidence_chars"] = len(ctx.evidence_text)
    meta["prompt_answer_chars"] = len(ctx.answer_digest)

    if ctx.skipped_reason:
        log.info("[B8] Skipped: %s", ctx.skipped_reason)
        return _finish([], "skipped", ctx.skipped_reason)

    if llm is None:
        log.warning("[B8] LLM not initialized; returning fallback/[]")
        fb = _deterministic_clarification_fallback(ctx, num=num)
        if fb:
            meta["fallback_used"] = "deterministic_clarification"
        return _finish(fb, "fallback" if fb else "skipped", "llm_not_initialized")

    # ── B8.2 Single-Call Candidate Generation ─────────────────────────
    user_prompt = _build_user_prompt(ctx, num=num)
    start = time.monotonic()
    try:
        meta["llm_called"] = True
        resp = llm.invoke([
            SystemMessage(content=SYSTEM_FOLLOWUP_GENERATION),
            HumanMessage(content=user_prompt),
        ])
        elapsed = time.monotonic() - start
        meta["latency_ms"] = round(elapsed * 1000)
        content = getattr(resp, "content", "") or ""
        if not content.strip():
            log.warning("[B8] LLM returned empty content (elapsed=%.2fs)", elapsed)
            fb = _deterministic_clarification_fallback(ctx, num=num)
            if fb:
                meta["fallback_used"] = "deterministic_clarification"
            return _finish(fb, "fallback" if fb else "empty", "empty_llm_response")

        parsed = _parse_followup_json(content)
        if parsed is None:
            log.warning(
                "[B8] Failed to parse JSON from LLM (elapsed=%.2fs): %.160s",
                elapsed,
                content,
            )
            fb = _deterministic_clarification_fallback(ctx, num=num)
            if fb:
                meta["fallback_used"] = "deterministic_clarification"
            return _finish(fb, "fallback" if fb else "error", "malformed_json")

        meta["candidates_parsed"] = len(parsed)

        # ── B8.3 Deterministic Validation ─────────────────────────────
        rejected_log: list[dict[str, str]] = []
        validated = validate_followup_candidates(parsed, ctx, rejected_log=rejected_log)
        meta["candidates_rejected"] = len(rejected_log)
        if rejected_log:
            meta["rejected_reasons"] = [r["reason"] for r in rejected_log[:6]]

        # ── B8.4 Ranking & Diversity Selection ────────────────────────
        selected = rank_and_select_followups(validated, ctx, num=num)

        log.info(
            "[B8] Generated %d/%d follow-ups (parsed=%d, rejected=%d, elapsed=%.2fs)",
            len(selected),
            num,
            len(parsed),
            len(rejected_log),
            elapsed,
        )
        return _finish(selected, "ok", "generated")

    except LLMRateLimited:
        return _finish([], "error", "rate_limited")
    except Exception as exc:
        elapsed = time.monotonic() - start
        err_code = _classify_error_code(exc)
        meta["latency_ms"] = round(elapsed * 1000)
        log.warning(
            "[B8] LLM call failed after %.2fs (%s)",
            elapsed,
            err_code,
        )
        fb = _deterministic_clarification_fallback(ctx, num=num)
        if fb:
            meta["fallback_used"] = "deterministic_clarification"
        return _finish(fb, "fallback" if fb else "error", err_code)
