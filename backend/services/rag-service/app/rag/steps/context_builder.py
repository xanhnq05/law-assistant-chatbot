"""
B5 - Context Builder (public surface, v2 — wrap policy + history-aware fields).

Public functions:
    - build_context_for_llm(blocks): str       — backward-compat
    - build_sources_for_response(blocks): list — backward-compat
    - build_legal_context(...): LegalContext   — official contract B5 → B6/B7

B5 là contract/interface giữa B4 (Retrieval) và B6/B7 (Gen + Verify).
Tuyệt đối KHÔNG gọi LLM, KHÔNG suy luận legal content, KHÔNG retrieval lại.

Đợt sửa mới (B2/B4):
  - Wrap retrieval_policy + history_dependent + resolved_query vào RequestInfo.
  - Mỗi evidence item có thêm is_active/effective_from/to/expansion_kind/expanded_from.
  - Hierarchy có marker expansion (expanded + expansion_summary).
"""
from __future__ import annotations

from typing import Any
import re
import logging

from app.rag.evidence_integrity import prepare_block, annotate_amendments
from app.rag.grounding import classify_missing_facts
from app.rag.selection import select_order, finish_selection

from app.rag.context import build_citation, build_llm_context, collect_amendments
from app.rag.schemas.legal_context import (
    LegalContext,
    LegalContextBuilder,
    RequestInfo,
)

log = logging.getLogger("rag-service.context_builder")


# ============================================================
# BACKWARD-COMPAT: format LLM-ready text + sources
# ============================================================
def build_context_for_llm(blocks: list[dict[str, Any]]) -> str:
    """
    Tổng hợp list blocks (output của B4) thành 1 chuỗi context cho LLM.

    Format:
        --- Nguồn 1 (độ tương đồng: 0.87) ---
        <context_block>
        (Quan hệ: AMENDS -> Article 6 of Nghị định 168)
        --- Nguồn 2 ...

    Lưu ý:
      - Dedup: nếu 2 blocks có cùng citation → chỉ giữ block có score cao hơn.
      - Nếu có related_amendments: highlight để LLM chú ý văn bản đang hiệu lực.
    """
    if not blocks:
        return ""

    # ============================================================
    # 1. Dedup theo citation (giữ block score cao nhất)
    # ============================================================
    seen: dict[str, dict[str, Any]] = {}
    for b in blocks:
        citation = b.get("citation") or b.get("vector_id") or ""
        if not citation:
            continue
        if citation not in seen or seen[citation]["score"] < b["score"]:
            seen[citation] = b

    deduped = list(seen.values())

    # ============================================================
    # 2. Sắp xếp theo score giảm dần
    # ============================================================
    deduped.sort(key=lambda b: b.get("score", 0.0), reverse=True)
    return _format_context_blocks(deduped)


def _format_context_blocks(blocks: list[dict[str, Any]]) -> str:
    """Format an already selected sequence without changing evidence identity/order."""
    lines: list[str] = []
    for i, b in enumerate(blocks, start=1):
        score = b.get("score", 0.0)
        header = f"--- Nguồn {i} (độ tương đồng: {score:.3f}) ---"
        body = b.get("context_block") or ""
        lines.append(header)
        if body:
            lines.append(body)
        # Highlight quan hệ nếu có
        rels = b.get("related_amendments") or []
        if rels:
            rel_text = "; ".join(
                f"{r.get('type')} -> {r.get('target_label','')} {r.get('target_number','')}"
                + (f" ({r.get('reason')})" if r.get("reason") else "")
                for r in rels[:3]
            )
            lines.append(f"[Quan hệ: {rel_text}]")
        # Highlight trạng thái nếu không active (giúp LLM cảnh báo)
        if b.get("verification_state") == "unknown":
            lines.append("[Trạng thái hiệu lực chưa được xác minh từ nguồn dữ liệu.]")
        elif b.get("verification_state") == "partial":
            lines.append("[Văn bản có trạng thái hiệu lực một phần; cần kiểm tra phạm vi điều khoản.]")
        elif b.get("is_active") is False:
            warning_bits = []
            status = b.get("effective_to")
            if status:
                warning_bits.append(f"hết hiệu lực {status}")
            else:
                warning_bits.append("hết hiệu lực")
            lines.append(f"[⚠️ Văn bản này có thể đã {' / '.join(warning_bits)}]")
        lines.append("")

    return "\n".join(lines).strip()


