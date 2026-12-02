"""
B4 - Hybrid Retrieval (v3 — status filter + expansion + cleaner integration).

Cải tiến so với v2:
  P0: 1 round-trip Neo4j duy nhất (UNWIND) thay vì N round-trips.
  P1: Soft intent filter — boost score thay vì hard filter (giữ recall).
  P1: Reranker hook — optional cross-encoder sẵn sàng bật.
  P1: Pinecone metadata filter đẩy xuống DB (giảm token cost).

  --- Đợt sửa mới (B2/B4) ---
  P2: Status filter — loại Document hết hiệu lực khi policy yêu cầu require_active.
  P2: Context expansion — mở rộng anchor theo policy (siblings/parent/neighbors).
  P2: Mỗi evidence block có thêm: is_active, effective_from/to, expansion_kind,
      expanded_from (cho B5 wrap vào LegalContext).

Luồng:
  1. B4a. Vector search trên Pinecone (với metadata filter sớm).
  2. B4b. Soft intent boost: cộng thêm score cho match đúng document_type.
  3. B4c. Neo4j batch enrich (UNWIND): 1 query duy nhất cho tất cả match.
  4. B4d. Status filter (MỚI): drop inactive nếu policy yêu cầu.
  5. B4e. Rerank (optional): nếu có reranker model, rerank lại top_k.
  6. B4f. Context expansion (MỚI): mở rộng anchor theo policy (siblings/parent).
  7. Trả về list Hit đã được enrich + expand.
"""
from __future__ import annotations

import re
from hashlib import sha256
from types import SimpleNamespace
from typing import Any

from app.core.config import PINECONE_NAMESPACE, PINECONE_TOP_K, RERANKER_ENABLED, RERANKER_TOP_N, log
from app.rag.context import (
    MAX_ARTICLE_TEXT_CHARS,
    NEO4J_CONTEXT_BATCH_QUERY,
    build_citation,
    build_llm_context,
    collect_amendments,
)
from app.rag.steps.expansion import expand_all
from app.rag.steps.lexical import lexical_score_map, lexical_search
from app.rag.evidence_integrity import legal_content, legal_segments
from app.rag.steps.source_lookup import (
    _commencement_rows, allow_status, asks_current_applicability, documentary_rows,
    focused_evidence, historical_amendment_comparison, mark_source_only, source_reading,
)
from app.rag.steps.scope import normalize_query_scope, resolve_scope
from app.rag.steps.amendment_lookup import amendment_evidence
from app.rag.steps.source_lookup import temporal_position
from app.rag.steps.lexical import article_vehicle_group, canonical_phrases, query_tokens, vehicle_group, vehicle_issue_branches
from app.rag.steps.vehicle_scope import normalise_vehicle_scope, scope_matches_group


# ============================================================
# LEXICAL CHANNEL CONFIG (B4b2)
# ============================================================
# Trọng số cộng thêm cho block trùng với kết quả lexical (thang 0..1).
# 0.15 = nhẹ nhàng: chỉ đẩy các block ĐÚNG điểm lên, không lật thứ tự
# hoàn toàn (giữ ưu tiên semantic của vector search).
LEXICAL_BOOST_WEIGHT = 0.15

# Số Clause tối đa lấy từ kênh lexical.
LEXICAL_LIMIT = 40


def vehicle_issue_anchors(query, blocks):
    """Reserve the article that regulates the vehicle the question is about.

    TASK07G4O A1: the vehicle match used to be a substring test against the
    article title ("ô tô" in "...người điều khiển xe ô tô..."). That is
    replaced by the shared subject resolver, so the query side ("oto") and
    the article side ("người điều khiển xe ô tô") are compared as vehicle
    CLASSES, not as raw strings.
    """
    selected = []
    for _, vehicle, phrases in vehicle_issue_branches(query):
        options = []
        for block in blocks:
            if block.get("text_source") != "neo4j":
                continue
            title = block.get("article_title") or ""
            article_group = article_vehicle_group(title)
            if article_group:
                if article_group != vehicle:
                    continue
            elif vehicle not in title.casefold():
                continue
            for point in block.get("clause_points") or []:
                text = (point.get("text") or "").casefold()
                matches = [len(phrase) for phrase in phrases if phrase in text]
                if matches:
                    options.append((max(matches), -len(text), block))
        if options:
            best = max(options, key=lambda item: item[:2])[2]
            if best not in selected:
                selected.append(best)
    return selected


_ACCIDENT_CONSEQUENCE = re.compile(r"\b(?:(không|chưa)\s+(?:hề\s+)?)?(?:gây(?: ra)?|dẫn đến)\s+tai nạn\b")
_NONCOMPLIANCE_PREFIX = re.compile(
    r"^không\s+(?:chấp hành|tuân thủ)\s+(?:(?:hiệu lệnh|quy định)\s+(?:của|về)\s+)?"
)
_CONDUCT_VERBS = r"(?:chạy|chở|đi|chuyển|dừng|đỗ|vượt)"


# TASK07G4O A1: a point may start with the SUBJECT of the rule before the
# operative phrase, e.g. "Điều khiển xe chạy quá tốc độ quy định từ 10 km/h
# đến 20 km/h". The old matcher anchored the phrase at offset 0 and the
# non-compliance prefix only, so this legitimate point never matched and
# the single-vehicle anchor could never be reserved.
_CONDUCT_SUBJECT_PREFIX = re.compile(
    r"^(?:điều khiển\s+(?:xe|phương tiện|mô tô|ô tô)\s+|"
    r"điều khiển\s+xe\s+chạy\s+|"
    r"người điều khiển\s+(?:xe|mô tô|ô tô)\s+)",
    re.IGNORECASE,
)


def _direct_conduct_matches(body, phrase):
    """True when the point states the conduct named by `phrase`.

    The phrase may be preceded by the subject of the rule ("Điều khiển xe
    chạy quá tốc độ ...") or by a non-compliance negation ("không chấp
    hành ..."), which is how the corpus phrases its points.
    """
    if re.match(rf"^(?:không|{_CONDUCT_VERBS})\b", phrase):
        return bool(re.search(r"(?<![a-zA-ZÀ-ỹà-ỹ])" + re.escape(phrase) + r"\b", body))
    # A topic phrase is evidence only when it is the object of the operative rule.
    prefix = _NONCOMPLIANCE_PREFIX.match(body)
    if prefix and re.compile(re.escape(phrase) + r"\b").match(body, prefix.end()):
        return True
    # The rule subject may precede the conduct inside the same point.
    subject = _CONDUCT_SUBJECT_PREFIX.match(body)
    if subject and re.compile(re.escape(phrase) + r"\b").match(body, subject.end()):
        return True
    return False


def _vehicle_scope_of(cleaned: dict[str, Any], query_text: str) -> dict[str, Any]:
    """The vehicle scope of the question, from B2 when available.

    TASK07G4O A1: B2 already derives the scope (and inherits it from the
    conversation). B4 reuses it so the two steps can never disagree about
    which vehicle the question is about.
    """
    scope = cleaned.get("vehicle_scope")
    if isinstance(scope, dict) and scope.get("status") in ("absent", "single", "multi"):
        return scope
    derived = normalise_vehicle_scope(query_text or "")
    if derived.get("status") in ("single", "multi"):
        return derived
    return {"status": "absent", "groups": [], "branches": [],
            "penalty_groups": [], "mentions": [], "canonical_forms": []}


def _scope_mismatch(block: dict[str, Any], scope: dict[str, Any]) -> bool:
    """True when a candidate clearly regulates a DIFFERENT vehicle class.

    The article subject line is the authority. A candidate whose subject is
    unknown is NOT a mismatch: it stays available, because a generic clause
    (procedure, definitions, applicability) applies to every vehicle.

    TASK07G4O A1: this is what stops the specialised-vehicle penalty table
    from answering a question about a car.
    """
    if not scope or scope.get("status") not in ("single", "multi"):
        return False
    title = block.get("article_title") or ""
    if not title:
        return False
    group = article_vehicle_group(title)
    if not group:
        return False
    return not scope_matches_group(scope, group)


def _apply_vehicle_scope(
    results: list[dict[str, Any]],
    scope: dict[str, Any],
    trace: dict[str, Any],
) -> list[dict[str, Any]]:
    """Demote (never silently drop) candidates about a different vehicle.

    The candidate is NOT deleted: the legal answer may legitimately cite a
    general clause. It is moved behind the on-scope candidates so B5 can
    still see it, and the reason is recorded in the trace.

    A MULTI-vehicle question keeps every branch: only candidates whose
    subject matches NONE of the question's vehicles are demoted.
    """
    if not results or not scope or scope.get("status") not in ("single", "multi"):
        return results
    allowed = set(scope.get("groups") or [])
    if not allowed:
        return results

    on_scope: list[dict[str, Any]] = []
    off_scope: list[dict[str, Any]] = []
    for block in results:
        if _scope_mismatch(block, scope):
            off_scope.append(block)
        else:
            on_scope.append(block)

    if off_scope:
        trace["vehicle_scope_filter"] = {
            "scope_groups": sorted(allowed),
            "demoted_count": len(off_scope),
            "demoted_ids": [
                b["pinecone_meta"].get("clause_id") or b["pinecone_meta"].get("article_id")
                for b in off_scope
            ],
            "reason": "DIFFERENT_VEHICLE_SUBJECT",
        }
    if not on_scope:
        # Nothing on-scope: keep every candidate (the corpus may not hold
        # an article for the named vehicle). Demoting everything would empty
        # the context and produce an unhelpful refusal.
        return results

    # TASK07G4O A1: when the corpus DOES hold an article for the named
    # vehicle, the candidates about a DIFFERENT vehicle class are removed
    # from the admitted set.
    #
    # They were previously only moved to the END of the list, which did not
    # remove them: with a small candidate pool they still occupied a `top_k`
    # slot and B5 admitted BOTH penalty tables. The answer then quoted the
    # specialised-vehicle fine for a car question.
    #
    # They are removed here, not silently: the count and the ids are
    # recorded in the trace, and the corpus authority for the decision is
    # the ARTICLE SUBJECT LINE (see `article_vehicle_group`).
    #
    # A candidate whose subject class is UNKNOWN is never removed: a
    # general clause (procedure, definition, applicability) applies to every
    # vehicle and `_scope_mismatch` already returns False for it.
    return on_scope


