"""Internal read-only preview. Not registered with FastAPI or the serving RagEngine."""
import re
from types import SimpleNamespace
from uuid import UUID

from app.core.models import SourceItem
from app.rag.context import MAX_ARTICLE_TEXT_CHARS, build_citation, build_llm_context
from app.rag.revision_preview_store import digest, physical_id, read_revision, require
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.context_builder import build_legal_context, build_sources_from_legal_context
from app.rag.steps.embedding import build_embedding_text
from app.rag.steps.generator import step_generate_answer
from app.rag.steps.source_lookup import (
    _GENERAL_COMMENCEMENT,
    allow_status,
    asks_current_applicability,
    mark_source_only,
    source_reading,
)


def proof_edges(root, revision):
    """Expose writer-verified outgoing references only. Their targets are outside this single-revision preview."""
    edges = {}
    form = root["manifest_metadata"]
    proofs = root["amendment_proofs"]
    require(isinstance(proofs, list) and (form["document_type"] == "AMENDMENT" or not proofs), "PROOF_ROLE")
    target_pins = dict(form.get("target_revisions") or {})
    if form.get("amends_document_id") and form.get("amends_revision_id"):
        target_pins.setdefault(form["amends_document_id"], form["amends_revision_id"])
    for proof in proofs:
        if proof["status"] != "valid":
            continue
        target = (proof.get("target_endpoint") or {}).get("document_id")
        pin = target_pins.get(target) or (form.get("amends_revision_id") if target == form.get("amends_document_id") else None)
        require(pin and str(UUID(pin)) == pin and proof.get("target_revision") == pin
                and re.fullmatch(r"[a-f0-9]{64}", proof.get("target_document_sha256") or "")
                and not proof["codes"] and target and target != root["id"]
                and proof["target_endpoint"]["document_id"] == target and proof["source_endpoint"]["document_id"] == root["id"]
                and proof["source"] and proof["target"] and proof["operation"] in ("AMENDS","ADDS","REPLACES","REPEALS"),
                "AMENDMENT_PROOF")
        # The legacy edge schema asserts a whole-unit change. Keep narrower proof in the receipt.
        if proof.get("profile") == "scoped-v1" and proof["kind"] not in {"REPLACE_UNIT", "REPEAL_UNIT"}:
            continue
        relation = dict(source_id=proof["source"], source_document_id=root["id"],
            target_id=proof["target"], target_document_id=target, type=proof["operation"],
            reason=proof["instruction"] or "", source_revision=revision, target_revision=pin,
            target_document_sha256=proof["target_document_sha256"], verification="G3R_PINNED_ENDPOINTS")
        outgoing = edges.setdefault(proof["source"], [])
        if relation not in outgoing:
            outgoing.append(relation)
    return edges


def comparison_passage(row):
    """Render the legal unit and its address; descriptive headers remain in source metadata."""
    return build_llm_context(dict(row, document_title=None, chapter_number=None,
                                  document_issuing_authority=None, document_date_enacted=None,
                                  document_date_effective=None, forward_amendments=[], backward_amendments=[]))


def b4_block(snapshot, uid, score, edges, document_hash, *, comparison=False):
    root = snapshot["root"]
    chapter, article, clause = snapshot["units"][uid]
    owner, revision = root["id"], snapshot["revision"]
    points = [dict(p, clause=c["number"]) for c in article["clauses"] for p in c["points"]]
    clause_id = clause["id"] if clause else ""
    meta = dict(document_id=owner, chapter_id=chapter["id"], article_id=article["id"], clause_id=clause_id,
                raw_node_id=uid, type="clause" if clause else "article", source_version=revision,
                source_json_sha256=document_hash)
    row = dict(document_type=root["type"], document_number=root["number"], document_title=root["title"],
               document_issuing_authority=root["issuing_authority"], document_date_enacted=root["date_enacted"],
               document_date_effective=root["date_effective"], chapter_number=chapter["number"],
               chapter_title=chapter["title"], article_number=article["number"], article_title=article["title"],
               article_text=article["text"], clause_number=clause["number"] if clause else "",
               clause_text=clause["text"] if clause else "", clause_points=clause["points"] if clause else [],
               article_clauses=[] if clause else article["clauses"], article_points=[] if clause else points)
    # A proof alone must not insert a target passage or an extra citation into a single-revision prompt.
    represented = [uid]
    if not clause:
        represented.extend(c["id"] for c in article["clauses"])
    represented.extend(p["id"] for p in row["clause_points"] or row["article_points"])
    relations = [edge for legal_id in represented for edge in edges.get(legal_id, [])]
    return dict(**row, type=meta["type"], score=score, pinecone_score=score, law_document_id=owner,
                law_document_number=root["number"], law_document_type=root["type"], law_title=root["title"],
                law_date_enacted=root["date_enacted"], law_date_effective=root["date_effective"],
                law_issuing_authority=root["issuing_authority"], source_version=revision,
                source_json_sha256=document_hash, section_id=article["section_id"], pinecone_meta=meta,
                vector_id=physical_id(revision, uid), text_source="neo4j",
                context_block=comparison_passage(row) if comparison else build_llm_context(row),
                related_amendments=relations, citation=build_citation(row), expansion_kind="anchor",
                text_integrity={"display_truncated": not clause and len(article["text"]) > MAX_ARTICLE_TEXT_CHARS},
                is_active=False, verification_state={"unknown":"unknown", "expired":"inactive",
                                                      "partial_expired":"partial"}[root["status"]])