def build_sources_for_response(blocks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Convert list blocks (B4) thành list SourceItem-serializable dicts.

    Dedup theo citation để FE không hiển thị trùng.
    """
    seen: dict[str, dict[str, Any]] = {}
    for b in blocks:
        citation = b.get("citation") or b.get("vector_id") or ""
        if not citation:
            continue
        if citation not in seen or seen[citation]["score"] < b["score"]:
            seen[citation] = {
                "citation": citation,
                "score": round(float(b.get("score", 0.0)), 4),
                "context_block": b.get("context_block") or "",
                "law_document_type": b.get("law_document_type", ""),
                "law_document_number": b.get("law_document_number", ""),
                "law_title": b.get("law_title", ""),
                "law_date_enacted": b.get("law_date_enacted", ""),
                "law_date_effective": b.get("law_date_effective", ""),
                "law_issuing_authority": b.get("law_issuing_authority", ""),
                "chapter_number": b.get("chapter_number", ""),
                "chapter_title": b.get("chapter_title", ""),
                "article_number": b.get("article_number", ""),
                "article_title": b.get("article_title", ""),
                "clause_number": b.get("clause_number", ""),
                "related_amendments": b.get("related_amendments", []),
            }

    items = list(seen.values())
    items.sort(key=lambda x: x["score"], reverse=True)
    return items


def build_sources_from_legal_context(legal_context: LegalContext) -> list[dict[str, Any]]:
    """
    Build `sources[]` từ LegalContext.evidence — THỨ TỰ KHỚP 1-1 với
    chỉ số `[N]` mà B6 gắn vào từng evidence trong context.

    BUG FIX (minh bạch): trước đây `sources[]` được build từ
    `retrieved_blocks` (dedup theo citation) trong khi `[N]` trong context
    đánh số theo `legal_context.evidence` (dedup theo stable_id) → hai thứ
    tự KHÁC NHAU → citation chip `[2]` ở frontend trỏ sang nguồn sai.

    Cách sửa: sources lấy trực tiếp từ evidence, cùng thứ tự, cùng bộ
    đánh số.
    """
    from app.rag.admission import delivered_evidence
    sources: list[dict[str, Any]] = []
    for ev in delivered_evidence(legal_context):
        meta = ev.metadata or {}
        signals = meta.get("retrieval_scores") or {}
        pinecone = signals.get("pinecone_similarity")
        lexical = signals.get("lexical_normalized_hits")
        rerank = ev.scores.rerank_score
        fused = ev.scores.final_score if pinecone is not None or lexical is not None else None
        if fused is not None or rerank is not None:
            origin = "parent_projection" if meta.get("granular") else "retrieval_hit"
        else:
            origin = "graph_expansion" if ev.expansion_kind != "anchor" and not signals else "unavailable"
        citation = (
            meta.get("citation")
            or meta.get("vector_id")
            or ""
        )
        sources.append({
            "citation": citation,
            "score": round(float(ev.scores.final_score), 4),
            "context_block": ev.context_block or "",
            "law_document_type": meta.get("law_document_type", ""),
            "law_document_number": meta.get("law_document_number", ""),
            "law_title": meta.get("law_title", ""),
            "law_date_enacted": meta.get("law_date_enacted", ""),
            "law_date_effective": meta.get("law_date_effective", ""),
            "law_issuing_authority": meta.get("law_issuing_authority", ""),
            "chapter_number": meta.get("chapter_number", ""),
            "chapter_title": meta.get("chapter_title", ""),
            "article_number": meta.get("article_number", ""),
            "article_title": meta.get("article_title", ""),
            "clause_number": meta.get("clause_number", ""),
            "point_number": meta.get("point_number") or None,
            "citation_index": meta.get("citation_index"),
            "evidence_role": meta.get("evidence_role"),
            "score_details": {
                "origin": origin,
                "pinecone_similarity": pinecone,
                "lexical_normalized_hits": lexical,
                "fusion_score": fused,
                "rerank_score": rerank,
            },
            "related_amendments": ev.amendments or [],
        })
        check = meta.get("artifact_verification")
        if check is not None:
            sources[-1]["source_verification"] = {"status":check["status"],"reason":check["reason"]}
            if check["status"] == "VERIFIED":
                sources[-1]["source_provenance"] = {k:check[k] for k in
                    ("source_version","source_json_sha256","source_artifact","raw_node_id")}
            continue
        # Persist the version actually supplying the admitted evidence. Existing
        # unversioned sources stay unversioned; no historical alias is inferred.
        indexed = meta.get('pinecone_meta') or {}
        provenance = {key: meta.get(key) or indexed.get(key) for key in
                      ('source_version', 'source_json_sha256', 'source_artifact', 'source_doc_sha256')}
        if provenance['source_json_sha256'] and (
            meta.get('source_json_sha256') or provenance['source_version'] or meta.get('granular')
        ):
            provenance['raw_node_id'] = (ev.stable_id.point_id or ev.stable_id.clause_id
                                         or ev.stable_id.article_id or ev.stable_id.document_id)
            sources[-1]['source_provenance'] = provenance
    return sources


def _evaluate_aspect_coverage(cleaned: dict[str, Any], context: LegalContext) -> dict[str, Any] | None:
    understanding = cleaned.get("query_understanding") or {}
    aspects = understanding.get("query_aspects") or []
    refs = understanding.get("document_references") or []
    resolved_by_ref = ((cleaned.get("retrieval_trace") or {}).get("unified_resolved_by_ref")
                       or ((cleaned.get("retrieval_trace") or {}).get("scope") or {}).get("resolved_by_reference")
                       or {})
    if len(aspects) < 2 and not any(a.get("provisions") for a in aspects):
        return None
    if not context.evidence and len(aspects) < 2:
        return None

    missing_aspects: list[dict[str, Any]] = []
    covered_count = 0
    for aspect in aspects:
        provs = aspect.get("provisions") or []
        doc_indices = aspect.get("document_reference_indices") or []
        kind = aspect.get("kind")
        expected_docs: set[str] = set()
        pending_target = False
        for idx in doc_indices:
            mapped = resolved_by_ref.get(idx) or resolved_by_ref.get(str(idx)) or []
            expected_docs.update(mapped)
            if not mapped and idx < len(refs) and refs[idx].get("role") == "target":
                pending_target = True
        if pending_target:
            missing_aspects.append({
                "aspect_id": aspect["aspect_id"],
                "text": aspect["text"],
                "reason": "PENDING_TARGET_UNRESOLVED",
            })
            continue
        if provs:
            all_prov_matched = True
            for p in provs:
                p_doc_idx = p.get("document_reference_index")
                p_docs = set(
                    (resolved_by_ref.get(p_doc_idx) or resolved_by_ref.get(str(p_doc_idx)) or [])
                    if p_doc_idx is not None else []
                )
                matched_ev = any(
                    (not p_docs or (ev.stable_id.document_id in p_docs))
                    and str(ev.metadata.get("article_number") or "").casefold() == str(p["article_number"]).casefold()
                    and (
                        not p.get("clause_number")
                        or str(ev.metadata.get("clause_number") or "").casefold() == str(p["clause_number"]).casefold()
                        or (not ev.metadata.get("clause_number") and any(
                            str(c.get("number") or "").casefold() == str(p["clause_number"]).casefold()
                            for c in (ev.metadata.get("article_clauses") or []) if isinstance(c, dict)
                        ))
                    )
                    for ev in context.evidence
                )
                if not matched_ev:
                    all_prov_matched = False
                    break
            if all_prov_matched:
                covered_count += 1
            else:
                missing_aspects.append({
                    "aspect_id": aspect["aspect_id"],
                    "text": aspect["text"],
                    "reason": "PROVISION_NOT_IN_EVIDENCE",
                })
        elif kind == "written_effective_date":
            has_date_ev = any(
                (not expected_docs or ev.stable_id.document_id in expected_docs)
                and (ev.metadata.get("written_effective_date_only") or "hiệu lực" in (ev.content or "").casefold())
                for ev in context.evidence
            )
            if has_date_ev:
                covered_count += 1
            else:
                missing_aspects.append({
                    "aspect_id": aspect["aspect_id"],
                    "text": aspect["text"],
                    "reason": "EFFECTIVE_DATE_CLAUSE_MISSING",
                })
        elif kind == "applicability":
            has_active = any(
                (not expected_docs or ev.stable_id.document_id in expected_docs)
                and ev.is_active
                and (ev.metadata.get("applicability") or {}).get("conclusion_allowed", True) is not False
                for ev in context.evidence
            )
            if has_active:
                covered_count += 1
            else:
                missing_aspects.append({
                    "aspect_id": aspect["aspect_id"],
                    "text": aspect["text"],
                    "reason": "TEMPORAL_APPLICABILITY_PROVENANCE_REQUIRED",
                })
        else:
            has_any = any(
                not expected_docs or ev.stable_id.document_id in expected_docs
                for ev in context.evidence
            )
            if has_any:
                covered_count += 1
            else:
                missing_aspects.append({
                    "aspect_id": aspect["aspect_id"],
                    "text": aspect["text"],
                    "reason": "MISSING_ASPECT_EVIDENCE",
                })

    if not missing_aspects and len(aspects) < 2:
        return None
    return {
        "total_aspects": len(aspects),
        "covered_aspects": covered_count,
        "missing_aspects": missing_aspects,
        "state": (
            "COMPLETE" if not missing_aspects
            else ("PARTIAL_MISSING_EVIDENCE" if covered_count > 0 else "NO_ASPECT_COVERED")
        ),
    }


def _build_unified_provenance(context: LegalContext, catalog_snapshot: str | None) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for ev in context.evidence:
        meta = ev.metadata or {}
        sid = ev.stable_id
        unit_id = sid.point_id or sid.clause_id or sid.article_id or sid.chapter_id or sid.document_id
        app_info = meta.get("applicability") if isinstance(meta.get("applicability"), dict) else {}
        rev_ver = meta.get("source_version") or (meta.get("pinecone_meta") or {}).get("source_version")
        snap_id = meta.get("catalog_snapshot") or catalog_snapshot
        conclusion_ok = (
            bool(ev.is_active) and app_info.get("conclusion_allowed", True) is not False
        )
        role = meta.get("source_role") or (
            "original_source" if conclusion_ok else "quotation_only"
        )
        records.append({
            "evidence_id": ev.evidence_id,
            "law_id": sid.document_id,
            "legal_unit_id": unit_id,
            "source_identity": rev_ver if rev_ver else "legacy",
            "origin_channel": "published_revision" if meta.get("catalog_snapshot") else "legacy",
            "catalog_snapshot": snap_id,
            "source_role": role,
            "temporal_status": meta.get("verification_state", "unknown"),
            "conclusion_allowed": conclusion_ok,
            "capability_restriction": meta.get("capability_restriction"),
            "amendment_proofs": meta.get("scoped_amendment_proofs") or list(ev.amendments or []),
        })
    return records
def _build_grounding(cleaned: dict[str, Any]) -> dict[str, Any]:
    """Build the grounding handoff that B6 receives.

    TASK07G4O A3. B2 already produced the classification; this function
    only adds the clarification request so B6 can ask the user instead of
    guessing when a fact is missing.
    """
    from app.rag.grounding import clarification_request, grounding_handoff
    from app.rag.steps.policy import alcohol_measurement_unavailable

    classification = dict(cleaned.get("missing_fact_classification") or {})
    if not classification:
        classification = classify_missing_facts(
            cleaned.get("missing_facts") or [],
            confirmed_facts=cleaned.get("confirmed_facts") or [],
        )

    handoff = grounding_handoff(classification)
    question = cleaned.get("resolved_query") or ""
    availability = dict(cleaned.get("fact_availability") or {})
    if ("measured_alcohol_level" in handoff["blocking_facts"]
            and alcohol_measurement_unavailable(question)):
        availability["measured_alcohol_level"] = "unavailable"
    unavailable = [fact for fact, state in availability.items()
                   if state == "unavailable" and fact not in classification.get("confirmed", ())]
    handoff["unavailable_facts"] = unavailable
    handoff["ambiguous_facts"] = [fact for fact, state in availability.items()
                                  if state == "ambiguous" and fact not in classification.get("confirmed", ())]
    handoff["clarification_request"] = clarification_request(
        classification, question=question, unavailable_facts=unavailable,
    )
    understanding = cleaned.get("query_understanding") or {}
    from app.rag.steps.scope import normalize_query_scope

    current = normalize_query_scope(cleaned["original"]) if cleaned.get("history_dependent") and cleaned.get("original") else understanding
    protected = bool(
        cleaned.get("as_of_date") or understanding.get("as_of_date")
        or any(understanding.get(key) for key in (
            "comparison_query", "amendment_query", "source_provisions",
            "target_provisions", "document_references",
        ))
        or understanding.get("requested_capability") not in (None, "QUOTATION_ONLY")
        or len(current.get("query_aspects") or []) > 1
        or (cleaned.get("expansion_hint") == "list_view" and cleaned.get("answer_request") != "personal_penalty")
    )
    if not protected:
        handoff["answer_request"] = cleaned.get("answer_request")
        if not handoff["answer_request"] and cleaned.get("intent") == "penalty_lookup":
            handoff["answer_request"] = "penalty"
        handoff["measurement"] = cleaned.get("retrieval_measurement") or cleaned.get("application_measurement") or ""
    if cleaned.get("retrieval_topic"):
        handoff["retrieval_topic"] = cleaned["retrieval_topic"]
    return handoff


def build_legal_context(
    *,
    question: str,
    cleaned: dict[str, Any],
    retrieved_blocks: list[dict[str, Any]],
    retrieval_query: str | None = None,
    max_evidence: int = 10,
) -> LegalContext:
    """Build LegalContext (B5 official output) từ:
        - `question`              : raw user query (từ B1)
        - `cleaned`               : B2 output (cleaned_query, intent, retrieval_policy,
                                     resolved_query, history_dependent, missing_facts)
        - `retrieved_blocks`      : B4 output (list[dict], có thêm is_active,
                                     expansion_kind, expanded_from)
        - `retrieval_query`       : B3 enriched query (mặc định = cleaned_query + terms)
        - `max_evidence`          : cap số evidence cho B6 context window

    Returns:
        LegalContext (Pydantic). Gồm:
            - request     (echo từ B2/B3 + retrieval_policy + history fields)
            - evidence[]  (structured source of truth + status + expansion fields)
            - hierarchy   (group theo Document→Chapter→Article→Clause + expansion markers)
            - formatted_context (LLM-ready string, reuse build_context_for_llm)
            - citations[] (1-1 với evidence, có FK evidence_id)
            - stats       (cho B7 + debug, bao gồm retrieval_policy echo)

    Lưu ý:
        - Hàm này KHÔNG gọi LLM, KHÔNG retrieval.
        - `formatted_context` dùng cùng format cũ trên evidence đã giữ,
          cùng thứ tự citations/sources.
        - `evidence` và `citations` derive từ B4 block + dedup theo stable_id.
    """
    # ===== Build RequestInfo (đã có policy + history_dependent) =====
    key_terms = list(cleaned.get("key_legal_terms") or [])
    resolved_q = str(
        cleaned.get("resolved_query")
        or cleaned.get("cleaned_query")
        or question
        or ""
    )
    normalized = str(cleaned.get("cleaned_query") or resolved_q or question or "")
    if retrieval_query is None:
        if key_terms:
            retrieval_query = f"{normalized}\nThuật ngữ: {' '.join(key_terms[:5])}"
        else:
            retrieval_query = normalized

    # Policy + history fields (mặc định rỗng nếu B2 không truyền)
    retrieval_policy = cleaned.get("retrieval_policy") or {}
    history_dependent = bool(cleaned.get("history_dependent", False))

    request = RequestInfo(
        original_query=str(question or ""),
        normalized_query=normalized,
        retrieval_query=retrieval_query,
        language="vi",
        intent=str(cleaned.get("intent") or "general_info"),
        legal_domain=str(cleaned.get("legal_domain") or ""),
        key_terms=key_terms,
        resolved_query=resolved_q,
        history_dependent=history_dependent,
        retrieval_policy=retrieval_policy,
        # --- TASK07G4O A3: grounding handoff B2 -> B6 ---
        grounding=_build_grounding(cleaned),
        missing_fact_classification=dict(cleaned.get("missing_fact_classification") or {}),
        vehicle_scope=dict(cleaned.get("vehicle_scope") or {}),
    )

    integrity_drops = []
    prepared = []
    # --- TASK07G4P2: readiness gate (defence in depth) -------------------
    # B4 already refuses a candidate whose document is not READY /
    # DEMO_READY in MongoDB. B5 re-checks it, because B5 is the last
    # boundary before the evidence is handed to the LLM: a block that
    # reached B5 through any other route (a cached replay, a direct
    # builder call, a future channel) is refused here as well.
    try:
        from app.rag.readiness import get_readiness_gate

        _b5_gate = get_readiness_gate()
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("[Readiness] Gate unavailable at B5, refusing evidence: %s", exc)
        _b5_gate = None

    for block in retrieved_blocks:
        if _b5_gate is None:
            integrity_drops.append({"id": block.get("vector_id"), "reason": "READINESS_GATE_UNAVAILABLE"})
            continue
        owner = block.get("law_document_id") or (block.get("pinecone_meta") or {}).get("document_id")
        # Leave missing owners to the existing source-identity diagnostics.
        if owner:
            try:
                allowed, reason = _b5_gate.admits(owner)
            except Exception:
                allowed, reason = False, "READINESS_CHECK_FAILED"
            if not allowed:
                integrity_drops.append({"id": block.get("vector_id"), "reason": "DOCUMENT_NOT_READY", "detail": reason})
                continue
        if (block.get("pinecone_meta") or {}).get("metadata_truncated") is True and block.get("text_source") != "neo4j":
            integrity_drops.append({"id": block.get("vector_id"), "reason": "TRUNCATED_METADATA_UNVERIFIED"})
        else:
            prepared.append(prepare_block(block))
    references = set()
    for b in prepared:
        if b.get("expansion_kind", "anchor") == "anchor":
            doc = b.get("law_document_id") or (b.get("pinecone_meta") or {}).get("document_id")
            for clause, article in re.findall(r"khoản\s+(\d+\w*)\s+(?:của\s+)?Điều\s+(\d+\w*)\b(?!\s+(?:của\s+)?(?:Luật\b|(?:Nghị định|Thông tư)\s+(?:số\s+)?\d))", b.get("context_block") or "", re.IGNORECASE):
                references.add((doc, article, clause))
    for b in prepared:
        doc = b.get("law_document_id") or (b.get("pinecone_meta") or {}).get("document_id")
        b["dependency_required"] = (doc, str(b.get("article_number") or ""), str(b.get("clause_number") or "")) in references
    prepared, selection = select_order(prepared, cleaned)
    from app.rag.granular import select_granular
    from app.rag.steps.generator import SOFT_CONTEXT_LIMIT
    prepared = select_granular(prepared, cleaned, question, selection, max_evidence, SOFT_CONTEXT_LIMIT)
    builder = LegalContextBuilder(max_evidence=max_evidence)
    context = builder.build(
        request=request,
        retrieved_blocks=prepared,
    )
    if any(b.get("granular") for b in prepared):
        context.stats["b4_count"] = len(retrieved_blocks)
    if integrity_drops:
        context.stats["b4_count"] = len(retrieved_blocks)
        context.stats["text_integrity_dropped"] = integrity_drops
    trace = cleaned.get("retrieval_trace") or {}
    if trace:
        # Keep integrity/pruning rejection reasons even when no evidence remains.
        context.stats["retrieval_trace"] = trace
        context.stats["status_filter"] = trace.get("status_filter") or {
            "required": bool(retrieval_policy.get("filters", {}).get("require_active", False)),
            "before": 0, "after": 0, "dropped": [], "states": {},
        }
    annotate_amendments(context)

    # --- TASK07G4O A4: record the documents that are NOT in the corpus ---
    #
    # A comparison / consolidation request can name several documents while
    # only some of them are ingested (e.g. NĐ 151 and NĐ 236 present,
    # NĐ 184 not imported yet). The retrieval scope now keeps the resolved
    # documents in that situation, so B5 must carry the gap forward: the
    # answer may cite what IS present, but it must say that the
    # consolidation is incomplete.
    scope_info = (trace.get("scope") or {}) if isinstance(trace, dict) else {}
    missing_docs = scope_info.get("missing_document_references") or []
    if missing_docs:
        context.stats["missing_document_references"] = missing_docs
        context.stats["partial_corpus_coverage"] = True

    aspect_cov = _evaluate_aspect_coverage(cleaned, context)
    if aspect_cov is not None:
        context.stats["aspect_coverage"] = aspect_cov
    cat_snap = trace.get("catalog_snapshot")
    if cat_snap or any(ev.metadata.get("catalog_snapshot") or ev.metadata.get("source_role") for ev in context.evidence):
        context.stats["catalog_snapshot"] = cat_snap
        context.stats["unified_provenance"] = _build_unified_provenance(context, cat_snap)
    if retrieved_blocks or selection['unresolved']:
        finish_selection(context, selection)
    if selection['redundant']:
        context.stats.setdefault('dropped', []).extend(selection['redundant'])
    context.formatted_context = _format_context_blocks([ev.metadata for ev in context.evidence])
    return context