def _single_vehicle_anchor(query, blocks):
    """Reserve a fine clause only for an unambiguous, graph-attested act and vehicle."""
    branches = vehicle_issue_branches(query, require_multiple=False)
    if len(branches) != 1:
        return None
    branch, vehicle, phrases = branches[0]
    if re.search(rf"\b(?:không|chưa)\s+(?:hề\s+)?{_CONDUCT_VERBS}\b", branch):
        return None
    group = vehicle_group(vehicle)
    phrases = [p for p in phrases if len(p.split()) >= 3]
    query = query.casefold()
    accident = {m[1] is None for m in _ACCIDENT_CONSEQUENCE.finditer(query)}
    if not phrases or len(accident) > 1 or ("tai nạn" in query and not accident):
        return None
    options = []
    for block in blocks:
        if (block.get("text_source") != "neo4j" or block.get("verification_state") != "active"
                or block.get("type") != "clause" or article_vehicle_group(block.get("article_title") or "") != group):
            continue
        clause = (block.get("clause_text") or "").casefold().strip()
        if not re.match(r"^phạt tiền\s+(?:từ\s+)?\d", clause):
            continue
        bodies = [(p.get("text") or "").casefold().strip() for p in block.get("clause_points") or []] or [clause]
        for body in filter(None, bodies):
            aggravated = any(m[1] is None for m in _ACCIDENT_CONSEQUENCE.finditer(clause + "\n" + body))
            if aggravated != (True in accident):
                continue
            if any(_direct_conduct_matches(body, phrase) for phrase in phrases):
                options.append(block)
                break
    if len(options) > 1 and "chạy quá tốc độ quy định" in phrases:
        from app.rag.granular import _inside_band

        options = [block for block in options if any(
            _direct_conduct_matches((p.get("text") or "").casefold(), "chạy quá tốc độ quy định")
            and _inside_band(branch, p["text"]) for p in block.get("clause_points") or []
        )]
    return options[0] if len(options) == 1 else None


def _operative_phrases(query):
    direct_phrases = set(canonical_phrases(query, require_action=True))
    return [
        phrase for phrase in canonical_phrases(query)
        if len(phrase.split()) >= 3
        and (phrase in direct_phrases or re.match(rf"^(?:không|{_CONDUCT_VERBS})\b", phrase))
    ]


def _direct_legal_clauses(query, cleaned, scope, blocks):
    """Prefer graph-checked operative matches over incidental vector matches."""
    topic = cleaned.get("retrieval_topic") or ""
    acts = _operative_phrases(query)
    if not topic and (not acts or cleaned.get("intent") != "penalty_lookup"):
        return []
    from app.rag.granular import _inside_band

    quantity = cleaned.get("retrieval_measurement") or (query if not topic else "")
    candidates = []
    for block in blocks:
        if (block.get("text_source") != "neo4j" or block.get("verification_state") != "active"
                or block.get("type") != "clause" or (block.get("applicability") or {}).get("conclusion_allowed") is False):
            continue
        article_group = article_vehicle_group(block.get("article_title") or "")
        if scope.get("status") == "single" and (not article_group or not scope_matches_group(scope, article_group)):
            continue
        passages = [segment["text"].casefold().strip() for segment in legal_segments(block)
                    if segment["kind"] in ("Clause", "Point") and segment["node_id"]]
        matches = [p for p in passages if (topic and topic.casefold() in p)
                   or any(_direct_conduct_matches(p, act) for act in acts)]
        if matches:
            candidates.append((any(_inside_band(quantity, p) for p in matches), block))
    candidates.sort(key=lambda item: not item[0])
    return [block for _, block in candidates]


def _doc_type_filter(policy: dict[str, Any]) -> list[str] | None:
    """Lấy document_type filter từ policy (để kênh lexical không lọc nhầm)."""
    filters = policy.get("filters") or {}
    doc_type = filters.get("document_type")
    if not doc_type:
        return None
    return [str(doc_type)]


# ============================================================
# INTENT BOOST (P1 - soft filter)
# ============================================================
_INTENT_BOOST = {
    "penalty_lookup": {"nghị định": 0.08, "nghi dinh": 0.08},
    "rule_lookup": {"luật": 0.08, "luat": 0.08},
    "procedure_lookup": {"luật": 0.04, "luật": 0.04},  # thủ tục thường nằm ở Luật
}


def _soft_intent_boost(intent: str, meta: dict[str, Any], base_score: float) -> float:
    """Cộng thêm score nhỏ cho match đúng document_type theo intent."""
    boost_map = _INTENT_BOOST.get(intent)
    if not boost_map:
        return base_score
    doc_type = (meta.get("document_type") or "").lower()
    boost = boost_map.get(doc_type, 0.0)
    return base_score + boost


def _boost_by_document_type(
    intent: str,
    results: list[dict[str, Any]],
) -> None:
    """Boost score theo document_type lấy từ Neo4j (authoritative) — in-place.

    Vì sao cần bước này (ngoài _soft_intent_boost):
      - Pinecone metadata `document_type` có thể rỗng/"Văn bản" (fallback lúc
        import) → boost theo metadata không bao giờ kích hoạt.
      - Neo4j `d.type` là nguồn chuẩn (đã chuẩn hoá "Nghị định"/"Luật").
      - Boost chỉ là SOFT (giữ recall), nên áp sau khi đã enrich + đã lọc
        status → không làm mất kết quả đúng.
    """
    boost_map = _INTENT_BOOST.get(intent)
    if not boost_map or not results:
        return
    n_boosted = 0
    for b in results:
        doc_type = (b.get("law_document_type") or "").lower()
        boost = boost_map.get(doc_type, 0.0)
        if boost:
            b["score"] = float(b.get("score", 0.0) or 0.0) + boost
            b["boosted"] = True
            n_boosted += 1
    if n_boosted:
        results.sort(key=lambda x: float(x.get("score", 0.0) or 0.0), reverse=True)
        log.info(
            "Intent boost (doc_type from Neo4j): %d/%d blocks boosted for intent=%s",
            n_boosted,
            len(results),
            intent,
        )


# ============================================================
# RERANKER HOOK (P1)
# ============================================================
class _NoOpReranker:
    """Reranker giả khi không bật model — pass-through."""

    def rerank(self, query: str, blocks: list[dict[str, Any]], top_n: int) -> list[dict[str, Any]]:
        return blocks[:top_n]


def _build_reranker():
    """Factory: trả reranker thật nếu bật, else NoOp."""
    if not RERANKER_ENABLED:
        return _NoOpReranker()
    try:
        from sentence_transformers import CrossEncoder  # type: ignore

        log.info("Loading reranker model ...")
        model = CrossEncoder("BAAI/bge-reranker-v2-m3")
        return _CrossEncoderReranker(model)
    except Exception as exc:
        log.warning("Reranker load failed (%s) — dùng NoOp.", exc)
        return _NoOpReranker()


class _CrossEncoderReranker:
    """Cross-encoder reranker thật (dùng khi RERANKER_ENABLED=true)."""

    def __init__(self, model):
        self.model = model

    def rerank(self, query: str, blocks: list[dict[str, Any]], top_n: int) -> list[dict[str, Any]]:
        if not blocks:
            return []
        pairs = [(query, b.get("context_block", "")[:512]) for b in blocks]
        scores = self.model.predict(pairs)
        for b, s in zip(blocks, scores):
            b["rerank_score"] = float(s)
        blocks = sorted(blocks, key=lambda x: x.get("rerank_score", 0.0), reverse=True)
        return blocks[:top_n]


# ============================================================
# PINECONE METADATA FILTER (P1)
# ============================================================
def _build_pinecone_filter(intent: str, *, document_ids: list[str] | None = None,
                           metadata_filter: dict[str, Any] | None = None) -> dict[str, Any] | None:
    """
    Trả về filter expression cho Pinecone query (đẩy xuống DB).
    Hiện tại trả None — để soft-boost xử lý (giữ recall).
    """
    scope = {'document_id': {'$in': document_ids}} if document_ids is not None else None
    if metadata_filter and scope:
        return {'$and': [metadata_filter, scope]}
    return metadata_filter or scope


