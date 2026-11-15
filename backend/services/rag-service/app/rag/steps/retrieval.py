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

from typing import Any

from app.core.config import PINECONE_TOP_K, RERANKER_ENABLED, RERANKER_TOP_N, log
from app.rag.context import (
    NEO4J_CONTEXT_BATCH_QUERY,
    build_citation,
    build_llm_context,
    collect_amendments,
)
from app.rag.steps.expansion import expand_all
from app.rag.steps.lexical import lexical_score_map, lexical_search


# ============================================================
# LEXICAL CHANNEL CONFIG (B4b2)
# ============================================================
# Trọng số cộng thêm cho block trùng với kết quả lexical (thang 0..1).
# 0.15 = nhẹ nhàng: chỉ đẩy các block ĐÚNG điểm lên, không lật thứ tự
# hoàn toàn (giữ ưu tiên semantic của vector search).
LEXICAL_BOOST_WEIGHT = 0.15

# Số Clause tối đa lấy từ kênh lexical.
LEXICAL_LIMIT = 40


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
def _build_pinecone_filter(intent: str) -> dict[str, Any] | None:
    """
    Trả về filter expression cho Pinecone query (đẩy xuống DB).
    Hiện tại trả None — để soft-boost xử lý (giữ recall).
    """
    return None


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
    }
    if not blocks:
        return [], stats

    query_tokens = _tokenize(query_text)

    # Gom theo Điều để xét quan hệ cấu trúc giữa anchor và block mở rộng.
    anchor_articles: set[str] = set()
    for b in blocks:
        if b.get("expansion_kind") == "anchor" and b.get("article_number"):
            anchor_articles.add(str(b["article_number"]))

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
        is_anchor = b.get("expansion_kind") == "anchor"

        if is_anchor:
            if keep_anchor_always:
                kept.append(b)
                stats["anchor_kept"] += 1
            else:
                stats["dropped"] += 1
            continue

        # --- Block mở rộng: chấm điểm độ liên quan ---
        same_article = bool(
            b.get("article_number")
            and str(b["article_number"]) in anchor_articles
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
        if same_article:
            relevance = max(relevance, PRUNE_MIN_RELEVANCE)

        if relevance >= PRUNE_MIN_RELEVANCE:
            b["prune_relevance"] = round(relevance, 4)
            scored_expanded.append((relevance, idx_b, b))
        else:
            stats["expanded_dropped"] += 1
            stats["dropped"] += 1

    # Sắp xếp theo điểm giảm dần, giữ tối đa PRUNE_MAX_EXPANDED block.
    # Ưu tiên anchor trước, block mở rộng sau (để B5 cắt max_evidence theo
    # thứ tự độ liên quan nhất).
    scored_expanded.sort(key=lambda x: (-x[0], x[1]))
    for _rel, _idx_b, b in scored_expanded[:PRUNE_MAX_EXPANDED]:
        kept.append(b)
        stats["expanded_kept"] += 1
    for _rel, _idx_b, _b in scored_expanded[PRUNE_MAX_EXPANDED:]:
        stats["expanded_dropped"] += 1
        stats["dropped"] += 1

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
    pinecone_top = extra_top_k or PINECONE_TOP_K
    intent = cleaned.get("intent", "general_info")
    policy = cleaned.get("retrieval_policy") or {}
    index = engine.get_pinecone_index()
    if index is None:
        raise RuntimeError("Pinecone index chưa được khởi tạo.")

    # ============================================================
    # B4a. Pinecone vector search (P1: metadata filter sớm)
    # ============================================================
    pinecone_filter = _build_pinecone_filter(intent)
    raw_matches = index.query(
        vector=query_vector,
        top_k=pinecone_top,
        include_metadata=True,
        filter=pinecone_filter,
    ).matches or []

    if not raw_matches:
        log.info("Hybrid retrieval: Pinecone trả về 0 match.")
        return []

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
    #   - Clause trong lexical mà Pinecone KHÔNG trả về → không thêm (tránh
    #     phình context); kênh lexical chỉ đóng vai trò RE-RANK.
    #
    # ⇒ Đây là re-rank trên tập ứng viên của Pinecone, không phải thêm node
    #   mới ⇒ không ảnh hưởng expansion/prune, không đụng B5+.
    lexical_query = (
        cleaned.get("resolved_query")
        or cleaned.get("cleaned_query")
        or query_text
        or ""
    )
    lexical_map: dict[str, float] = {}
    if lexical_query:
        try:
            lex_rows = lexical_search(
                engine.neo_session,
                lexical_query,
                limit=LEXICAL_LIMIT,
                doc_types=_doc_type_filter(policy),
            )
            lexical_map = lexical_score_map(lex_rows)
            if lexical_map:
                # Rebuild tuple để score mới có hiệu lực (tuple giữ score cũ).
                rebuilt: list[tuple[float, Any]] = []
                n_boosted = 0
                for score, m in boosted:
                    meta = m.metadata or {}
                    cid = meta.get("clause_id")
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

    # ============================================================
    # B4c. Neo4j batch enrich (P0: 1 round-trip duy nhất)
    # ============================================================
    batch_matches: list[tuple[float, Any]] = boosted[:pinecone_top]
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
        ctx = ctx_by_vid.get(vid, {})
        score, m = match_by_id[vid]
        meta = m.metadata or {}
        results.append({
            "score": score,
            "pinecone_score": m.score,
            "boosted": abs(score - (m.score or 0.0)) > 1e-6,
            "vector_id": vid,
            "type": meta.get("type"),
            "citation": build_citation(ctx) if ctx else "",
            "context_block": build_llm_context(ctx) if ctx else "",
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
            # --- B4 mới: Điểm (Point) ---
            # Điểm chứa mô tả hành vi vi phạm cụ thể (điều kiện để áp dụng
            # mức phạt của Khoản). Không có Điểm → LLM không biết hành vi
            # nào bị phạt → trả lời sai hoặc thiếu căn cứ.
            "clause_points": [p for p in (ctx.get("clause_points") or []) if p],
            "article_points": [p for p in (ctx.get("article_points") or []) if p],
            "related_amendments": collect_amendments(ctx),
            "pinecone_meta": meta,
            # --- B4 mới ---
            "is_active": True,       # default, sẽ được update bởi _enrich_with_status
            "effective_from": None,
            "effective_to": None,
            "expansion_kind": "anchor",
            "expanded_from": [],
        })

    # ============================================================
    # B4d. Status filter (MỚI)
    # ============================================================
    _enrich_with_status(engine, results)

    require_active = policy.get("filters", {}).get("require_active", False)
    if require_active:
        before = len(results)
        results = [b for b in results if b.get("is_active", True)]
        log.info("Status filter: %d → %d (require_active=True)", before, len(results))
    # Nếu require_active=False: giữ tất cả, B6/B7 sẽ cảnh báo evidence inactive.

    # Soft intent boost theo document_type của Neo4j (authoritative).
    # Đặt SAU status filter (evidence inactive đã bị loại) và TRƯỚC bước
    # rerank/truncate để boost ảnh hưởng thứ tự cuối cùng.
    _boost_by_document_type(intent, results)

    # ============================================================
    # B4e. Rerank (P1 - optional hook)
    # ============================================================
    reranker = _build_reranker()
    if query_text:
        results = reranker.rerank(query_text, results, top_n=min(top_k, RERANKER_TOP_N))
    else:
        results = results[:top_k]

    # ============================================================
    # B4f. Context Expansion (MỚI - theo policy)
    # ============================================================
    expansion_kind = policy.get("expansion", "none")
    if expansion_kind and expansion_kind != "none" and results:
        expanded_blocks, expansion_stats = expand_all(
            engine.neo_session, results, policy
        )
        if expanded_blocks:
            results = results + expanded_blocks
            log.info(
                "Context expansion: %d expanded (%s)",
                len(expanded_blocks),
                expansion_stats.get("kind_counts", {}),
            )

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
    if results:
        before_prune = len(results)
        results, prune_stats = prune_blocks(results, prune_query)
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
