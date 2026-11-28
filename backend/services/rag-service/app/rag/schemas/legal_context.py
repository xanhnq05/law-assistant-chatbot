"""
B5 - LegalContext: Public contract giữa B4 (Retrieval) và B6/B7 (Gen + Verify).

Đây là "internal public API" của B5. Developer implement B6/B7 chỉ cần đọc
file này là biết B5 cung cấp gì, KHÔNG cần đọc code B4.

Design principles:
    1. B5 KHÔNG suy luận thêm nội dung pháp luật.
    2. B5 KHÔNG tạo evidence mới — chỉ wrap + organize + dedup + format.
    3. Mọi field đều derive từ B4 output (xem context.py / retrieval.py).
    4. Evidence là source of truth; formatted_context chỉ là presentation.
    5. Citation ↔ Evidence là 1-1 (B7 dùng để verify claim↔cite↔evidence↔source).

Backward compatibility:
    - build_context_for_llm() và build_sources_for_response() ở
      app/rag/steps/context_builder.py được GIỮ NGUYÊN — orchestrator cũ
      vẫn chạy được nếu chưa migrate sang LegalContext.
    - ChatResponse / SourceItem (Pydantic trong app/core/models.py)
      KHÔNG đổi — API public giữ nguyên.
"""
from __future__ import annotations

import logging
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.rag.context import build_citation
from app.rag.evidence_integrity import legal_content

log = logging.getLogger("rag-service")


# ============================================================
# REQUEST (echo từ B2/B3/B4)
# ============================================================
class RequestInfo(BaseModel):
    """Echo của input đã qua B2/B3. B6 dùng original_query; B7 dùng intent."""

    model_config = ConfigDict(extra="ignore")

    original_query: str = Field(..., description="Câu hỏi user gốc, không qua xử lý.")
    normalized_query: str = Field(..., description="Output B2 (cleaned_query).")
    retrieval_query: str = Field(..., description="Query thực tế dùng cho embedding (B3).")
    language: str = Field(default="vi", description="Mặc định 'vi' (project hiện chỉ VI).")
    intent: str = Field(default="general_info", description="B2 intent: penalty/rule/procedure/general_info/list_chapters/list_articles/list_clauses/missing_fact_query.")
    legal_domain: str = Field(default="", description="B2 legal_domain.")
    key_terms: list[str] = Field(default_factory=list, description="B2 key_legal_terms.")
    # --- B2 mới: conversation-aware + retrieval policy ---
    resolved_query: str = Field(
        default="",
        description="Câu hỏi sau khi resolve đại từ tham chiếu từ conversation history. "
                    "Bằng original_query nếu không có history.",
    )
    history_dependent: bool = Field(
        default=False,
        description="True nếu câu hỏi cần history mới hiểu được (follow-up).",
    )
    retrieval_policy: dict[str, Any] = Field(
        default_factory=dict,
        description="Retrieval policy cho B4: intensity, expansion, max_evidence_hint, filters. "
                    "Đây là contract chính thức B2→B4.",
    )
    # --- TASK07G4O A3: grounding handoff ---
    grounding: dict[str, Any] = Field(
        default_factory=dict,
        description="Handoff B2→B6: các dữ kiện còn thiếu được chia thành "
                    "blocking / advisory, kèm chỉ dẫn không được suy diễn "
                    "mức phạt ngoài căn cứ.",
    )
    missing_fact_classification: dict[str, Any] = Field(
        default_factory=dict,
        description="Phân loại missing_facts: blocking / advisory / confirmed.",
    )
    vehicle_scope: dict[str, Any] = Field(
        default_factory=dict,
        description="Phạm vi phương tiện của câu hỏi (B2), dùng để B5 loại "
                    "nguồn sai đối tượng.",
    )


# ============================================================
# STABLE ID (dùng để dedup + hierarchy)
# ============================================================
class StableId(BaseModel):
    """Neo4j node IDs cho mỗi evidence. Dùng làm dedup key chính."""

    model_config = ConfigDict(extra="ignore")

    document_id: str | None = None
    chapter_id: str | None = None
    article_id: str | None = None
    clause_id: str | None = None
    point_id: str | None = None

    def dedup_key(self) -> str:
        """Key ổn định để dedup — finest level có sẵn trong B4.

        Thứ tự ưu tiên: point > clause > article > chapter > document.
        Nếu chỉ có document_id → 2 văn bản khác nhau không bao giờ trùng key.
        """
        if self.point_id:
            return f"point:{self.point_id}"
        if self.clause_id:
            return f"clause:{self.clause_id}"
        if self.article_id:
            return f"article:{self.article_id}"
        if self.chapter_id:
            return f"chapter:{self.chapter_id}"
        if self.document_id:
            return f"document:{self.document_id}"
        return ""