# ============================================================
# STATUS FILTER HELPER (MỚI)
# ============================================================
def _enrich_with_status(
    engine,
    blocks: list[dict[str, Any]],
) -> None:
    """Đánh dấu is_active/effective_from/to cho mỗi block (in-place).

    Dùng session riêng cho mỗi document_id (dedup trước để tránh query trùng).
    """
    seen_doc_ids: dict[str, dict[str, Any]] = {}
    for b in blocks:
        meta = b.get("pinecone_meta") or {}
        doc_id = meta.get("document_id") or b.get("law_document_id")
        if not doc_id or doc_id in seen_doc_ids:
            continue
        # Import ở runtime để tránh circular
        from app.rag.steps.expansion import check_document_status
        status_info = check_document_status(engine.neo_session, doc_id, _today_iso())
        seen_doc_ids[doc_id] = status_info

    for b in blocks:
        meta = b.get("pinecone_meta") or {}
        doc_id = meta.get("document_id") or b.get("law_document_id")
        if doc_id and doc_id in seen_doc_ids:
            info = seen_doc_ids[doc_id]
            b["verification_state"] = info.get("verification_state", "unknown")
            b["status_reason"] = info.get("status_reason", "")
            b["is_active"] = info["is_active"]
            b["effective_from"] = info["effective_from"]
            b["effective_to"] = info["effective_to"]


def _today_iso() -> str:
    """Trả về ngày hiện tại UTC ISO. Hỗ trợ ENV `TODAY_OVERRIDE` (YYYY-MM-DD) cho test."""
    import os
    override = os.getenv("TODAY_OVERRIDE")
    if override:
        return override
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).strftime("%Y-%m-%d")


def indexed_leaf_matches(meta, graph):
    """Verify the indexed Document Service clause input before carrying its source hash."""
    if (meta.get("type") != "clause" or meta.get("metadata_truncated") is not False
            or graph.get("clause_points") != [] or meta.get("points_text")
            or not re.fullmatch(r"[0-9a-f]{64}", meta.get("source_json_sha256") or "")
            or not meta.get("source_artifact") or meta.get("raw_node_id") != graph.get("clause_id")):
        return False
    for key in ("document_id", "chapter_id", "article_id", "clause_id"):
        if not graph.get(key) or graph[key] != meta.get(key):
            return False
    body = graph.get("clause_text")
    if not body or body != meta.get("clause_text"):
        return False
    parts = []
    if graph.get("chapter_title"):
        parts.append(f"[Chương {graph['chapter_title']}]")
    parts.append(f"Điều {graph.get('article_number')}. {graph.get('article_title') or ''}")
    parts.append(f"Khoản {graph.get('clause_number')}: {body}")
    blob = "\n".join(parts)
    return blob == meta.get("text") and sha256(blob.encode()).hexdigest() == meta.get("embedding_text_sha256")


def _source_version_mismatch(meta: dict[str, Any], context: dict[str, Any]) -> bool:
    """Do not combine an indexed version with a different canonical graph."""
    return any(meta.get(key) and context.get(key) and meta[key] != context[key]
               for key in ('source_version', 'source_json_sha256'))


def _metadata_context(meta: dict[str, Any]) -> dict[str, Any]:
    """Use stored text as a labelled fallback when the graph row is missing."""
    return {
        "document_id": meta.get("document_id"),
        "document_type": meta.get("document_type"),
        "document_number": meta.get("document_number"),
        "document_title": meta.get("document_title"),
        "document_issuing_authority": meta.get("issuing_authority"),
        "document_date_enacted": meta.get("date_enacted"),
        "document_date_effective": meta.get("date_effective"),
        **{key: meta.get(key) for key in (
            "chapter_id", "chapter_number", "chapter_title",
            "article_id", "article_number", "article_title", "article_text",
            "clause_id", "clause_number", "clause_text",
        )},
    }


# ============================================================
# B4g. PRUNE — cắt phần không liên quan sau expansion
# ============================================================
# Vì sao cần bước này:
#   Sau expansion (siblings/parent/neighbors), mọi node mở rộng đều có
#   `score = 0.0` và đều được giữ lại → context phình lên 60-90k ký tự.
#   B6 phải tự cắt (MAX_CONTEXT_CHARS) → mất thông tin và tốn token.
#   Prune ở B4 giữ lại đúng phần liên quan câu hỏi trước khi đóng gói
#   context B5 → B6 nhận context gọn, đúng trọng tâm.
#
# Nguyên tắc (không dùng LLM):
#   1. ANCHOR (khớp trực tiếp câu hỏi) luôn được giữ.
#   2. Block mở rộng được chấm điểm theo độ khớp *có trọng số* với câu hỏi:
#      - Token hiếm trong corpus (IDF cao) được tính nhiều hơn.
#      - Token phổ biến ("phạt", "tiền", "đồng", "điều", "khoản") nằm trong
#        stopword ⇒ không làm mọi block đều "khớp".
#   3. Sắp xếp theo điểm, giữ tối đa PRUNE_MAX_EXPANDED block mở rộng tốt nhất
#      ⇒ context có trần, không phụ thuộc số khoản của Điều.
#   4. Block mở rộng không đạt ngưỡng → loại.
#
# Ngưỡng / trần:
#   PRUNE_MIN_RELEVANCE : điểm khớp tối thiểu để giữ 1 block mở rộng.
#   PRUNE_MAX_EXPANDED  : số block mở rộng tối đa được giữ lại.

# Điểm khớp = tổng IDF của các token khớp, chuẩn hoá theo số token khớp.
PRUNE_MIN_RELEVANCE = 0.10

# Trần số block mở rộng giữ lại (anchor không tính vào trần này).
PRUNE_MAX_EXPANDED = 8

# Stopword tiếng Việt — chỉ gồm TỪ CHỨC NĂNG (không mang nghĩa).
# Cố ý KHÔNG loại các từ nội dung dài ("người", "người đi bộ", "xe máy")
# vì đó chính là phần định danh của hành vi vi phạm.
_FUNCTION_WORDS = frozenset(
    """
    của là cho khi này đó thì và hoặc nhưng mà để ở tại từ theo về với
    các những một đã đang sẽ được bị do trên dưới ra vào nếu thì
    """.split()
)

# Token đặc biệt (viết tắt/ngữ pháp) bị bỏ qua khi so khớp.
_TOKEN_RE = r"[\wà-ỹ]+"

# Số từ liên tiếp tạo thành 1 phrase (n-gram) để so khớp cụm từ.
_MAX_NGRAM = 3


def _tokenize(text: str) -> set[str]:
    """Chuẩn hoá text thành set token: unigram + bigram + trigram.

    Vì sao cần n-gram:
        Câu hỏi "không nhường đường cho người đi bộ" — nếu chỉ so từng từ
        thì "người"/"đi"/"bộ" là từ rất phổ biến, xuất hiện ở mọi Điều ⇒
        mọi block đều "khớp" ⇒ không phân biệt được đâu là câu trả lời.
        Với bigram/trigram, cụm "người_đi_bộ" / "nhường_đường" có IDF cao
        ⇒ chỉ block chứa đúng hành vi mới được giữ lại.
    """
    import re as _re

    words = _re.findall(_TOKEN_RE, (text or "").lower())
    content = [w for w in words if len(w) > 1 and w not in _FUNCTION_WORDS]

    out: set[str] = set(content)
    for n in range(2, _MAX_NGRAM + 1):
        for i in range(len(content) - n + 1):
            out.add("_".join(content[i : i + n]))
    return out


def _block_relevance_tokens(block: dict[str, Any]) -> set[str]:
    """Token của 1 block (dùng để so khớp với câu hỏi)."""
    parts: list[str] = [
        block.get("article_title") or "",
        block.get("clause_text") or "",
        block.get("context_block") or "",
    ]
    for p in block.get("clause_points") or []:
        if isinstance(p, dict):
            parts.append(p.get("text") or "")
    tokens: set[str] = set()
    for p in parts:
        tokens |= _tokenize(p)
    return tokens