def preview_revision(*, question, law_id, revision_id, principal, collection, driver, pc,
                     database, index_name, top_k=8, release_readback=False):
    """Trusted harness entry. Uses the configured pinned local encoder and read-only staging clients."""
    require(bool(question.strip()), "EMPTY_QUESTION")
    cleaned = step_clean_query(None, question)
    text = build_embedding_text(cleaned)
    snapshot = read_revision(collection, driver, pc, law_id=law_id, revision_id=revision_id, principal=principal,
                             database=database, index_name=index_name, query_text=text, top_k=top_k,
                             release_readback=release_readback)
    reconstructed, blocks = revision_blocks(snapshot, cleaned, question)
    root = snapshot["root"]
    context = build_legal_context(question=question, cleaned=cleaned, retrieved_blocks=blocks, retrieval_query=text)
    messages = []
    def capture(prompt):
        messages.extend({"role": m.type, "content": m.content} for m in prompt)
        return SimpleNamespace(content="Internal preview capture.")
    step_generate_answer(SimpleNamespace(invoke=capture), question, context.formatted_context, legal_context=context)
    sources = [SourceItem(**s).model_dump() for s in build_sources_from_legal_context(context)]
    result = dict(law_id=law_id, revision_id=revision_id, namespace=snapshot["namespace"], writer_plan=snapshot["writer_plan"],
                embedding=snapshot["embedding"],
                reconstructed=reconstructed, query=cleaned, matches=snapshot["matches"], proofs=root["amendment_proofs"],
                blocks=blocks, legal_context=context.model_dump(), receipt=context.stats["b6_admission"],
                messages=messages, sources=sources)
    if release_readback:
        result["readback"] = snapshot["readback"]
    return result


def _resolve_unit_id(units, raw_id):
    if raw_id in units:
        return raw_id
    for uid, (_, _, clause) in units.items():
        if clause and any(p.get("id") == raw_id for p in clause.get("points") or []):
            return uid
    return None


def _select_documentary_units(snapshot, understanding, query_text):
    units = snapshot["units"]
    selected = []
    if understanding.get("asks_scope_metadata"):
        for uid, (_, article, clause) in units.items():
            if clause is None and (
                "phạm vi điều chỉnh" in (article.get("title") or "").casefold()
            ):
                if uid not in selected:
                    selected.append(uid)
    asks_date = bool(
        understanding.get("asks_written_effective_date")
        or re.search(r"\bcó\s+giới\s+hạn\s+nào\b", query_text or "", re.I)
    )
    if asks_date:
        referenced_articles = {
            str(p["article_number"]).casefold()
            for p in (understanding.get("source_provisions") or []) + (understanding.get("target_provisions") or [])
            if p.get("article_number")
        }
        asks_limitation = bool(re.search(r"\b(?:hết\s+hiệu\s+lực|giới\s+hạn|ngoại\s+lệ)\b", query_text or "", re.I))
        for uid, (_, article, clause) in units.items():
            if not clause:
                continue
            body = clause.get("text") or ""
            if re.match(_GENERAL_COMMENCEMENT, body):
                if uid not in selected:
                    selected.append(uid)
                continue
            if "hiệu lực" in body.casefold() and (asks_limitation or referenced_articles):
                mentions_ref = any(
                    re.search(rf"\bđiều\s+{re.escape(anum)}\b", body, re.I)
                    for anum in referenced_articles
                )
                has_date = bool(re.search(r"\bngày\s+\d{1,2}\s+tháng\s+\d{1,2}\s+năm\s+\d{4}\b", body, re.I))
                if mentions_ref or (asks_limitation and has_date):
                    if uid not in selected:
                        selected.append(uid)
    return selected