# ============================================================
# SCORES
# ============================================================
class Scores(BaseModel):
    """Các signal từ B4 dùng cho prioritization + B7."""

    model_config = ConfigDict(extra="ignore")

    retrieval_score: float | None = Field(
        default=None, description="Pinecone cosine similarity (raw)."
    )
    final_score: float = Field(
        default=0.0, description="Score sau soft boost (B4 output chính)."
    )
    rerank_score: float | None = Field(
        default=None, description="Cross-encoder rerank score (nếu reranker bật)."
    )


# ============================================================
# EVIDENCE (structured source of truth)
# ============================================================
NodeType = Literal["Document", "Chapter", "Article", "Clause", "Point", "Unknown"]


class EvidenceItem(BaseModel):
    """Một evidence package từ B4. Đây là source of truth cho B6/B7.

    B5 không tự tạo content — chỉ chọn text phù hợp từ B4 block.
    """

    model_config = ConfigDict(extra="ignore")

    evidence_id: str = Field(..., description="B5-assigned stable ID (EV-NNN).")
    vector_id: str | None = Field(default=None, description="Pinecone vector ID (B4).")
    node_type: NodeType = Field(default="Unknown")
    stable_id: StableId = Field(default_factory=StableId)
    content: str = Field(default="", description="Text pháp luật từ B4 (Neo4j article_text/clause_text).")
    context_block: str = Field(default="", description="LLM-ready block (giữ để back-compat).")
    hierarchy_path: list[str] = Field(
        default_factory=list,
        description="Path pháp lý: ['Document', 'Chương II', 'Điều 7', 'Khoản 2'].",
    )
    scores: Scores = Field(default_factory=Scores)
    source: Literal["pinecone", "neo4j", "hybrid"] = Field(default="pinecone")
    boosted: bool = Field(default=False, description="Có được soft intent boost không.")
    amendments: list[dict[str, str]] = Field(
        default_factory=list,
        description="Forward + backward AMENDS/REPLACES/REPEALS/ADDS từ Neo4j.",
    )
    # Full raw block từ B4 — giữ để back-compat với code B6/B7 đọc các field
    # khác (law_document_*, chapter_number, v.v.) mà không cần đổi schema.
    metadata: dict[str, Any] = Field(default_factory=dict)

    # --- B4 mới: status + expansion ---
    is_active: bool = Field(
        default=True,
        description="Document active/inactive tại thời điểm query. Default True để back-compat.",
    )
    effective_from: str | None = Field(
        default=None,
        description="Ngày bắt đầu hiệu lực (ISO YYYY-MM-DD).",
    )
    effective_to: str | None = Field(
        default=None,
        description="Ngày hết hiệu lực (ISO YYYY-MM-DD). None = vô thời hạn.",
    )
    expansion_kind: Literal["anchor", "horizontal", "up", "down", "neighbor"] = Field(
        default="anchor",
        description="anchor=gốc từ Pinecone; horizontal=siblings cùng Article; "
                    "up=parent level; down=child level; neighbor=UP+DOWN+horizontal.",
    )
    expanded_from: list[str] = Field(
        default_factory=list,
        description="vector_id của anchor node mà node này được mở rộng ra.",
    )


# ============================================================
# HIERARCHY (group evidence theo cấu trúc pháp luật)
# ============================================================
class ClauseRef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    clause_id: str = ""
    clause_label: str = ""
    evidence_ids: list[str] = Field(default_factory=list)


class ArticleRef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    article_id: str = ""
    article_label: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    clauses: list[ClauseRef] = Field(default_factory=list)


class ChapterRef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    chapter_id: str = ""
    chapter_label: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    articles: list[ArticleRef] = Field(default_factory=list)


class DocumentRef(BaseModel):
    model_config = ConfigDict(extra="ignore")
    document_id: str = ""
    document_label: str = ""
    evidence_ids: list[str] = Field(default_factory=list)
    chapters: list[ChapterRef] = Field(default_factory=list)