def prune_blocks(
    blocks: list[dict[str, Any]],
    query_text: str,
    *,
    keep_anchor_always: bool = True,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Cắt các block mở rộng không liên quan tới câu hỏi.

    Args:
        blocks:         list block từ B4 (anchor + expanded).
        query_text:     câu hỏi (đã clean/resolved) dùng làm tham chiếu.
        keep_anchor_always: luôn giữ block có expansion_kind == "anchor".

    Returns:
        (blocks_đã_lọc, stats) với stats = {
            "kept", "dropped", "anchor_kept", "expanded_kept", "expanded_dropped"
        }
    """
    stats = {
        "kept": 0,
        "dropped": 0,
        "anchor_kept": 0,
        "expanded_kept": 0,
        "expanded_dropped": 0,
        "dropped_ids": [],
        "drop_reasons": {},
    }
    if not blocks:
        return [], stats

    query_tokens = _tokenize(query_text)

    # Gom theo Điều để xét quan hệ cấu trúc giữa anchor và block mở rộng.
    def document_id(block):
        return block.get("law_document_id") or (block.get("pinecone_meta") or {}).get("document_id") or ""

    def article_key(block):
        meta = block.get("pinecone_meta") or {}
        return document_id(block), meta.get("article_id") or block.get("article_id") or block.get("article_number")

    def drop(block, reason):
        block_id = block.get("vector_id") or (block.get("pinecone_meta") or {}).get("clause_id")
        if block_id:
            stats["dropped_ids"].append(block_id)
            stats["drop_reasons"][block_id] = reason

    anchor_articles: set[tuple[str, str]] = set()
    referenced_clauses: set[tuple[str, str, str]] = set()
    import re

    for b in blocks:
        if b.get("expansion_kind") == "anchor":
            if b.get("article_number"):
                anchor_articles.add(article_key(b))
            # Only recognize explicit same-document references to available clauses.
            for clause, article in re.findall(
                r"khoản\s+(\d+\w*)\s+(?:của\s+)?Điều\s+(\d+\w*)\b(?!\s+(?:của\s+)?(?:Luật\b|(?:Nghị định|Thông tư)\s+(?:số\s+)?\d))",
                b.get("context_block") or "", re.IGNORECASE,
            ):
                referenced_clauses.add((document_id(b), article, clause))

    def is_referenced(block):
        return (document_id(block), str(block.get("article_number") or ""),
                str(block.get("clause_number") or "")) in referenced_clauses

    # Token của toàn bộ anchor (dùng để mở rộng "chủ đề" của câu hỏi).
    anchor_tokens: set[str] = set()
    for b in blocks:
        if b.get("expansion_kind") == "anchor":
            anchor_tokens |= _block_relevance_tokens(b)

    # ---- Tính IDF trên chính tập block đang xét ----
    # Nếu 1 token xuất hiện ở hầu hết các block ⇒ không phân biệt được ⇒
    # trọng số thấp. Token hiếm (VD "nhường", "mô tô") ⇒ trọng số cao.
    doc_freq: dict[str, int] = {}
    block_token_sets: list[set[str]] = []
    for b in blocks:
        toks = _block_relevance_tokens(b)
        block_token_sets.append(toks)
        for t in toks:
            doc_freq[t] = doc_freq.get(t, 0) + 1

    n_docs = max(1, len(blocks))
    import math

    def _idf(token: str) -> float:
        df = doc_freq.get(token, 0)
        return math.log(1.0 + n_docs / (1.0 + df))

    kept: list[dict[str, Any]] = []
    scored_expanded: list[tuple[float, int, dict[str, Any]]] = []

    for idx_b, b in enumerate(blocks):
        is_anchor = (
            b.get("expansion_kind") == "anchor"
            or bool(b.get("amendment_passages"))
            or bool(b.get("historical_commencement"))
            or bool(b.get("transitional_source"))
        )

        if is_anchor:
            if keep_anchor_always:
                kept.append(b)
                stats["anchor_kept"] += 1
            else:
                stats["dropped"] += 1
                drop(b, "anchor_disabled")
            continue

        # --- Block mở rộng: chấm điểm độ liên quan ---
        same_article = bool(
            b.get("article_number")
            and article_key(b) in anchor_articles
        )

        block_tokens = block_token_sets[idx_b]
        # Khớp trực tiếp với câu hỏi (mạnh nhất).
        query_overlap = query_tokens & block_tokens
        # Khớp với chủ đề của anchor (yếu hơn nhưng vẫn giữ được liên quan).
        anchor_overlap = (anchor_tokens & block_tokens) - query_overlap

        # Điểm khớp = tổng IDF (trọng số token hiếm cao hơn).
        relevance = sum(_idf(t) for t in query_overlap)
        relevance += 0.5 * sum(_idf(t) for t in anchor_overlap)
        # Normalize theo số token khớp để không lệ thuộc độ dài block.
        n_overlap = len(query_overlap) + len(anchor_overlap)
        if n_overlap:
            relevance /= math.sqrt(n_overlap)

        # Cùng Điều với anchor → sibling clause, chắc chắn liên quan về mặt
        # cấu trúc (cùng chủ đề xử phạt) ⇒ giữ với điểm ưu tiên.
        if same_article or is_referenced(b):
            relevance = max(relevance, PRUNE_MIN_RELEVANCE)

        if relevance >= PRUNE_MIN_RELEVANCE:
            b["prune_relevance"] = round(relevance, 4)
            scored_expanded.append((relevance, idx_b, b))
        else:
            stats["expanded_dropped"] += 1
            stats["dropped"] += 1
            drop(b, "below_relevance")

    # Sắp xếp theo điểm giảm dần, giữ tối đa PRUNE_MAX_EXPANDED block.
    # Ưu tiên anchor trước, block mở rộng sau (để B5 cắt max_evidence theo
    # thứ tự độ liên quan nhất).
    scored_expanded.sort(key=lambda x: (not is_referenced(x[2]), -x[0], x[1]))
    for _rel, _idx_b, b in scored_expanded[:PRUNE_MAX_EXPANDED]:
        kept.append(b)
        stats["expanded_kept"] += 1
    for _rel, _idx_b, _b in scored_expanded[PRUNE_MAX_EXPANDED:]:
        stats["expanded_dropped"] += 1
        stats["dropped"] += 1
        drop(_b, "expansion_budget")

    stats["kept"] = len(kept)
    return kept, stats


# ============================================================
# MAIN: B4 - HYBRID RETRIEVAL
# ============================================================
def step_retrieve_hybrid(
    engine,
    cleaned: dict[str, Any],
    query_vector: list[float],
    top_k: int = 5,
    extra_top_k: int | None = None,
    query_text: str | None = None,
) -> list[dict[str, Any]]:
    """
    B4: Hybrid Retrieval v3 (status filter + expansion đã apply).

    Args:
        engine:        RagEngine instance.
        cleaned:       output B2 (chứa 'intent', 'cleaned_query', 'retrieval_policy').
        query_vector:  embedding vector.
        top_k:         số lượng kết quả cuối.
        extra_top_k:   lấy dư từ Pinecone (mặc định = PINECONE_TOP_K).
        query_text:    text gốc để rerank (nếu có reranker).

    Returns:
        list các dict (đã enrich + status filter + expand theo policy).

    Backward-compat:
      - Vẫn trả về list dict có các field cũ: citation, context_block, scores,...
      - Thêm field mới: is_active, effective_from/to, expansion_kind, expanded_from.
    """
    trace = {"vector_candidates": 0, "lexical_only_candidates": 0, "union_ids": [],
             "anchor_ids": [], "expanded_ids": [], "point_ids": [], "amendments": [], "dropped": [], "final_ids": []}
    cleaned["retrieval_trace"] = trace
    if top_k <= 0:
        return []
    pinecone_top = max(top_k, extra_top_k or PINECONE_TOP_K)
    intent = cleaned.get("intent", "general_info")
    policy = cleaned.get("retrieval_policy") or {}
    understanding = cleaned.setdefault('query_understanding', normalize_query_scope(
        cleaned.get('resolved_query') or cleaned.get('original') or cleaned.get('cleaned_query') or ''))
    scope = cleaned.pop('_graph_resolved_scope', None)
    if scope is None:
        scope = resolve_scope(engine, understanding)
    trace['scope'] = scope
    document_ids = scope['document_ids']
    if document_ids == []:
        trace['dropped'].append({'id': None, 'reason': 'EXPLICIT_SCOPE_UNRESOLVED_OR_AMBIGUOUS'})
        return []
    def in_scope(meta):
        return document_ids is None or meta.get('document_id') in document_ids
    index = engine.get_pinecone_index()
    if index is None:
        raise RuntimeError("Pinecone index chưa được khởi tạo.")


    # ============================================================
    # B4a. Pinecone vector search (P1: metadata filter sớm)
    # ============================================================
    pinecone_filter = _build_pinecone_filter(intent, document_ids=document_ids,
        metadata_filter=(policy.get('filters') or {}).get('metadata_filter'))
    trace['pinecone_filter'] = pinecone_filter
    raw_matches = index.query(
        vector=query_vector,
        namespace=PINECONE_NAMESPACE,
        top_k=pinecone_top,
        include_metadata=True,
        filter=pinecone_filter,
    ).matches or []

    trace["vector_candidates"] = len(raw_matches)

    # ============================================================
    # B4a-0. READINESS GATE (TASK07G4P2)
    # ============================================================
    # The demo import writes straight into the serving destinations. A
    # document that is still PROCESSING (or FAILED / STAGED) may therefore
    # have a PARTIAL graph/vector footprint in the corpus. The MongoDB
    # `documents` collection is the authoritative readiness record, so the
    # candidate documents are gated here BEFORE any content is used.
    #
    # The gate is applied at the DOCUMENT level, so it covers every
    # downstream path at once: vector retrieval, lexical retrieval, graph
    # enrichment, direct article lookup, relationship expansion and B5
    # admission.
    _gate_ref = {"gate": None}

    ready_documents: Optional[set[str]] = None
    try:
        from app.rag.readiness import get_readiness_gate

        gate = get_readiness_gate()
        _gate_ref["gate"] = gate
        candidate_documents = sorted({
            (m.metadata or {}).get("document_id")
            for m in raw_matches
            if (m.metadata or {}).get("document_id")
        })
        if candidate_documents:
            ready_documents = gate.admits_document_ids(candidate_documents)
            trace["readiness_gate"] = {
                "candidates": candidate_documents,
                "ready": sorted(ready_documents),
                "refused": {
                    doc: reason
                    for doc in candidate_documents
                    for ok, reason in [gate.admits(doc)]
                    if not ok
                },
                "metadata_available": gate.collection_available,
            }
    except Exception as exc:  # pragma: no cover - defensive
        # A gate failure must NOT silently open the corpus. Fail closed.
        log.warning("[Readiness] Gate unavailable, refusing all candidates: %s", exc)
        ready_documents = set()
        _gate_ref["gate"] = None
        trace["readiness_gate"] = {"error": type(exc).__name__, "ready": [], "refused": {}}

    def is_ready(meta):
        """True when the candidate's document passed the readiness gate.

        The gate itself caches the status for a few seconds, so a document
        that was NOT among the vector candidates (a lexical-only or a
        reference hit) is still checked against the authoritative MongoDB
        metadata instead of being trusted blindly.
        """
        document_id = meta.get("document_id")
        if not document_id:
            return False
        if ready_documents is not None and document_id in ready_documents:
            return True
        gate = _gate_ref["gate"]
        if gate is None:
            # No gate could be constructed. Fail closed.
            return False
        try:
            allowed, _reason = gate.admits(document_id)
        except Exception:
            return False
        if allowed and ready_documents is not None:
            ready_documents.add(document_id)
        return allowed
    channels, aliases = {}, {}
    unique = {}
    for match in raw_matches:
        meta = match.metadata or {}
        node = meta.get("clause_id") or meta.get("article_id")
        reason = None
        if not in_scope(meta):
            reason = 'DOCUMENT_SCOPE_VECTOR'
        elif not meta.get("document_id") or not meta.get("article_id"):
            # Identity validation is a pure metadata-shape check: it does not
            # touch any corpus content, so it stays BEFORE the readiness
            # gate. That keeps the original, more specific diagnostic
            # (METADATA_IDENTITY_*) instead of masking it with a readiness
            # verdict about a document that has no identity at all.
            reason = "METADATA_IDENTITY_MISSING"
        elif meta.get("type") == "clause" and not meta.get("clause_id"):
            reason = "METADATA_IDENTITY_MISSING_CLAUSE"
        elif meta.get("raw_node_id") and meta["raw_node_id"] != node:
            reason = "METADATA_IDENTITY_CONFLICT"
        elif not is_ready(meta):
            # TASK07G4P2: the document is not READY/DEMO_READY in MongoDB.
            reason = "DOCUMENT_NOT_READY"
        if reason:
            trace["dropped"].append({"id": match.id, "reason": reason})
            continue
        key = (meta["document_id"], node)
        channels.setdefault(key, set()).add("vector")
        aliases.setdefault(key, []).append(match.id)
        replaces = key not in unique or (match.score or 0) > (unique[key].score or 0)
        if key in unique:
            discarded = unique[key] if replaces else match
            trace["dropped"].append({"id": discarded.id, "reason": "DUPLICATE_RAW_IDENTITY"})
        if replaces:
            unique[key] = match
    raw_matches = list(unique.values())
    if not raw_matches:
        log.info("Hybrid retrieval: Pinecone trả về 0 match.")

    # ============================================================
    # B4b. Soft intent boost (P1) — KHÔNG hard filter
    # ============================================================
    boosted: list[tuple[float, Any]] = []
    for m in raw_matches:
        meta = m.metadata or {}
        new_score = _soft_intent_boost(intent, meta, m.score or 0.0)
        boosted.append((new_score, m))
    boosted.sort(key=lambda x: x[0], reverse=True)

    # ============================================================
    # B4b2. LEXICAL CHANNEL (Neo4j) — bổ sung recall cho vector search
    # ============================================================
    # Vì sao cần:
    #   Vector search dùng NGỮ NGHĨA. Câu hỏi ("vượt đèn đỏ") và corpus
    #   ("không chấp hành hiệu lệnh của đèn tín hiệu giao thông") dùng khác
    #   cách diễn đạt ⇒ vector trượt khỏi đúng Điều dù corpus CÓ hành vi.
    #   Kênh lexical match theo CỤM TỪ (substring) nên bắt được các Điều đó.
    #
    # Cách dùng:
    #   - Chạy lexical search → map {clause_id: score 0..1}.
    #   - Block nào của Pinecone trùng clause_id đó → cộng thêm điểm
    #     (LEXICAL_BOOST_WEIGHT * score) ⇒ đúng Điều được đưa lên đầu.
    #   - Clause chỉ có ở lexical cũng đi qua batch enrich/status/rerank.
    #     Giữ nguyên boost của vector hits và giới hạn lexical bằng LEXICAL_LIMIT.
    lexical_query = (
        cleaned.get("resolved_query")
        or cleaned.get("cleaned_query")
        or query_text
        or ""
    )
    lexical_map: dict[str, float] = {}
    lex_rows: list[dict[str, Any]] = []
    if lexical_query:
        topic = cleaned.get("retrieval_topic")
        lexical_search_query = lexical_query
        if topic and topic not in lexical_query.casefold():
            lexical_search_query = f"{lexical_query}\n{topic}"
        try:
            lex_rows = lexical_search(
                engine.neo_session,
                lexical_search_query,
                limit=LEXICAL_LIMIT,
                # Exact cited owners supersede the legacy intent-inferred type
                # preference (e.g. a comparison of a Law and a Decree). The
                # separately supplied Pinecone metadata_filter is preserved.
                doc_types=None if document_ids is not None else _doc_type_filter(policy),
                document_ids=document_ids,
                **({"as_of": cleaned["as_of_date"]} if cleaned.get("as_of_date") else {}),
            )
            lexical_map = lexical_score_map(lex_rows)
            if lexical_map:
                # Rebuild tuple để score mới có hiệu lực (tuple giữ score cũ).
                rebuilt: list[tuple[float, Any]] = []
                n_boosted = 0
                for score, m in boosted:
                    meta = m.metadata or {}
                    cid = meta.get("clause_id") or meta.get("article_id")
                    new_score = score
                    if cid and cid in lexical_map:
                        add = LEXICAL_BOOST_WEIGHT * lexical_map[cid]
                        new_score = score + add
                        n_boosted += 1
                    rebuilt.append((new_score, m))
                boosted = rebuilt
                if n_boosted:
                    boosted.sort(key=lambda x: x[0], reverse=True)
                    log.info(
                        "Lexical channel: %d/%d Pinecone matches boosted "
                        "(%d lexical clauses, weight=%.2f)",
                        n_boosted,
                        len(boosted),
                        len(lexical_map),
                        LEXICAL_BOOST_WEIGHT,
                    )
        except Exception as exc:
            log.warning("Lexical channel failed: %s", exc)

    seen_clauses = {
        ((m.metadata or {}).get("document_id"), (m.metadata or {}).get("clause_id") or (m.metadata or {}).get("article_id"))
        for _, m in boosted
    }
    trace["lexical_candidates"] = len(lex_rows)
    focused = documentary_rows(engine, lexical_query, understanding, document_ids, trace, scope["reference_rows"])
    pair_proofs = {(r["document_id"], r.get("clause_id") or r["article_id"]): r
                   for r in focused if r.get("verified_text") and r.get("source_json_sha256")}
    chain_rows = amendment_evidence(engine, lexical_query, document_ids, scope["reference_rows"], trace, is_ready)
    chain_by_key = {}
    for row in chain_rows:
        key = (row["document_id"], row.get("clause_id") or row["article_id"])
        chain_by_key.setdefault(key, []).append(row)
    dated_commencement_keys: set[tuple[str, str]] = set()
    dated_commencement_rows: list[dict[str, Any]] = []
    if cleaned.get("as_of_date") and not chain_rows and not focused:
        candidate_owners: list[str] = []
        for _, m in boosted:
            doc_id = (m.metadata or {}).get("document_id")
            if doc_id and doc_id not in candidate_owners and is_ready({"document_id": doc_id}):
                candidate_owners.append(doc_id)
        for row in lex_rows:
            doc_id = row.get("document_id")
            if doc_id and doc_id not in candidate_owners and is_ready({"document_id": doc_id}):
                candidate_owners.append(doc_id)
        for owner in candidate_owners[:2]:
            for crow in _commencement_rows(engine, owner, trace):
                if is_ready(crow):
                    dated_commencement_rows.append(crow)
                    dated_commencement_keys.add((crow["document_id"], crow["clause_id"]))
    references_to_read = list(scope["reference_rows"]) + focused
    reference_keys = {(r.get('document_id'), r.get('clause_id') or r.get('article_id')) for r in references_to_read}
    references_to_read += [rows[0] for rows in chain_by_key.values()]
    title_keys = set()
    # Exact references and Article-only titles share the normal enrichment,
    # status, ownership and dedup path. Neither channel manufactures raw IDs.
    for row in lex_rows + dated_commencement_rows + [{**r, '_reference': True} for r in references_to_read]:
        doc_id, article_id, clause_id = (
            row.get("document_id"), row.get("article_id"), row.get("clause_id")
        )
        node_id = clause_id or article_id
        endpoint_key = (doc_id, node_id)
        proved_cross_scope = any(r.get("proof_required") or r.get("linked_quotation") for r in chain_by_key.get(endpoint_key, []))
        if not in_scope(row) and not (row.get("_reference") and (endpoint_key in pair_proofs or proved_cross_scope)):
            trace['dropped'].append({'id': node_id, 'reason': 'DOCUMENT_SCOPE_LEXICAL_OR_REFERENCE'})
            continue
        if not doc_id or not article_id:
            trace["dropped"].append({"id": clause_id, "reason": "METADATA_IDENTITY_LEXICAL_MISSING"})
            continue
        if not is_ready(row):
            # TASK07G4P2: the lexical/reference channel must not reintroduce
            # a document whose import is not READY/DEMO_READY.
            trace['dropped'].append({'id': node_id, 'reason': 'DOCUMENT_NOT_READY_LEXICAL_OR_REFERENCE'})
            continue
        channel = 'reference' if row.get('_reference') else 'lexical'
        channels.setdefault((doc_id, node_id), set()).add(channel)
        title_terms = set(query_tokens(row.get('article_title') or ''))
        # A complete multi-token title mention is a strong lexical reference,
        # not a Golden-label hint or a generic body-keyword match.
        if not clause_id and len(title_terms) >= 2 and title_terms <= set(query_tokens(lexical_query)):
            title_keys.add((doc_id, node_id))
        if (doc_id, node_id) in seen_clauses:
            continue
        trace["lexical_only_candidates"] += 1
        seen_clauses.add((doc_id, node_id))
        boosted.append((
            LEXICAL_BOOST_WEIGHT * lexical_map.get(node_id, 0.0),
            SimpleNamespace(
                id=f"{channel}:{node_id}", score=None,
                metadata={**row, "type": "clause" if clause_id else "article", "retrieval_channel": channel},
            ),
        ))

    trace['article_rescue'] = {'reference_ids': sorted(str(k[1]) for k in reference_keys),
        'title_match_ids': sorted(str(k[1]) for k in title_keys)}
    # ============================================================
    # B4c. Neo4j batch enrich (P0: 1 round-trip duy nhất)
    # ============================================================
    trace["union_ids"] = [(m.metadata or {}).get("clause_id") or (m.metadata or {}).get("article_id") for _, m in boosted]
    batch_matches: list[tuple[float, Any]] = boosted
    batch_params = []
    scored_ids: list[str] = []
    match_by_id: dict[str, tuple[float, Any]] = {}
    for score, m in batch_matches:
        meta = m.metadata or {}
        document_id = meta.get("document_id")
        article_id = meta.get("article_id")
        if not document_id or not article_id:
            log.warning("Match thiếu document_id/article_id: %s", m.id)
            continue
        scored_ids.append(m.id)
        match_by_id[m.id] = (score, m)
        batch_params.append({
            "vector_id": m.id,
            "document_id": document_id,
            "chapter_id": meta.get("chapter_id") or None,
            "article_id": article_id,
            "clause_id": meta.get("clause_id") or None,
            "pinecone_score": score,
        })

    if not batch_params:
        return []

    # 1 query duy nhất!
    ctx_rows: list[dict[str, Any]] = []
    try:
        with engine.neo_session() as s:
            result = s.run(NEO4J_CONTEXT_BATCH_QUERY, matches=batch_params)
            ctx_rows = [dict(r) for r in result]
    except Exception as exc:
        log.exception("Neo4j batch enrich failed: %s", exc)
        ctx_rows = []

    # Index kết quả theo vector_id
    ctx_by_vid: dict[str, dict[str, Any]] = {r.get("vector_id", ""): r for r in ctx_rows}
    # ============================================================
    # Build initial blocks
    # ============================================================
    results: list[dict[str, Any]] = []
    for vid in scored_ids:
        score, m = match_by_id[vid]
        meta = m.metadata or {}
        ctx = ctx_by_vid.get(vid, {})
        proof = pair_proofs.get((meta.get("document_id"), meta.get("clause_id") or meta.get("article_id")))
        if proof:
            field = "clause_text" if proof.get("clause_id") else "article_text"
            if ctx.get(field) != proof["verified_text"] or _source_version_mismatch(proof, ctx):
                trace["dropped"].append({"id": vid, "reason": "AMENDMENT_PROOF_SOURCE_MISMATCH"})
                continue
            ctx = {**ctx, "source_json_sha256": proof["source_json_sha256"]}
            if not in_scope(meta) and proof.get("clause_id"):
                scope["verified_target_document_id"] = proof["document_id"]
                scope["target_resolution"] = "VERIFIED_AMENDMENT_ENDPOINT"
        if ctx and _source_version_mismatch(meta, ctx):
            trace['dropped'].append({'id': vid, 'reason': 'SOURCE_VERSION_MISMATCH'})
            continue
        identity_mismatch = any(meta.get(key) and ctx.get(key) != meta[key]
            for key in ("document_id", "chapter_id", "article_id", "clause_id"))
        if ctx and identity_mismatch:
            trace["dropped"].append({"id": vid, "reason": "GRAPH_IDENTITY_MISMATCH"})
            continue
        related_passages = []
        for row in chain_by_key.get((meta.get("document_id"), meta.get("clause_id") or meta.get("article_id")), []):
            point_id = row.get("point_id")
            if point_id:
                passage_text = next((p["text"] for p in ctx.get("clause_points") or [] if p.get("id") == point_id), None)
            else:
                passage_text = ctx.get("clause_text" if row.get("clause_id") else "article_text")
            if passage_text and (not row.get("verified_text") or passage_text == row["verified_text"]) and not _source_version_mismatch(row, ctx):
                related_passages.append(row)
            else:
                trace["dropped"].append({"id": row.get("node_id") or vid, "reason": "AMENDMENT_ENDPOINT_MISMATCH"})
        if not in_scope(meta) and not proof and not any(r.get("proof_required") or r.get("linked_quotation") for r in related_passages):
            continue
        proof_hashes = {r["source_json_sha256"] for r in related_passages if r.get("source_json_sha256")}
        if len(proof_hashes) > 1:
            trace["dropped"].append({"id": vid, "reason": "AMENDMENT_PROOF_VERSION_CONFLICT"})
            continue
        if proof_hashes:
            ctx = {**ctx, "source_json_sha256": next(iter(proof_hashes))}
        graph_block = {**ctx, "type": meta.get("type")}
        enrichment_missing = not ctx or not legal_content(graph_block)
        if enrichment_missing:
            if meta.get('retrieval_channel') in ('lexical', 'reference'):
                trace['dropped'].append({'id': vid, 'reason': 'GRAPH_LOOKUP_MISSING_OR_EMPTY'})
                continue
            if meta.get("metadata_truncated") is True:
                trace["dropped"].append({"id": vid, "reason": "TRUNCATED_METADATA_UNVERIFIED",
                    "raw_node_id": meta.get("raw_node_id"), "source_json_sha256": meta.get("source_json_sha256"),
                    "embedding_text_sha256": meta.get("embedding_text_sha256"),
                    "source_text_lookup": meta.get("source_text_lookup"), "source_hash_comparison": "unavailable"})
                continue
            ctx = _metadata_context(meta)
            fallback = {**ctx, "type": meta.get("type"), "points_text": meta.get("points_text")}
            if not legal_content(fallback):
                trace["dropped"].append({"id": vid, "reason": "EMPTY_LEGAL_TEXT"})
                continue
        indexed_leaf = not enrichment_missing and not ctx.get("source_json_sha256") and indexed_leaf_matches(meta, ctx)
        if indexed_leaf:
            ctx = {**ctx, "source_json_sha256": meta["source_json_sha256"], "source_artifact": meta["source_artifact"]}
        display_ctx = ({**ctx, "forward_amendments": [], "backward_amendments": []}
                       if ("amendment_lookup" in trace and (chain_rows or not pair_proofs)) else ctx)
        context_block = build_llm_context(display_ctx)
        if trace.get("recording_deadline") and re.search(r"Điều\s+\d+\s+(?:của\s+)?Luật\b", ctx.get("clause_text") or "", re.I):
            context_block += "\n[Dẫn chiếu sang Luật trong nguyên văn chưa được đối chiếu; chưa đủ căn cứ để tính hạn cho vụ việc cụ thể.]"
        points_text = str(meta.get("points_text") or "") if enrichment_missing else ""
        if points_text:
            context_block += "\n    Các điểm (Pinecone metadata):\n" + points_text
        results.append({
            "score": score,
            "pinecone_score": m.score,
            "retrieval_scores": {
                "pinecone_similarity": m.score,
                "lexical_normalized_hits": lexical_map.get(meta.get("clause_id") or meta.get("article_id")),
            },
            "boosted": abs(score - (m.score or 0.0)) > 1e-6,
            "vector_id": vid,
            "retrieval_channels": sorted(channels.get((meta.get("document_id"), meta.get("clause_id") or meta.get("article_id")), {"vector"})),
            "source_vector_ids": aliases.get((meta.get("document_id"), meta.get("clause_id") or meta.get("article_id")), [vid]),
            "amendments_truncated": bool(ctx.get("amendments_truncated")),
            "type": meta.get("type"),
            "citation": build_citation(ctx),
            "context_block": context_block,
            "enrichment_missing": enrichment_missing,
            "text_source": (
                "pinecone_metadata" if enrichment_missing else "neo4j"
            ),
            "text_integrity": {"completeness": "metadata_unverified" if enrichment_missing else "graph_text",
                "display_truncated": not bool(ctx.get("clause_number")) and len(ctx.get("article_text") or "") > MAX_ARTICLE_TEXT_CHARS,
                "source_hash_comparison": "indexed_leaf_input_matched" if indexed_leaf else "unavailable", "source_json_sha256": meta.get("source_json_sha256"),
                "embedding_text_sha256": meta.get("embedding_text_sha256"),
                "raw_node_id": meta.get("raw_node_id"), "source_text_lookup": meta.get("source_text_lookup")},
            "law_document_type": (ctx.get("document_type") or ""),
            "law_document_number": (ctx.get("document_number") or ""),
            "law_document_id": meta.get("document_id") or "",
            "law_title": (ctx.get("document_title") or ""),
            "law_date_enacted": (ctx.get("document_date_enacted") or ""),
            "law_date_effective": (ctx.get("document_date_effective") or ""),
            "law_issuing_authority": (ctx.get("document_issuing_authority") or ""),
            "chapter_number": str(ctx.get("chapter_number") or meta.get("chapter_number") or ""),
            "chapter_title": (ctx.get("chapter_title") or meta.get("chapter_title") or ""),
            "article_number": str(ctx.get("article_number") or meta.get("article_number") or ""),
            "article_title": (ctx.get("article_title") or meta.get("article_title") or ""),
            "clause_number": str(ctx.get("clause_number") or meta.get("clause_number") or ""),
            "clause_text": ctx.get("clause_text") or "",
            "article_text": ctx.get("article_text") or "",
            "article_clauses": [c for c in (ctx.get("article_clauses") or []) if c],
            "points_text": points_text,
            # --- B4 mới: Điểm (Point) ---
            # Điểm chứa mô tả hành vi vi phạm cụ thể (điều kiện để áp dụng
            # mức phạt của Khoản). Không có Điểm → LLM không biết hành vi
            # nào bị phạt → trả lời sai hoặc thiếu căn cứ.
            "clause_points": [p for p in (ctx.get("clause_points") or []) if p],
            "article_points": [p for p in (ctx.get("article_points") or []) if p],
            "related_amendments": [] if ("amendment_lookup" in trace and (chain_rows or not pair_proofs)) else collect_amendments(ctx),
            "amendment_passages": related_passages,
            "pinecone_meta": meta,
            **{key: ctx.get(key) or (meta.get(key) if enrichment_missing else None)
               for key in ('source_version', 'source_json_sha256', 'source_artifact', 'source_doc_sha256')},
            # --- B4 mới ---
            "is_active": True,       # default, sẽ được update bởi _enrich_with_status
            "effective_from": None,
            "effective_to": None,
            "expansion_kind": "anchor",
            "expanded_from": [],
            "query_reference_match": (meta.get('document_id'), meta.get('clause_id') or meta.get('article_id')) in reference_keys,
            "query_title_match": (meta.get('document_id'), meta.get('clause_id') or meta.get('article_id')) in title_keys,
        })

    # ============================================================
    # B4d. Status filter (MỚI)
    # ============================================================
    _enrich_with_status(engine, results)

    require_active = policy.get("filters", {}).get("require_active", False)
    current_applicability = asks_current_applicability(lexical_query + "\n" + (cleaned.get("original") or ""))
    historical_comparison = historical_amendment_comparison(lexical_query)
    # A request for both versions admits only the proved historical endpoint.
    # It does not make other partial documents eligible for comparison.
    historical_reading = historical_comparison and not (current_applicability or cleaned.get("as_of_date"))
    ordinary_reading = not historical_comparison and source_reading(cleaned, lexical_query)
    before = len(results)
    kept, status_drops = [], []
    for block in results:
        meta = block["pinecone_meta"]
        node = meta.get("clause_id") or meta.get("article_id")
        proof = pair_proofs.get((meta.get("document_id"), node))
        historical_target = bool(proof and proof.get("historical_target"))
        documentary_pair = bool(proof and not current_applicability and
                                (not historical_comparison or historical_reading))
        documentary = documentary_pair or node in trace.get("transitional_source_ids", [])
        comparison = bool(block.get("amendment_passages")) and not current_applicability
        block["temporal_position"] = temporal_position(block, cleaned.get("as_of_date"))
        documentary = documentary or comparison
        if allow_status(block, require_active, ordinary_reading or documentary, cleaned.get("as_of_date")):
            if historical_target and not block.get("applicability"):
                mark_source_only(block, cleaned.get("as_of_date"))
            kept.append(block)
        else:
            position = block["temporal_position"]
            reason = ("TEMPORAL_" + position if position in {"LATER_SOURCE", "OUTSIDE_WINDOW"}
                      else "STATUS_" + block.get("verification_state", "unknown").upper())
            status_drops.append({"id": block["vector_id"], "reason": reason})
    trace["status_filter"] = {"required": bool(require_active), "before": before, "after": len(kept),
        "dropped": status_drops, "source_reading": ordinary_reading or historical_reading,
        "as_of_date": cleaned.get("as_of_date"),
        "source_only": [b["vector_id"] for b in kept if b.get("applicability")],
        "states": {state: sum(b.get("verification_state", "unknown") == state for b in results)
                   for state in ("active","inactive","partial","unknown")}}
    trace["dropped"].extend(status_drops)
    results = kept

    # Soft intent boost theo document_type của Neo4j (authoritative).
    # Đặt SAU status filter (evidence inactive đã bị loại) và TRƯỚC bước
    # rerank/truncate để boost ảnh hưởng thứ tự cuối cùng.
    _boost_by_document_type(intent, results)

    # ============================================================
    # B4d-1. Vehicle scope (TASK07G4O A1)
    # ============================================================
    # The question names a vehicle ("oto" -> "ô tô"). Candidates whose
    # ARTICLE SUBJECT is a different vehicle class (the specialised-vehicle
    # article for a car question) are demoted so the on-scope candidates
    # survive the rerank truncation. They are not deleted: a general clause
    # may still be relevant.
    vehicle_scope = _vehicle_scope_of(cleaned, lexical_query)
    trace["vehicle_scope"] = {
        "status": vehicle_scope.get("status"),
        "groups": vehicle_scope.get("groups") or [],
        "branches": [
            {"groups": b.get("groups"), "text": (b.get("text") or "")[:80]}
            for b in (vehicle_scope.get("branches") or [])
        ],
    }
    results = _apply_vehicle_scope(results, vehicle_scope, trace)

    # ============================================================
    # B4e. Rerank (P1 - optional hook)
    # ============================================================
    before_rerank = list(results)
    reranker = _build_reranker()
    # Valid literal references are candidates guaranteed a bounded anchor slot;
    # unrelated top-vector hits cannot evict them before expansion. Keep top_k.
    referenced = [b for b in results if b.get('query_reference_match') or b.get('query_title_match')]
    chain_order = {(row["document_id"], row.get("clause_id") or row["article_id"]): index
                   for index, row in reversed(list(enumerate(chain_rows)))}
    chain_blocks = sorted((b for b in results if b.get("amendment_passages") and b not in referenced),
                          key=lambda b: chain_order[(b["law_document_id"], b["pinecone_meta"].get("clause_id")
                                                     or b["pinecone_meta"]["article_id"])])
    # Passage roles from the same owner compete for one leader per role before
    # repetition within that role, with the existing query anchor limit.
    leaders = {}
    for block in chain_blocks:
        for passage in block["amendment_passages"]:
            role = passage["amendment_role"]
            leaders.setdefault((block["law_document_id"], role), block)
    prioritized = list({id(b): b for b in leaders.values()}.values())
    chain_blocks = prioritized + [b for b in chain_blocks if b not in prioritized]
    referenced.extend(chain_blocks[:max(0, top_k - len(referenced))])
    for block in vehicle_issue_anchors(lexical_query, results):
        if block not in referenced:
            referenced.append(block)
    from app.rag.grounding_checks import plate_conduct_in_scope, plate_registration_mismatch

    if plate_registration_mismatch(lexical_query):
        conduct = [b for b in results if b.get("text_source") == "neo4j" and plate_conduct_in_scope(
            b, [unit["text"] for unit in legal_segments(b)], lexical_query)]
        conduct.sort(key=lambda b: (b.get("type") != "clause", -b["score"]))
        if conduct and conduct[0] not in referenced:
            referenced.append(conduct[0])
        trace["direct_conduct_ids"] = [b["vector_id"] for b in conduct]
    ordinary = [b for b in results if b not in referenced]
    if query_text:
        ranked = reranker.rerank(query_text, ordinary, top_n=min(top_k, RERANKER_TOP_N))
    else:
        ranked = ordinary[:top_k]
    if cleaned.get("as_of_date"):
        dated = [b for b in ordinary if b.get("temporal_position") == "WITHIN_DOCUMENT_DATES"]
        ranked = ([b for b in ranked if b in dated]
                  + sorted((b for b in dated if b not in ranked), key=lambda b: -b["score"])
                  + [b for b in ranked if b not in dated])
    elif not RERANKER_ENABLED and not understanding.get("document_references") and vehicle_scope.get("status") != "multi":
        direct = _direct_legal_clauses(lexical_query, cleaned, vehicle_scope, ordinary)
        if direct:
            direct_ids = {b["vector_id"] for b in direct}
            ranked = direct + [b for b in ranked if b["vector_id"] not in direct_ids]
            trace["operative_match_ids"] = [b["vector_id"] for b in direct[:max(0, top_k - len(referenced))]]
    results = (referenced + ranked)[:top_k]
    if intent == "penalty_lookup":
        # TASK07G4O A1: the anchor reservation is recorded WHENEVER a
        # verified anchor for the named vehicle exists, not only when a
        # displacement was needed.
        #
        # The old condition (`len(results) > len(referenced)`) made the
        # trace DISAPPEAR exactly in the case it matters most: when the
        # vehicle scope filter already reduced the pool to the on-scope
        # candidate, the anchor was admitted without a displacement and no
        # trace was written. The caller could not tell "the anchor was
        # reserved" from "no anchor was found".
        anchor = _single_vehicle_anchor(lexical_query, ordinary)
        if anchor is not None and anchor not in results and len(results) > len(referenced):
            displaced = results[-1]
            results = referenced + [anchor] + results[len(referenced):-1]
            trace["vehicle_anchor_reservation"] = {
                "selected_id": anchor["vector_id"], "replaced_id": displaced["vector_id"],
                "selected_pool_rank": before_rerank.index(anchor) + 1,
                "selected_score": anchor["score"], "replaced_score": displaced["score"],
                "reason": "VERIFIED_VEHICLE_AND_DIRECT_CONDUCT",
            }
        elif anchor is not None:
            # The anchor was already admitted (the scope filter promoted it,
            # or it is one of the referenced anchors). Nothing had to be
            # displaced, but the reservation is still recorded so the caller
            # can see that the anchor for the named vehicle was admitted.
            trace["vehicle_anchor_reservation"] = {
                "selected_id": anchor["vector_id"], "replaced_id": None,
                "selected_pool_rank": before_rerank.index(anchor) + 1,
                "selected_score": anchor["score"], "replaced_score": None,
                "reason": "VERIFIED_VEHICLE_AND_DIRECT_CONDUCT",
            }

    # ============================================================
    # B4f. Context Expansion (MỚI - theo policy)
    # ============================================================
    retained = {b["vector_id"] for b in results}
    # Recover only explicit references already present in the verified candidate
    # pool. They share the existing expansion/pruning budget, not anchor slots.
    dependencies = []
    references = {}
    for anchor in results:
        doc_id = anchor["pinecone_meta"].get("document_id")
        for clause, article in re.findall(
            r"khoản\s+(\d+\w*)\s+(?:của\s+)?Điều\s+(\d+\w*)\b(?!\s+(?:của\s+)?(?:Luật\b|(?:Nghị định|Thông tư)\s+(?:số\s+)?\d))",
            anchor.get("context_block") or "", re.IGNORECASE,
        ):
            references.setdefault((doc_id, article, clause), []).append(anchor["vector_id"])
    for candidate in before_rerank:
        key = (candidate["pinecone_meta"].get("document_id"),
               str(candidate.get("article_number") or ""),
               str(candidate.get("clause_number") or ""))
        if candidate["vector_id"] not in retained and key in references:
            dependencies.append({**candidate, "expansion_kind": "neighbor",
                                 "expanded_from": list(dict.fromkeys(references[key]))})
    for block in chain_blocks[:top_k * 2]:
        if block["vector_id"] not in retained and not any(b["vector_id"] == block["vector_id"] for b in dependencies):
            dependencies.append({**block, "expansion_kind": "neighbor", "expanded_from": []})
    transitional_ids = set(trace.get("transitional_source_ids") or [])
    if transitional_ids:
        for candidate in before_rerank:
            node = candidate["pinecone_meta"].get("clause_id") or candidate["pinecone_meta"].get("article_id")
            if node in transitional_ids:
                candidate["transitional_source"] = True
                if candidate["vector_id"] not in retained and not any(
                    b["vector_id"] == candidate["vector_id"] for b in dependencies
                ):
                    dependencies.append({
                        **candidate,
                        "expansion_kind": "neighbor",
                        "expanded_from": [],
                        "transitional_source": True,
                    })
    if dated_commencement_keys:
        for candidate in before_rerank:
            key = (candidate["pinecone_meta"].get("document_id"), candidate["pinecone_meta"].get("clause_id"))
            if (key in dated_commencement_keys
                    and candidate.get("temporal_position") == "WITHIN_DOCUMENT_DATES"):
                candidate["historical_commencement"] = True
                if candidate["vector_id"] not in retained and not any(
                    b["vector_id"] == candidate["vector_id"] for b in dependencies
                ):
                    dependencies.append({
                        **candidate,
                        "expansion_kind": "neighbor",
                        "expanded_from": [],
                        "historical_commencement": True,
                    })
    recovered = {b["vector_id"] for b in dependencies}
    trace["dependency_ids"] = [b["pinecone_meta"].get("clause_id") for b in dependencies]
    trace["dropped"].extend({"id": b["vector_id"], "reason": "RERANK_TOP_K"} for b in before_rerank if b["vector_id"] not in retained | recovered)
    trace["anchor_ids"] = [b["pinecone_meta"].get("clause_id") or b["pinecone_meta"].get("article_id") for b in results]
    expansion_kind = policy.get("expansion", "none")
    if expansion_kind and expansion_kind != "none" and results:
        expanded_blocks, expansion_stats = expand_all(
            engine.neo_session, results, policy
        )
        trace['dropped'].extend({'id': b.get('vector_id'), 'reason': 'DOCUMENT_SCOPE_EXPANSION'}
            for b in expanded_blocks if not in_scope(b.get('pinecone_meta') or {}))
        expanded_blocks = [b for b in expanded_blocks
                           if in_scope(b.get("pinecone_meta") or {}) and is_ready(b.get("pinecone_meta") or {})]
        if expanded_blocks:
            params = [{"vector_id": b["vector_id"], "document_id": b["pinecone_meta"].get("document_id"),
                "chapter_id": b["pinecone_meta"].get("chapter_id"), "article_id": b["pinecone_meta"].get("article_id"),
                "clause_id": b["pinecone_meta"].get("clause_id"), "pinecone_score": 0.0}
                for b in expanded_blocks if b["pinecone_meta"].get("article_id")]
            if params:
                try:
                    with engine.neo_session() as session:
                        rows = {r["vector_id"]: dict(r) for r in session.run(NEO4J_CONTEXT_BATCH_QUERY, matches=params)}
                    for block in expanded_blocks:
                        row = rows.get(block["vector_id"])
                        if row:
                            meta = block["pinecone_meta"]
                            if any(meta.get(key) and row.get(key) != meta[key]
                                   for key in ("document_id", "chapter_id", "article_id", "clause_id")):
                                block["integrity_rejected"] = True
                                trace["dropped"].append({"id": block["vector_id"], "reason": "EXPANDED_GRAPH_IDENTITY_MISMATCH"})
                                continue
                            if ("amendment_lookup" in trace and (chain_rows or not pair_proofs)):
                                row = {**row, "forward_amendments": [], "backward_amendments": []}
                            block["related_amendments"] = collect_amendments(row)
                            block["amendments_truncated"] = bool(row.get("amendments_truncated"))
                            if legal_content({**row, "type": block.get("type")}):
                                for field in ("article_text", "clause_text", "clause_points", "article_points", "article_clauses"):
                                    block[field] = row.get(field) or ([] if field.endswith("points") or field == "article_clauses" else "")
                                block["context_block"] = build_llm_context(row)
                                block["citation"] = build_citation(row)
                                block["text_source"] = "neo4j"
                                block["text_integrity"] = {"completeness": "graph_text", "source_hash_comparison": "unavailable",
                                    "display_truncated": not bool(row.get("clause_number")) and len(row.get("article_text") or "") > MAX_ARTICLE_TEXT_CHARS}
                                for field, source in (("law_document_type", "document_type"), ("law_document_number", "document_number"),
                                        ("law_title", "document_title"), ("law_date_enacted", "document_date_enacted"),
                                        ("law_date_effective", "document_date_effective"), ("law_issuing_authority", "document_issuing_authority")):
                                    block[field] = row.get(source) or block.get(field) or ""
                except Exception as exc:
                    trace["expanded_enrichment_error"] = str(exc)
            expanded_blocks = [b for b in expanded_blocks if not b.get("integrity_rejected")]
            expanded_blocks = [b for b in expanded_blocks
                               if allow_status(b, require_active, ordinary_reading, cleaned.get("as_of_date"))]
            trace["expanded_ids"] = [b["pinecone_meta"].get("clause_id") or b["pinecone_meta"].get("article_id") for b in expanded_blocks]
            results = results + expanded_blocks
            log.info(
                "Context expansion: %d expanded (%s)",
                len(expanded_blocks),
                expansion_stats.get("kind_counts", {}),
            )

    by_identity = {(b["pinecone_meta"].get("document_id"),
                    b["pinecone_meta"].get("clause_id") or b["pinecone_meta"].get("article_id")): b
                   for b in results}
    for dependency in dependencies:
        key = (dependency["pinecone_meta"].get("document_id"), dependency["pinecone_meta"].get("clause_id"))
        if key in by_identity:
            existing = by_identity[key]
            existing["expanded_from"] = list(dict.fromkeys(existing.get("expanded_from", []) + dependency["expanded_from"]))
        else:
            results.append(dependency)
            by_identity[key] = dependency
    trace["expanded_ids"] = [b["pinecone_meta"].get("clause_id") or b["pinecone_meta"].get("article_id")
                             for b in results if b.get("expansion_kind") != "anchor"]

    # ============================================================
    # B4g. Prune — cắt phần mở rộng không liên quan câu hỏi
    # ============================================================
    # Đặt SAU expansion (để có đủ block mở rộng để lọc) và TRƯỚC khi trả về
    # B5 (để context gọn, đúng trọng tâm, B6 không phải tự cắt).
    prune_query = (
        cleaned.get("resolved_query")
        or cleaned.get("cleaned_query")
        or query_text
        or ""
    )
    results = focused_evidence(results, trace, understanding)
    if results:
        trace["point_ids"] = sorted({p["id"] for b in results
            for p in (b.get("clause_points") or []) + (b.get("article_points") or []) if p and p.get("id")})
        trace["amendments"] = [edge for b in results for edge in b.get("related_amendments", [])]
        if chain_rows:
            trace["amendment_lookup"]["rehydrated"] = [
                {"id": row.get("node_id") or row.get("clause_id") or row["article_id"], "role": row["amendment_role"]}
                for block in results for row in block.get("amendment_passages") or []
            ]
        pre_prune = list(results)
        before_prune = len(results)
        results, prune_stats = prune_blocks(results, prune_query)
        kept_ids = {b["vector_id"] for b in results}
        trace["dropped"].extend({"id": b["vector_id"], "reason": "PRUNING",
            "detail": prune_stats["drop_reasons"].get(b["vector_id"])}
            for b in pre_prune if b["vector_id"] not in kept_ids)
        trace["final_ids"] = [b["vector_id"] for b in results]
        if results:
            results[0]["retrieval_trace"] = trace
            # Carry diagnostics without changing the B4 list or B5 public schema.
            results[0]["pruning_stats"] = prune_stats
        if prune_stats["dropped"]:
            log.info(
                "Prune: %d → %d blocks (dropped=%d: anchor=%d, expanded kept=%d)",
                before_prune,
                len(results),
                prune_stats["dropped"],
                prune_stats["anchor_kept"],
                prune_stats["expanded_kept"],
            )

    log.info(
        "Hybrid retrieval: %d final blocks (boosted=%d, expanded=%d, reranked=%s)",
        len(results),
        sum(1 for r in results if r.get("boosted")),
        sum(1 for r in results if r.get("expansion_kind") != "anchor"),
        RERANKER_ENABLED,
    )
    return results