def revision_blocks(
    snapshot,
    cleaned,
    question,
    *,
    reviewed_quotation=False,
    unified_mode=None,
    extra_unit_ids=None,
    scoped_proofs_by_unit=None,
    verified_target_docs=None,
    catalog_snapshot=None,
):
    """Build B4 blocks from a verified partition, preserving documentary status gates."""
    revision_id = snapshot["revision"]
    root = snapshot["root"]
    understanding = cleaned["query_understanding"]
    # Check explicit document references inside the pin, with no global resolver.
    for ref in understanding["document_references"]:
        number = root["number"].replace(" ", "").casefold()
        stated = re.sub(r"^\D+", "", ref["literal"]).replace(" ", "").casefold()
        type_ok = (
            ref["document_type"] in ("văn bản", root["type"].casefold())
            if unified_mode is not None
            else root["type"].casefold() == ref["document_type"]
        )
        require(type_ok and (number == stated or number.startswith(stated + "/")),
                "QUESTION_OUTSIDE_PIN")
    extra = {"schema_version","original_files","manifest_metadata","declared_status","amendment_proofs","chapters"}
    reconstructed = dict(schema_version=root["schema_version"], document={k:v for k,v in root.items() if k not in extra},
                         chapters=root["chapters"])
    fingerprint = digest(reconstructed)
    edges = proof_edges(root, revision_id)
    blocks, dropped = [], []
    matches = list(snapshot["matches"])
    provisions = understanding["source_provisions"]

    if unified_mode is None:
        if provisions:
            # A direct address is a graph lookup. Vector top-k alone is incomplete.
            # Only search units already authenticated against this revision's inventory.
            exact = []
            for uid, (_, article, clause) in snapshot["units"].items():
                for provision in provisions:
                    if str(article["number"]).casefold() != provision["article_number"]:
                        continue
                    clause_number = provision.get("clause_number")
                    point_number = provision.get("point_number")
                    if clause_number:
                        if not clause or str(clause["number"]).casefold() != clause_number:
                            continue
                    elif clause or point_number:
                        continue
                    if point_number and not any(str(p["number"]).casefold() == point_number for p in clause["points"]):
                        continue
                    exact.append(uid)
                    break
            scores = dict(matches)
            matches = [(uid, scores.get(uid, 0.0)) for uid in exact] + [
                hit for hit in matches if hit[0] not in exact]
        for uid, score in matches:
            block = b4_block(snapshot, uid, score, edges, fingerprint)
            provisions = understanding["source_provisions"]
            if provisions and not any(
                str(block["article_number"]).casefold() == p["article_number"]
                and (not p["clause_number"] or str(block["clause_number"]).casefold() == p["clause_number"])
                and (not p["point_number"] or any(str(point["number"]).casefold() == p["point_number"]
                                                  for point in block["clause_points"]))
                for p in provisions
            ):
                dropped.append({"id": uid, "reason": "OUTSIDE_REQUESTED_PROVISION"})
                continue
            if reviewed_quotation:
                # Called only by the pinned local catalog after exact quotation scope and review checks.
                mark_source_only(block, cleaned.get("as_of_date"))
                block["related_amendments"] = []
                block["context_block"] = ("[Chỉ trích nguyên văn. Chưa xác minh hiệu lực điều khoản; "
                                          "không kết luận quy định đang áp dụng.]\n" + block["context_block"])
                blocks.append(block)
            elif allow_status(block, True, source_reading(cleaned, question), cleaned.get("as_of_date")):
                blocks.append(block)
            else:
                dropped.append({"id": uid, "reason": "STATUS_" + block["verification_state"].upper()})
        cleaned["retrieval_trace"] = {"status_filter": {"required": True, "before":len(matches),
                                      "after":len(blocks), "dropped":dropped}}
        return reconstructed, blocks

    # Unified retrieval mode (QUOTATION_ONLY, SCOPED_COMPARISON, ORIGINAL_PUBLISHED)
    exact = []
    for uid, (_, article, clause) in snapshot["units"].items():
        for provision in provisions:
            if str(article["number"]).casefold() != provision["article_number"]:
                continue
            clause_number = provision.get("clause_number")
            point_number = provision.get("point_number")
            if clause_number:
                if not clause or str(clause["number"]).casefold() != clause_number:
                    continue
            elif clause or point_number:
                continue
            if point_number and not any(str(p["number"]).casefold() == point_number for p in clause["points"]):
                continue
            if uid not in exact:
                exact.append(uid)
            break

    doc_units = _select_documentary_units(snapshot, understanding, question)
    for uid in doc_units:
        if uid not in exact:
            exact.append(uid)

    resolved_extra = []
    for raw_uid in extra_unit_ids or []:
        mapped = _resolve_unit_id(snapshot["units"], raw_uid)
        if mapped and mapped not in resolved_extra:
            resolved_extra.append(mapped)
        if mapped and mapped not in exact:
            exact.append(mapped)

    scores = dict(matches)
    if exact:
        matches = [(uid, scores.get(uid, 0.0)) for uid in exact] + [
            hit for hit in matches if hit[0] not in exact
        ]

    strict_addressed = bool(provisions or resolved_extra or doc_units)
    proofs_map = scoped_proofs_by_unit or {}
    allowed_targets = set(verified_target_docs or ())
    asks_applicability = asks_current_applicability(
        f"{question}\n{cleaned.get('original') or ''}"
    ) or bool(cleaned.get("as_of_date"))

    for uid, score in matches:
        if strict_addressed and uid not in exact:
            dropped.append({"id": uid, "reason": "OUTSIDE_REQUESTED_PROVISION"})
            continue
        block = b4_block(snapshot, uid, score, edges, fingerprint, comparison=unified_mode == "SCOPED_COMPARISON")
        block["catalog_snapshot"] = catalog_snapshot
        block["query_reference_match"] = uid in exact
        if unified_mode == "QUOTATION_ONLY":
            mark_source_only(block, cleaned.get("as_of_date"))
            block["related_amendments"] = []
            block["source_role"] = "quotation_only"
            block["capability_restriction"] = "QUOTATION_ONLY"
            if uid in doc_units and understanding.get("asks_written_effective_date"):
                block["written_effective_date_only"] = True
            block["context_block"] = (
                "[Chỉ trích nguyên văn. Chưa xác minh hiệu lực điều khoản; "
                "không kết luận quy định đang áp dụng.]\n" + block["context_block"]
            )
            blocks.append(block)
        elif unified_mode == "SCOPED_COMPARISON":
            mark_source_only(block, cleaned.get("as_of_date"))
            unit_proofs = proofs_map.get(uid) or []
            block["related_amendments"] = [
                edge for edge in block.get("related_amendments") or []
                if edge.get("target_document_id") in allowed_targets
            ]
            if unit_proofs:
                block["source_role"] = "amendment_source"
                block["capability_restriction"] = "SCOPED_AMENDMENT_COMPARISON"
                block["verified_proof_endpoint"] = True
                if unit_proofs:
                    block["scoped_amendment_proofs"] = unit_proofs
                block["context_block"] = (
                    "[Đối chiếu sửa đổi cục bộ (LOCAL_TEST). Chưa xác minh hiệu lực điều khoản; "
                    "không kết luận quy định đang áp dụng.]\n" + block["context_block"]
                )
            else:
                block["source_role"] = "quotation_only"
                block["capability_restriction"] = "QUOTATION_ONLY"
                if uid in doc_units and understanding.get("asks_written_effective_date"):
                    block["written_effective_date_only"] = True
                block["related_amendments"] = []
                block["context_block"] = (
                    "[Chỉ trích nguyên văn. Chưa xác minh hiệu lực điều khoản; "
                    "không kết luận quy định đang áp dụng.]\n" + block["context_block"]
                )
            blocks.append(block)
        elif unified_mode == "ORIGINAL_PUBLISHED":
            if asks_applicability:
                if allow_status(block, True, False, cleaned.get("as_of_date")):
                    block["source_role"] = "original_source"
                    blocks.append(block)
                else:
                    dropped.append({"id": uid, "reason": "STATUS_" + block["verification_state"].upper()})
            else:
                mark_source_only(block, cleaned.get("as_of_date"))
                block["source_role"] = "original_source" if block.get("is_active") else "quotation_only"
                block["capability_restriction"] = "PUBLISHED_CANDIDATE_SOURCE_ONLY"
                blocks.append(block)
        else:
            dropped.append({"id": uid, "reason": "UNSUPPORTED_UNIFIED_MODE"})

    cleaned["retrieval_trace"] = {
        "status_filter": {
            "required": True,
            "before": len(matches),
            "after": len(blocks),
            "dropped": dropped,
        }
    }
    return reconstructed, blocks