class HierarchyModel(BaseModel):
    """Group evidence theo cây Document → Chapter → Article → Clause.

    Evidence_id nào không có stable_id vẫn được gom vào 'ungrouped' để
    B7 không mất dấu — nhưng 'documents' là view chính.
    """

    model_config = ConfigDict(extra="ignore")

    documents: list[DocumentRef] = Field(default_factory=list)
    ungrouped_evidence_ids: list[str] = Field(default_factory=list)
    # --- B4 mới: expansion markers ---
    expanded: bool = Field(
        default=False,
        description="True nếu retrieval_policy.expansion != 'none' (có node được mở rộng).",
    )
    expansion_summary: str = Field(
        default="",
        description="Human-readable summary của expansion đã thực hiện. VD: 'siblings: Article 6: 4 clauses'.",
    )


# ============================================================
# CITATION
# ============================================================
class CitationDocument(BaseModel):
    model_config = ConfigDict(extra="ignore")
    type: str = ""
    number: str = ""
    title: str = ""
    issuing_authority: str = ""
    date_enacted: str = ""
    date_effective: str = ""


class CitationItem(BaseModel):
    """Citation truy ngược được về evidence (B7 traceability contract)."""

    model_config = ConfigDict(extra="ignore")

    citation_id: str = Field(..., description="B5-assigned (CIT-NNN).")
    evidence_id: str = Field(..., description="FK → EvidenceItem.evidence_id.")
    short: str = Field(..., description="Citation ngắn (vd: 'Nghị định 168/2024/NĐ-CP - Điều 6, Khoản 4').")
    document: CitationDocument = Field(default_factory=CitationDocument)
    article: str = ""
    clause: str = ""
    point: str = ""
    source: Literal["neo4j", "pinecone"] = Field(
        default="neo4j",
        description="Nơi metadata citation chính được lấy (neo4j = authoritative).",
    )


# ============================================================
# LEGAL CONTEXT (root)
# ============================================================
class LegalContext(BaseModel):
    """Public output của B5. Input của B6/B7.

    Xem app/rag/schemas/legal_context.py đầu file để biết design principles.
    """

    model_config = ConfigDict(extra="ignore")

    request: RequestInfo
    evidence: list[EvidenceItem] = Field(default_factory=list)
    hierarchy: HierarchyModel = Field(default_factory=HierarchyModel)
    formatted_context: str = ""
    citations: list[CitationItem] = Field(default_factory=list)

    # Meta cho B7 + debug
    stats: dict[str, Any] = Field(default_factory=dict)


# ============================================================
# BUILDER (B5 core)
# ============================================================
class LegalContextBuilder:
    """Builder stateful cho LegalContext.

    - B5 KHÔNG dùng LLM, chỉ transform input.
    - Stable ID assignment (EV-NNN, CIT-NNN) là B5-owned → B7 có thể rely.
    """

    def __init__(self, max_evidence: int = 10) -> None:
        self._evidence_counter = 0
        self._citation_counter = 0
        self._max_evidence = max(1, int(max_evidence))

    # ---------- helpers ----------
    @staticmethod
    def _infer_node_type(block: dict[str, Any]) -> NodeType:
        """Infer node_type từ B4 block.

        B4 có field 'type' từ Pinecone metadata, và 'article_number'/'clause_number'
        từ Neo4j. Ưu tiên field 'type' (Pinecone); fallback theo depth.
        """
        raw = (block.get("type") or "").strip().lower()
        mapping = {
            "document": "Document",
            "chapter": "Chapter",
            "article": "Article",
            "clause": "Clause",
            "point": "Point",
        }
        if raw in mapping:
            return mapping[raw]  # type: ignore[return-value]
        # Fallback: deepest non-empty identifier
        if block.get("clause_number"):
            return "Clause"
        if block.get("article_number"):
            return "Article"
        if block.get("chapter_number"):
            return "Chapter"
        if block.get("law_document_number"):
            return "Document"
        return "Unknown"

    @staticmethod
    def _extract_stable_id(block: dict[str, Any]) -> StableId:
        """Extract stable IDs từ B4 block (Neo4j IDs ưu tiên hơn Pinecone meta)."""
        meta = block.get("pinecone_meta") or {}
        return StableId(
            document_id=block.get("law_document_id")
            or meta.get("document_id"),
            chapter_id=meta.get("chapter_id") or block.get("chapter_id"),
            article_id=meta.get("article_id") or block.get("article_id"),
            clause_id=meta.get("clause_id") or block.get("clause_id"),
            point_id=meta.get("point_id") or block.get("point_id"),
        )

    @staticmethod
    def _build_hierarchy_path(block: dict[str, Any], node_type: NodeType) -> list[str]:
        """Build human-readable hierarchy path từ B4 block."""
        path: list[str] = []
        doc_label = (
            f"{block.get('law_document_type','')} {block.get('law_document_number','')}".strip()
            or block.get("law_title", "")
        )
        if doc_label:
            path.append(doc_label)
        else:
            path.append("Document")
        if block.get("chapter_number"):
            path.append(f"Chương {block['chapter_number']}: {block.get('chapter_title','')}".rstrip(": "))
        if block.get("article_number"):
            path.append(f"Điều {block['article_number']}: {block.get('article_title','')}".rstrip(": "))
        if node_type in ("Clause", "Point") and block.get("clause_number"):
            path.append(f"Khoản {block['clause_number']}")
        if node_type == "Point" and block.get("point_number"):
            path.append(f"Điểm {block['point_number']}")
        return path

    @staticmethod
    def _pick_content(block: dict[str, Any]) -> str:
        """Chọn legal content thực sự từ B4 block.

        Chỉ lấy raw segments đúng cấp node và children đã có trong B4.
        Clause rỗng không lấy body của Article cha; display labels không là raw text.
        """
        return legal_content(block)

    @staticmethod
    def _infer_source(block: dict[str, Any]) -> Literal["pinecone", "neo4j", "hybrid"]:
        """Infer retrieval source. B4 hiện tại chủ yếu là pinecone-driven
        (Pinecone hit → Neo4j enrich), nên default = 'hybrid' khi có cả 2 tín hiệu."""
        if block.get("text_source") == "pinecone_metadata":
            return "pinecone"
        if (block.get("pinecone_meta") or {}).get("retrieval_channel") == "lexical":
            return "neo4j"
        has_pinecone = bool(block.get("vector_id") or block.get("pinecone_meta"))
        has_neo4j = bool(
            block.get("law_document_number")
            or block.get("article_number")
            or block.get("chapter_number")
        )
        if has_pinecone and has_neo4j:
            return "hybrid"
        if has_neo4j:
            return "neo4j"
        return "pinecone"

    @staticmethod
    def _build_citation_item(block: dict[str, Any], citation_id: str, evidence_id: str) -> CitationItem:
        """Build CitationItem từ B4 block. Short citation reuse build_citation() có sẵn."""
        short = str(block.get("citation") or build_citation(block) or "")
        return CitationItem(
            citation_id=citation_id,
            evidence_id=evidence_id,
            short=short,
            document=CitationDocument(
                type=str(block.get("law_document_type") or ""),
                number=str(block.get("law_document_number") or ""),
                title=str(block.get("law_title") or ""),
                issuing_authority=str(block.get("law_issuing_authority") or ""),
                date_enacted=str(block.get("law_date_enacted") or ""),
                date_effective=str(block.get("law_date_effective") or ""),
            ),
            article=f"Điều {block['article_number']}" if block.get("article_number") else "",
            clause=f"Khoản {block['clause_number']}" if block.get("clause_number") else "",
            point=f"Điểm {block['point_number']}" if block.get("point_number") else "",
            source="pinecone" if block.get("text_source") == "pinecone_metadata" else "neo4j",
        )

    # ---------- main build ----------
    def build(
        self,
        *,
        request: RequestInfo,
        retrieved_blocks: list[dict[str, Any]],
        formatted_context: str = "",
    ) -> LegalContext:
        """Build LegalContext từ B4 output.

        Pipeline:
            1. Dedup theo stable_id (point → clause → article → chapter → document)
            2. Sort theo final_score desc (ưu tiên signal đã có từ B4)
            3. Cap max_evidence
            4. Build evidence[] với evidence_id ổn định
            5. Build hierarchy từ evidence
            6. Build citations[] 1-1 với evidence
        """
        stats: dict[str, Any] = {
            "b4_count": len(retrieved_blocks),
            "deduped_count": 0,
            "kept_count": 0,
            "dropped_count": 0,
        }
        for block in retrieved_blocks:
            if block.get("pruning_stats") is not None:
                stats["pruning"] = block["pruning_stats"]
                break

        if not retrieved_blocks:
            return LegalContext(
                request=request,
                evidence=[],
                hierarchy=HierarchyModel(),
                formatted_context=formatted_context,
                citations=[],
                stats=stats,
            )

        # 1) Dedup
        deduped = self._dedup(retrieved_blocks)
        stats["deduped_count"] = len(deduped)

        # Reranked anchors retain their order ahead of unranked expansions.
        deduped.sort(key=self._priority, reverse=True)

        # 3) Cap
        kept = deduped[: self._max_evidence]
        stats["kept_count"] = len(kept)
        stats["dropped_count"] = max(0, len(deduped) - len(kept))
        stats["dropped_ids"] = [b.get("vector_id") for b in deduped[self._max_evidence:]]
        duplicate_drops = []
        kept_objects = {id(b) for b in deduped}
        for block in retrieved_blocks:
            if id(block) not in kept_objects:
                duplicate_drops.append({"id": block.get("vector_id"), "reason": "DUPLICATE_IDENTITY"})
        stats["dropped"] = duplicate_drops + [
            {"id": b.get("vector_id"), "reason": "MAX_EVIDENCE",
             "expansion_kind": b.get("expansion_kind") or "anchor", "expanded_from": b.get("expanded_from") or [],
             "stable_id": self._extract_stable_id(b).model_dump(), "source_version": b.get("source_version"),
             "source_json_sha256": b.get("source_json_sha256")}
            for b in deduped[self._max_evidence:]]

        # 4) Build evidence
        evidence_items: list[EvidenceItem] = []
        for block in kept:
            self._evidence_counter += 1
            evidence_id = f"EV-{self._evidence_counter:03d}"
            node_type = self._infer_node_type(block)
            stable_id = self._extract_stable_id(block)
            evidence_items.append(
                EvidenceItem(
                    evidence_id=evidence_id,
                    vector_id=block.get("vector_id"),
                    node_type=node_type,
                    stable_id=stable_id,
                    content=self._pick_content(block),
                    context_block=str(block.get("context_block") or ""),
                    hierarchy_path=self._build_hierarchy_path(block, node_type),
                    scores=Scores(
                        retrieval_score=block.get("pinecone_score"),
                        final_score=float(block.get("score", 0.0) or 0.0),
                        rerank_score=block.get("rerank_score"),
                    ),
                    source=self._infer_source(block),
                    boosted=bool(block.get("boosted", False)),
                    amendments=list(block.get("related_amendments") or []),
                    metadata=block,
                    # --- B4 mới ---
                    is_active=bool(block.get("is_active", True)),
                    effective_from=block.get("effective_from"),
                    effective_to=block.get("effective_to"),
                    expansion_kind=block.get("expansion_kind") or "anchor",
                    expanded_from=list(block.get("expanded_from") or []),
                )
            )

        # 5) Build hierarchy
        hierarchy = self._build_hierarchy(evidence_items)

        # 5b) Update hierarchy markers về expansion (nếu có)
        expansion_counts: dict[str, int] = {}
        for ev in evidence_items:
            expansion_counts[ev.expansion_kind] = expansion_counts.get(ev.expansion_kind, 0) + 1
        if "horizontal" in expansion_counts or "up" in expansion_counts or "down" in expansion_counts or "neighbor" in expansion_counts:
            hierarchy.expanded = True
            parts = []
            if expansion_counts.get("anchor"):
                parts.append(f"anchor:{expansion_counts['anchor']}")
            for kind in ("horizontal", "up", "down", "neighbor"):
                if expansion_counts.get(kind):
                    parts.append(f"{kind}:{expansion_counts[kind]}")
            hierarchy.expansion_summary = ", ".join(parts)

        # 6) Build citations 1-1
        citations: list[CitationItem] = []
        for ev in evidence_items:
            self._citation_counter += 1
            citation_id = f"CIT-{self._citation_counter:03d}"
            citations.append(
                self._build_citation_item(ev.metadata, citation_id, ev.evidence_id)
            )

        # 7) Update stats với policy + expansion (request.retrieval_policy populated)
        if request.retrieval_policy:
            stats["retrieval_policy"] = request.retrieval_policy
        if expansion_counts:
            stats["expansion_executed"] = {
                "kind_counts": expansion_counts,
                "dropped_inactive": sum(1 for ev in evidence_items if not ev.is_active and ev.expansion_kind == "anchor"),
            }

        return LegalContext(
            request=request,
            evidence=evidence_items,
            hierarchy=hierarchy,
            formatted_context=formatted_context,
            citations=citations,
            stats=stats,
        )

    # ---------- internals ----------
    @staticmethod
    def _priority(block: dict[str, Any]) -> tuple[int, bool, bool, bool, float]:
        rerank = block.get("rerank_score")
        return (-int(block.get('selection_order', 0)), block.get("expansion_kind", "anchor") == "anchor", bool(block.get("dependency_required")),
            rerank is not None, float(rerank if rerank is not None else block.get("score") or 0.0))

    @staticmethod
    def _dedup(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Dedup theo stable_id (Neo4j IDs). Giữ block có final_score cao nhất.

        Lý do KHÔNG dedup theo citation string: cùng citation ("Điều 6, Khoản 4")
        có thể đến từ 2 văn bản khác nhau (Luật vs Nghị định). Stable ID là chính xác.
        """
        seen: dict[tuple, dict[str, Any]] = {}
        for b in blocks:
            stable_id = LegalContextBuilder._extract_stable_id(b)
            node_key = stable_id.dedup_key()
            key = f"{stable_id.document_id or ''}|{node_key}"
            if not node_key:
                # Không có stable ID — fallback dùng citation string
                key = f"fallback:{b.get('citation') or b.get('vector_id') or id(b)}"

            meta = b.get("pinecone_meta") or {}
            version = b.get("source_version") or meta.get("source_version")
            fingerprint = b.get("source_json_sha256") or meta.get("source_json_sha256")
            key = (key, version, fingerprint)
            previous = seen.get(key)
            if previous is None or LegalContextBuilder._priority(previous) < LegalContextBuilder._priority(b):
                seen[key] = b
            if previous is not None:
                chosen = seen[key]
                chosen["expanded_from"] = list(dict.fromkeys((previous.get("expanded_from") or []) + (b.get("expanded_from") or [])))
                chosen["source_vector_ids"] = list(dict.fromkeys(
                    (previous.get("source_vector_ids") or [previous.get("vector_id")]) +
                    (b.get("source_vector_ids") or [b.get("vector_id")])))
        return list(seen.values())

    @staticmethod
    def _build_hierarchy(evidence_items: list[EvidenceItem]) -> HierarchyModel:
        """Group evidence theo cây Document → Chapter → Article → Clause."""
        docs: dict[str, DocumentRef] = {}
        ungrouped: list[str] = []

        for ev in evidence_items:
            sid = ev.stable_id
            if not sid.document_id:
                ungrouped.append(ev.evidence_id)
                continue

            doc = docs.get(sid.document_id)
            if doc is None:
                doc = DocumentRef(
                    document_id=sid.document_id,
                    document_label=ev.hierarchy_path[0] if ev.hierarchy_path else "",
                    evidence_ids=[],
                )
                docs[sid.document_id] = doc
            doc.evidence_ids.append(ev.evidence_id)

            if not sid.chapter_id:
                continue

            chapter = next((c for c in doc.chapters if c.chapter_id == sid.chapter_id), None)
            if chapter is None:
                chapter = ChapterRef(
                    chapter_id=sid.chapter_id,
                    chapter_label=(
                        ev.hierarchy_path[1] if len(ev.hierarchy_path) > 1 else ""
                    ),
                    evidence_ids=[],
                )
                doc.chapters.append(chapter)
            chapter.evidence_ids.append(ev.evidence_id)

            if not sid.article_id:
                continue

            article = next((a for a in chapter.articles if a.article_id == sid.article_id), None)
            if article is None:
                article = ArticleRef(
                    article_id=sid.article_id,
                    article_label=(
                        ev.hierarchy_path[2] if len(ev.hierarchy_path) > 2 else ""
                    ),
                    evidence_ids=[],
                )
                chapter.articles.append(article)
            article.evidence_ids.append(ev.evidence_id)

            if not sid.clause_id:
                continue

            clause = next((k for k in article.clauses if k.clause_id == sid.clause_id), None)
            if clause is None:
                clause = ClauseRef(
                    clause_id=sid.clause_id,
                    clause_label=(
                        ev.hierarchy_path[3] if len(ev.hierarchy_path) > 3 else ""
                    ),
                    evidence_ids=[],
                )
                article.clauses.append(clause)
            clause.evidence_ids.append(ev.evidence_id)

        return HierarchyModel(documents=list(docs.values()), ungrouped_evidence_ids=ungrouped)
