"""Operator-installed revision reader for an isolated catalog; public serving has no default catalog."""
from copy import deepcopy
import re

from app.rag.context import (
    MAX_ARTICLE_TEXT_CHARS,
    NEO4J_CONTEXT_BATCH_QUERY,
    build_citation,
    collect_amendments,
)
from app.rag.catalog_adapter import approval_fingerprint
from app.rag.provenance import revision_artifact
from app.rag.revision_preview import _resolve_unit_id, b4_block, comparison_passage, proof_edges, revision_blocks
from app.rag.revision_preview_identity import PreviewError
from app.rag.revision_preview_store import digest, read_revision, require
from app.rag.steps.embedding import build_embedding_text, step_embed_cleaned_query, step_embed_question
from app.rag.steps.lexical import query_tokens
from app.rag.steps.retrieval import step_retrieve_hybrid
from app.rag.steps.scope import DOCUMENT_RESOLUTION, PROVISION_LOOKUP, normalize_query_scope
from app.rag.steps.source_lookup import _AMENDMENT_PAIR, asks_current_applicability, mark_source_only


def covers(route, reference):
    number = route["number"].replace(" ", "").casefold()
    raw_lit = (reference.get("literal") or "").strip()
    stated = re.sub(r"^\D+", "", raw_lit).replace(" ", "").casefold()
    ref_type = (reference.get("document_type") or "").casefold()
    type_ok = ref_type == "văn bản" or route["type"].casefold() == ref_type
    if not type_ok or not stated:
        return False
    return number == stated or number.startswith(stated + "/")


def explicit_quote(cleaned, route):
    """Only a complete request to quote one addressed unit of this exact reviewed instrument."""
    question = " ".join((cleaned.get("original") or "").split())
    level = r"(?:(?:điểm (?P<point>[a-zđ]) )?khoản (?P<clause>\d+[a-z]?) )?điều (?P<article>\d+[a-z]?)"
    owner = re.escape(route["type"]) + r" (?:số )?" + re.escape(route["number"])
    match = re.fullmatch(r"(?:hãy )?(?:trích|đọc) nguyên văn " + level + r" (?:của )?" + owner + r"[.?!]?",
                         question, re.I)
    provisions = cleaned["query_understanding"]["source_provisions"]
    return bool(match and len(provisions) == 1 and all(
        (provisions[0].get(key + "_number") or "").casefold() == (value or "").casefold()
        for key, value in match.groupdict().items()))


_FORBIDDEN_FOR_QUOTATION_RE = re.compile(
    r"\b(?:phạt\s+bao\s+nhiêu|mức\s+phạt|bị\s+phạt|xử\s+phạt\s+thế\s+nào|tôi\s+bị|có\s+vi\s+phạm)\b",
    re.I,
)


def documentary_quotation_allowed(cleaned, route, route_refs, local_provisions):
    """Capability A gate: verbatim quotation, scope/metadata, or literal written effective date only."""
    if not route_refs:
        return False
    if len((cleaned.get("query_understanding") or {}).get("document_references") or []) == 1:
        local_check = {
            "original": cleaned.get("original") or "",
            "query_understanding": {"source_provisions": local_provisions},
        }
        if explicit_quote(local_check, route):
            return True

    q_full = f"{cleaned.get('resolved_query') or ''}\n{cleaned.get('original') or ''}"
    understanding = cleaned.get("query_understanding") or {}
    if (
        asks_current_applicability(q_full)
        or cleaned.get("as_of_date")
        or understanding.get("requested_capability") != "QUOTATION_ONLY"
        or understanding.get("amendment_query")
        or understanding.get("comparison_query")
        or _FORBIDDEN_FOR_QUOTATION_RE.search(q_full)
    ):
        return False

    has_explicit_verbatim = bool(re.search(r"\b(?:trích|đọc|nêu)\s+nguyên\s+văn\b", q_full, re.I))
    if has_explicit_verbatim and local_provisions:
        return True
    if understanding.get("asks_scope_metadata") and len(understanding.get("document_references") or []) == 1:
        return True
    if (
        (understanding.get("asks_written_effective_date") or re.search(r"\bcó\s+giới\s+hạn\s+nào\b", q_full, re.I))
        and len(understanding.get("document_references") or []) == 1
    ):
        return True
    return False


def _summarize_observed_comparison(law_id, revision_id, proofs):
    targets = {}
    for p in proofs or []:
        if p.get("profile") == "scoped-v1" and p.get("status") == "valid":
            t_doc = (p.get("target_endpoint") or {}).get("document_id")
            if not t_doc:
                continue
            entry = targets.setdefault(t_doc, {
                "target_revision": p.get("target_revision"),
                "target_document_sha256": p.get("target_document_sha256"),
                "proof_digests": [],
            })
            require(
                entry["target_revision"] == p.get("target_revision")
                and entry["target_document_sha256"] == p.get("target_document_sha256"),
                "CAPABILITY_OR_PROOF_TAMPERED",
            )
            entry["proof_digests"].append(digest([law_id, revision_id, p]))
    for entry in targets.values():
        entry["proof_digests"] = sorted(entry["proof_digests"])
    return dict(sorted(targets.items()))


def _matches_proof_before(ctx, proof):
    expected = proof.get("before")
    if not isinstance(expected, str) or not expected:
        return False
    kind = proof.get("kind")
    scope = proof.get("scope") or {}
    target_id = proof.get("target")
    if kind == "RENAME_ARTICLE":
        return (ctx.get("article_title") or "") == expected
    if scope.get("point"):
        pts = [p for p in ctx.get("clause_points") or [] if isinstance(p, dict)]
        for pt in pts:
            if pt.get("id") == target_id and str(pt.get("number") or "").casefold() == str(scope["point"]).casefold():
                if (pt.get("text") or "") == expected:
                    return True
        return False
    if scope.get("clause"):
        pts = [p for p in (ctx.get("clause_points") or []) if isinstance(p, dict)]
        c_text = ctx.get("clause_text") or ""
        joined = "\n".join(x for x in [c_text, *(f"{p['number']}) {p['text']}" for p in pts)] if x)
        return expected == joined
    a_text = ctx.get("article_text") or ""
    a_title = ctx.get("article_title") or ""
    a_num = ctx.get("article_number") or ""
    pts_by_c = {}
    for p in (ctx.get("article_points") or []):
        if isinstance(p, dict):
            pts_by_c.setdefault(p.get("clause_id"), []).append(p)
    c_lines = []
    for c in (ctx.get("article_clauses") or []):
        if isinstance(c, dict):
            sub = "\n".join(
                x for x in [
                    c.get("text") or "",
                    *(f"{p['number']}) {p['text']}" for p in pts_by_c.get(c.get("id"), [])),
                ] if x
            )
            c_lines.append(f"{c['number']}. {sub}" if sub else f"{c['number']}.")
    joined_clauses = "\n".join(c_lines)
    candidates = {
        a_text,
        joined_clauses,
        f"{a_title}\n{a_text}".strip(),
        f"Điều {a_num}. {a_title}\n{a_text}".strip(),
    }
    return expected in candidates


def _legacy_block_from_ctx(ctx, *, source_role, capability_restriction, as_of_date, extra_edges=None):
    clause_id = ctx.get("clause_id") or ""
    doc_id = ctx.get("document_id") or ""
    article_id = ctx.get("article_id") or ""
    node_id = clause_id or article_id
    meta = {
        "document_id": doc_id,
        "chapter_id": ctx.get("chapter_id"),
        "article_id": article_id,
        "clause_id": clause_id or None,
        "raw_node_id": node_id,
        "type": "clause" if clause_id else "article",
        "retrieval_channel": "reference",
    }
    for k in ("source_version", "source_json_sha256", "source_artifact", "source_doc_sha256"):
        if ctx.get(k):
            meta[k] = ctx[k]
    rels = collect_amendments(ctx)
    for edge in extra_edges or []:
        if edge not in rels:
            rels.append(edge)
    block = {
        "score": 1.0,
        "pinecone_score": 1.0,
        "boosted": False,
        "vector_id": f"verified-target:{node_id}",
        "retrieval_channels": ["reference"],
        "source_vector_ids": [f"verified-target:{node_id}"],
        "amendments_truncated": bool(ctx.get("amendments_truncated")),
        "type": meta["type"],
        "citation": build_citation(ctx),
        "context_block": comparison_passage(ctx),
        "enrichment_missing": False,
        "text_source": "neo4j",
        "text_integrity": {
            "completeness": "graph_text",
            "display_truncated": not bool(ctx.get("clause_number")) and len(ctx.get("article_text") or "") > MAX_ARTICLE_TEXT_CHARS,
            "source_hash_comparison": "verified_amendment_before" if extra_edges else "graph_readback",
            "source_json_sha256": ctx.get("source_json_sha256"),
            "raw_node_id": node_id,
        },
        "law_document_type": ctx.get("document_type") or "",
        "law_document_number": ctx.get("document_number") or "",
        "law_document_id": doc_id,
        "law_title": ctx.get("document_title") or "",
        "law_date_enacted": ctx.get("document_date_enacted") or "",
        "law_date_effective": ctx.get("document_date_effective") or "",
        "law_issuing_authority": ctx.get("document_issuing_authority") or "",
        "chapter_number": str(ctx.get("chapter_number") or ""),
        "chapter_title": ctx.get("chapter_title") or "",
        "article_number": str(ctx.get("article_number") or ""),
        "article_title": ctx.get("article_title") or "",
        "clause_number": str(ctx.get("clause_number") or ""),
        "clause_text": ctx.get("clause_text") or "",
        "article_text": ctx.get("article_text") or "",
        "article_clauses": [c for c in (ctx.get("article_clauses") or []) if c],
        "points_text": "",
        "clause_points": [p for p in (ctx.get("clause_points") or []) if p],
        "article_points": [p for p in (ctx.get("article_points") or []) if p],
        "related_amendments": rels,
        "pinecone_meta": meta,
        "source_version": ctx.get("source_version"),
        "source_json_sha256": ctx.get("source_json_sha256"),
        "source_artifact": ctx.get("source_artifact"),
        "source_doc_sha256": ctx.get("source_doc_sha256"),
        "is_active": False,
        "verification_state": {"partial_expired": "partial", "expired": "inactive", "active": "active"}.get(
            str(ctx.get("document_status") or "").casefold(), "unknown"),
        "effective_from": ctx.get("document_date_effective") or None,
        "effective_to": None,
        "expansion_kind": "anchor",
        "expanded_from": [],
        "query_reference_match": True,
        "query_title_match": False,
        "verified_proof_endpoint": True,
        "source_role": source_role,
        "capability_restriction": capability_restriction,
    }
    mark_source_only(block, as_of_date)
    return block


def _prov_matches_scope(prov, scope):
    if str(prov.get("article_number") or "").casefold() != str(scope.get("article") or "").casefold():
        return False
    if prov.get("clause_number") and str(prov["clause_number"]).casefold() != str(scope.get("clause") or "").casefold():
        return False
    if prov.get("point_number") and str(prov["point_number"]).casefold() != str(scope.get("point") or "").casefold():
        return False
    return True


def _prov_matches_source_id(prov, source_id):
    m = re.search(r"-A-(\d+[a-zđ]?)(?:-K(\d+[a-zđ]?))?(?:-P([a-zđ]))?$", source_id, re.I)
    if not m:
        return False
    art, cls, pt = m[1].casefold(), (m[2] or "").casefold(), (m[3] or "").casefold()
    if str(prov.get("article_number") or "").casefold() != art:
        return False
    if prov.get("clause_number") and str(prov["clause_number"]).casefold() != cls:
        return False
    if prov.get("point_number") and str(prov["point_number"]).casefold() != pt:
        return False
    return True


def _normalize_and_merge(legacy_blocks, revision_groups, top_k):
    """Normalize within-channel ranks before merging so heuristic legacy boosts never evict verified revisions."""
    all_channels = []
    if legacy_blocks:
        all_channels.append(("legacy", legacy_blocks))
    for law_id, rblocks in revision_groups:
        if rblocks:
            all_channels.append((f"revision:{law_id}", rblocks))
    if not all_channels:
        return []
    if len(all_channels) == 1 and all_channels[0][0] == "legacy":
        return legacy_blocks

    merged = []
    seen = set()
    for ch_name, ch_blocks in all_channels:
        ordered = sorted(
            ch_blocks,
            key=lambda b: (
                not bool(b.get("query_reference_match") or b.get("query_title_match") or b.get("verified_proof_endpoint")),
                b.get("expansion_kind", "anchor") != "anchor",
                -float(b.get("score") or 0.0),
            ),
        )
        for rank_idx, b in enumerate(ordered):
            meta = b.get("pinecone_meta") or {}
            doc_id = b.get("law_document_id") or meta.get("document_id") or ""
            rev_id = b.get("source_version") or meta.get("source_version") or "legacy"
            unit_id = meta.get("point_id") or meta.get("clause_id") or meta.get("article_id") or b.get("vector_id")
            dedup_key = (doc_id, rev_id, unit_id)
            if dedup_key in seen:
                continue
            seen.add(dedup_key)
            raw_cos = b.get("pinecone_score")
            bounded_cos = max(0.0, min(1.0, float(raw_cos))) if isinstance(raw_cos, (int, float)) else 0.0
            rrf = 1.0 / (1.0 + rank_idx)
            exact_flag = bool(b.get("query_reference_match") or b.get("query_title_match") or b.get("verified_proof_endpoint"))
            norm_score = (0.85 + 0.15 * rrf) if exact_flag else (0.15 * rrf + 0.85 * bounded_cos)
            item = dict(b)
            item["raw_channel_score"] = b.get("score", 0.0)
            item["retrieval_origin_channel"] = ch_name
            item["score"] = round(norm_score, 6)
            merged.append(item)

    merged.sort(
        key=lambda b: (
            bool(b.get("query_reference_match") or b.get("query_title_match") or b.get("verified_proof_endpoint")),
            b.get("expansion_kind", "anchor") == "anchor",
            float(b.get("score") or 0.0),
        ),
        reverse=True,
    )
    required_count = sum(
        1 for b in merged
        if b.get("query_reference_match") or b.get("query_title_match") or b.get("verified_proof_endpoint")
    )
    budget = max(top_k, min(14, max(required_count, len(legacy_blocks))))
    return merged[:budget]


class PublicationReader:
    def __init__(self, catalog, open_reads, *, trust_domain="LOCAL_TEST"):
        self.catalog = catalog
        self.open_reads = open_reads
        self.trust_domain = trust_domain

    def pin(self):
        key, node = self.catalog.pin()
        return RequestCatalog(key, deepcopy(node), self.open_reads, trust_domain=self.trust_domain)


class RequestCatalog:
    def __init__(self, key, node, open_reads, *, trust_domain="LOCAL_TEST"):
        self.snapshot_id = key
        self.revision_artifacts = {}
        self.generation = node["generation"]
        self.routes = deepcopy(node["routes"])
        self.open_reads = open_reads
        self.trust_domain = trust_domain

    def _has_neo_driver(self, engine):
        if engine is None or not hasattr(engine, "neo_session"):
            return False
        neo_client = getattr(engine, "_neo_client", None)
        if neo_client is not None and getattr(neo_client, "driver", "present") is None:
            return False
        return True

    def _resolve_unified_scope(self, engine, understanding):
        refs = understanding.get("document_references") or []
        if not refs:
            return {
                "resolved_by_ref": {},
                "catalog_laws": [],
                "legacy_laws": [],
                "unresolved": [],
                "ambiguous": [],
                "pending_targets": [],
                "backend_error": None,
            }

        cat_by_ref = {
            i: sorted({v["law"] for v in self.routes.values() if covers(v, ref)})
            for i, ref in enumerate(refs)
        }
        # Older callers may supply a complete designation only in the literal.
        need_legacy_lookup = any(not cat_by_ref[i] or (
            not ref.get("year") and not re.search(r"/\d{4}/", ref.get("literal") or "")
        ) for i, ref in enumerate(refs))
        leg_by_ref = {i: [] for i in range(len(refs))}
        if need_legacy_lookup:
            params = [{**r, "reference_index": i} for i, r in enumerate(refs)]
            try:
                if not self._has_neo_driver(engine):
                    raise ConnectionError("LEGACY_SCOPE_UNAVAILABLE")
                with engine.neo_session() as session:
                    rows = [dict(r) for r in session.run(DOCUMENT_RESOLUTION, references=params)]
                for i in range(len(refs)):
                    # Active published revision supersedes legacy version of the same law_id
                    leg_by_ref[i] = sorted({
                        r["document_id"]
                        for r in rows
                        if r.get("reference_index") == i and r.get("document_id") and r["document_id"] not in self.routes
                    })
            except Exception as exc:
                return {
                    "resolved_by_ref": {},
                    "catalog_laws": [],
                    "legacy_laws": [],
                    "unresolved": [],
                    "ambiguous": [],
                    "pending_targets": [],
                    "backend_error": type(exc).__name__,
                }

        all_pending = set()
        for r in self.routes.values():
            all_pending.update(r.get("pending_target_documents") or [])

        resolved_by_ref = {}
        unresolved = []
        ambiguous = []
        pending_hit = []
        for i, ref in enumerate(refs):
            combined = sorted(set(cat_by_ref[i]) | set(leg_by_ref[i]))
            resolved_by_ref[i] = combined
            if len(combined) > 1:
                ambiguous.append({**ref, "reference_index": i, "candidates": combined})
            elif not combined:
                # Check if this reference matches a known pending target number (e.g. 105/2015/NĐ-CP -> D105-2015-ND-CP)
                num_prefix = f"D{ref['number']}-" + (f"{ref['year']}-" if ref.get("year") else "")
                matched_pending = [pid for pid in all_pending if pid.upper().startswith(num_prefix.upper())]
                if matched_pending:
                    pending_hit.extend(matched_pending)
                unresolved.append({**ref, "reference_index": i})

        catalog_laws = sorted({
            law for ids in resolved_by_ref.values() if len(ids) == 1 for law in ids if law in self.routes
        })
        legacy_laws = sorted({
            law for ids in resolved_by_ref.values() if len(ids) == 1 for law in ids if law not in self.routes
        })
        understanding["source_document_ids"] = sorted({
            ids[0] for i, ids in resolved_by_ref.items()
            if len(ids) == 1 and refs[i].get("role") != "target"
        })
        understanding["target_document_ids"] = sorted({
            ids[0] for i, ids in resolved_by_ref.items()
            if len(ids) == 1 and refs[i].get("role") == "target"
        })
        if catalog_laws and not legacy_laws:
            understanding["identity_resolution"] = "RESOLVED_FROM_PINNED_CATALOG"
        elif catalog_laws and legacy_laws:
            understanding["identity_resolution"] = "RESOLVED_UNIFIED_CATALOG_AND_LEGACY"
        elif legacy_laws:
            understanding["identity_resolution"] = "RESOLVED_FROM_GRAPH"

        return {
            "resolved_by_ref": resolved_by_ref,
            "catalog_laws": catalog_laws,
            "legacy_laws": legacy_laws,
            "unresolved": unresolved,
            "ambiguous": ambiguous,
            "pending_targets": sorted(set(pending_hit)),
            "backend_error": None,
        }

    def embed(self, engine, cleaned):
        understanding = cleaned.setdefault(
            "query_understanding",
            normalize_query_scope(
                cleaned.get("resolved_query") or cleaned.get("original") or cleaned.get("cleaned_query") or ""
            ),
        )
        refs = understanding.get("document_references") or []
        if not refs:
            return step_embed_cleaned_query(engine, cleaned)
        unified = self._resolve_unified_scope(engine, understanding)
        cleaned["_unified_scope"] = unified
        return step_embed_question(engine, build_embedding_text(cleaned))

    def _open_verified_snapshot(self, route, cleaned, query_vector, top_k):
        if "approval_id" in route:
            require(
                isinstance(route["approval_id"], str)
                and route["approval_id"] == approval_fingerprint(route),
                "APPROVAL_IDENTITY_MISMATCH",
            )
        if self.trust_domain == "PRODUCTION":
            require(
                route.get("environment") == "PRODUCTION"
                and route.get("state") == "SEALED_VERIFIED",
                "UNAPPROVED_CATALOG_ROUTE",
            )
        else:
            require(
                route.get("environment") == "LOCAL_TEST"
                and route.get("state") == "VERIFIED_CANDIDATE",
                "UNAPPROVED_CATALOG_ROUTE",
            )
        with self.open_reads(route) as handles:
            snap = read_revision(
                handles.collection, handles.driver, handles.pc,
                law_id=route["law"], revision_id=route["revision"], principal=route["owner"],
                database=route["database"], index_name=route["index"],
                query_text=build_embedding_text(cleaned), top_k=min(max(top_k, 8), 32),
                release_readback=True, expected_query_vector=query_vector,
            )
        require(
            snap["writer_plan"] == route["plan"]
            and snap["readback"]["inventory"] == route["inventory"]
            and snap["readback"]["revision_sha256"] == route["revision_sha256"],
            "PUBLISHED_INVENTORY_CHANGED",
        )
        proofs = snap["root"]["amendment_proofs"]
        is_amendment = snap["root"]["manifest_metadata"]["document_type"] == "AMENDMENT"
        if is_amendment:
            allowed_uses = {"QUOTATION_ONLY", "SCOPED_COMPARISON"}
            require(
                route.get("amendment_use") in allowed_uses
                and proofs
                and digest(proofs) == route.get("proofs_sha256"),
                "SCOPED_AMENDMENT_REVIEW_REQUIRED",
            )
            caps = route.get("capabilities")
            if caps is not None:
                require(
                    caps in (["QUOTATION_ONLY"], ["QUOTATION_ONLY", "SCOPED_AMENDMENT_COMPARISON"]),
                    "UNSUPPORTED_AMENDMENT_CAPABILITY",
                )
            if "pending_targets_sha256" in route:
                observed_pending = sorted({
                    (p.get("target_endpoint") or {}).get("document_id")
                    for p in proofs
                    if p.get("profile") == "scoped-v1" and p["status"] == "unresolved"
                    and (
                        (set(p.get("codes") or []) <= {"TARGET_DOCUMENT_NOT_AVAILABLE", "TARGET_REVISION_REQUIRED"}
                         and bool(p.get("codes")))
                        or p.get("codes") == ["UNSUPPORTED_APPENDIX_OR_FORM_TARGET"]
                    )
                    and (p.get("target_endpoint") or {}).get("document_id")
                })
                require(
                    observed_pending == list(route.get("pending_target_documents") or [])
                    and digest(observed_pending) == route["pending_targets_sha256"],
                    "PENDING_TARGET_SCOPE_CHANGED",
                )
            if "SCOPED_AMENDMENT_COMPARISON" in (caps or []):
                require(
                    route.get("comparison_policy") == "LOCAL_TEST_SCOPED_COMPARISON_V1"
                    and route.get("conclusion_allowed") is False,
                    "CAPABILITY_OR_PROOF_TAMPERED",
                )
                observed_comp = _summarize_observed_comparison(route["law"], route["revision"], proofs)
                require(
                    observed_comp == route.get("verified_comparison_targets")
                    and digest(observed_comp) == route.get("verified_comparison_sha256"),
                    "CAPABILITY_OR_PROOF_TAMPERED",
                )
        else:
            require(not any(p["status"] == "valid" for p in proofs), "SCOPED_AMENDMENT_REVIEW_REQUIRED")
        return snap

    def _fetch_verified_target_block(self, engine, target_doc, proof, route, cleaned, query_vector, top_k, snap_cache):
        scope_parts = proof.get("scope") or {}
        rec_type = "REPEALED_BY" if proof.get("operation") == "REPEALS" else "AMENDED_BY"
        extra_edges = []
        if proof.get("kind") in {"REPLACE_UNIT", "REPEAL_UNIT"}:
            extra_edges.append({
                "type": rec_type,
                "source_id": str(proof["target"]),
                "source_document_id": str(target_doc),
                "target_id": str(proof["source"]),
                "target_document_id": str(route["law"]),
                "target_label": "Clause" if "-K" in str(proof["source"]) else "Article",
                "target_number": str(proof["source"]).split("-A-")[-1],
                "reason": str(proof.get("instruction") or ""),
            })

        if target_doc in self.routes:
            t_route = self.routes[target_doc]
            require(
                t_route["revision"] == proof["target_revision"]
                and t_route["document_sha256"] == proof["target_document_sha256"],
                "TARGET_REVISION_MISMATCH",
            )
            if target_doc not in snap_cache:
                snap_cache[target_doc] = self._open_verified_snapshot(t_route, cleaned, query_vector, top_k)
            t_snap = snap_cache[target_doc]
            t_uid = _resolve_unit_id(t_snap["units"], proof["target"])
            require(bool(t_uid), "TARGET_UNIT_MISSING_IN_REVISION")
            t_root = t_snap["root"]
            extra_keys = {"schema_version", "original_files", "manifest_metadata", "declared_status", "amendment_proofs", "chapters"}
            t_recon = dict(
                schema_version=t_root["schema_version"],
                document={k: v for k, v in t_root.items() if k not in extra_keys},
                chapters=t_root["chapters"],
            )
            t_fp = digest(t_recon)
            self.revision_artifacts[target_doc] = revision_artifact(t_recon, t_route)
            t_block = b4_block(t_snap, t_uid, 1.0, proof_edges(t_root, t_snap["revision"]), t_fp, comparison=True)
            require(_matches_proof_before(t_block, proof), "TARGET_CONTENT_DRIFT")
            mark_source_only(t_block, cleaned.get("as_of_date"))
            t_block["catalog_snapshot"] = self.snapshot_id
            t_block["query_reference_match"] = True
            t_block["verified_proof_endpoint"] = True
            t_block["source_role"] = "historical_target"
            t_block["capability_restriction"] = "SCOPED_AMENDMENT_COMPARISON"
            t_block["related_amendments"] = list(t_block.get("related_amendments") or []) + extra_edges
            return t_block

        require(self._has_neo_driver(engine), "TARGET_BACKEND_UNAVAILABLE")
        prov_req = [{
            "document_id": target_doc,
            "article_number": str(scope_parts["article"]).lower(),
            "clause_number": str(scope_parts["clause"]).lower() if scope_parts.get("clause") else None,
            "point_number": str(scope_parts["point"]).lower() if scope_parts.get("point") else None,
        }]
        with engine.neo_session() as session:
            p_rows = [dict(r) for r in session.run(PROVISION_LOOKUP, provisions=prov_req)]
            require(len(p_rows) == 1, "TARGET_UNIT_MISSING_OR_AMBIGUOUS")
            prow = p_rows[0]
            target_unit = prow.get("referenced_point_id") or prow.get("clause_id") or prow["article_id"]
            require(target_unit == proof["target"] and prow["document_id"] == target_doc, "TARGET_IDENTITY_MISMATCH")
            c_rows = [dict(r) for r in session.run(NEO4J_CONTEXT_BATCH_QUERY, matches=[{
                "vector_id": f"verified-target:{proof['target']}",
                "document_id": prow["document_id"],
                "chapter_id": prow["chapter_id"],
                "article_id": prow["article_id"],
                "clause_id": prow["clause_id"],
                "pinecone_score": 1.0,
            }])]
        require(len(c_rows) == 1, "TARGET_CONTEXT_MISSING")
        ctx = {**c_rows[0], "document_status": prow.get("document_status")}
        require(_matches_proof_before(ctx, proof), "TARGET_CONTENT_DRIFT")
        return _legacy_block_from_ctx(
            ctx,
            source_role="historical_target",
            capability_restriction="SCOPED_AMENDMENT_COMPARISON",
            as_of_date=cleaned.get("as_of_date"),
            extra_edges=extra_edges,
        )

    def _legacy_amendment_pair(self, engine, target_doc, provision, query_text, cleaned, source_laws):
        """Read both endpoints of one graph-proved amendment to an exact, owned clause."""
        if target_doc in self.routes or not provision.get("clause_number") or provision.get("point_number"):
            return []
        with engine.neo_session() as session:
            active = [row["id"] for row in session.run(
                "MATCH (d:Document) WHERE toLower(coalesce(d.status,'')) = 'active' "
                "AND NOT d.id IN $excluded AND ($owners IS NULL OR d.id IN $owners) RETURN d.id AS id",
                excluded=list(self.routes), owners=source_laws,
            )]
            if not active:
                return []
            pairs = list(session.run(_AMENDMENT_PAIR, sources=active, owners=[target_doc], articles=None,
                                     target_owners=[target_doc], targets=[provision], terms=query_tokens(query_text)))
            if len(pairs) != 1:
                return []
            blocks = []
            for key, role in (("source", "amendment_source"), ("target", "historical_target")):
                endpoint = pairs[0][key]
                match = {k: endpoint.get(k) for k in ("document_id", "chapter_id", "article_id", "clause_id")}
                match.update(vector_id=endpoint.get("clause_id") or endpoint["article_id"], pinecone_score=1.0)
                rows = list(session.run(NEO4J_CONTEXT_BATCH_QUERY, matches=[match]))
                field = "clause_text" if endpoint.get("clause_id") else "article_text"
                if len(rows) != 1 or rows[0][field] != endpoint["verified_text"]:
                    return []
                ctx = dict(rows[0], source_json_sha256=endpoint["source_json_sha256"],
                           document_status=endpoint.get("document_status"))
                blocks.append(_legacy_block_from_ctx(ctx, source_role=role,
                              capability_restriction="VERIFIED_LEGACY_AMENDMENT", as_of_date=cleaned.get("as_of_date")))
            return blocks

    def retrieve(self, *, engine, cleaned, query_vector, top_k, query_text):
        if cleaned.get("_catalog_scope_blocked"):
            cleaned["retrieval_trace"] = {"catalog_scope": "MIXED_OR_AMBIGUOUS_SCOPE", "catalog_snapshot": self.snapshot_id}
            return []

        understanding = cleaned.setdefault(
            "query_understanding",
            normalize_query_scope(
                cleaned.get("resolved_query") or cleaned.get("original") or cleaned.get("cleaned_query") or ""
            ),
        )
        refs = understanding.get("document_references") or []
        unified = cleaned.pop("_unified_scope", None)
        if unified is None:
            unified = self._resolve_unified_scope(engine, understanding)

        if unified.get("backend_error"):
            cleaned["retrieval_trace"] = {
                "catalog_snapshot": self.snapshot_id,
                "backend_failure": True,
                "failed_backend": "legacy_scope",
                "error_type": unified["backend_error"],
                "dropped": [{"id": None, "reason": "RETRIEVAL_BACKEND_UNAVAILABLE"}],
            }
            return []

        # Fail closed on ambiguous references or unresolved non-target references
        blocking_unresolved = unified["unresolved"]
        if unified["ambiguous"] or blocking_unresolved:
            if unified["pending_targets"] and not unified["ambiguous"]:
                cleaned["retrieval_trace"] = {
                    "catalog_snapshot": self.snapshot_id,
                    "catalog_scope": "PENDING_TARGET_UNRESOLVED",
                    "pending_targets": unified["pending_targets"],
                    "dropped": [{"id": None, "reason": "PENDING_TARGET_UNRESOLVED"}],
                }
                return []
            cleaned["retrieval_trace"] = {
                "catalog_snapshot": self.snapshot_id,
                "scope": {
                    "unresolved_references": blocking_unresolved,
                    "ambiguous_references": unified["ambiguous"],
                },
                "dropped": [{"id": None, "reason": "EXPLICIT_SCOPE_UNRESOLVED_OR_AMBIGUOUS"}],
            }
            return []

        # If a comparison query explicitly targets an unimported pending target (even with role=='target')
        # and there are no other valid target documents, block pending proof participation
        if (
            unified["pending_targets"]
            and understanding.get("requested_capability") == "SCOPED_AMENDMENT_COMPARISON"
        ):
            cleaned["retrieval_trace"] = {
                "catalog_snapshot": self.snapshot_id,
                "catalog_scope": "PENDING_TARGET_UNRESOLVED",
                "pending_targets": unified["pending_targets"],
                "dropped": [{"id": None, "reason": "PENDING_TARGET_UNRESOLVED"}],
            }
            return []

        q_full = f"{query_text or ''}\n{cleaned.get('original') or ''}"
        req_cap = understanding.get("requested_capability") or "QUOTATION_ONLY"
        if asks_current_applicability(q_full) or (
            cleaned.get("as_of_date") and not re.search(r"nguyên\s+văn|trước\s+và\s+sau", q_full, re.I)
        ):
            req_cap = "TEMPORAL_OR_CURRENT_APPLICABILITY"

        resolved_by_ref = unified["resolved_by_ref"]
        catalog_laws = list(unified["catalog_laws"])
        legacy_laws = list(unified["legacy_laws"])

        # Capability C gate: if any explicitly referenced catalog route (all LOCAL_TEST VERIFIED_CANDIDATE)
        # is queried for current/date-specific legal applicability, fail closed immediately.
        if req_cap == "TEMPORAL_OR_CURRENT_APPLICABILITY":
            cleaned["retrieval_trace"] = {
                "catalog_snapshot": self.snapshot_id,
                "catalog_scope": "TEMPORAL_APPLICABILITY_PROVENANCE_REQUIRED",
                "as_of_date": cleaned.get("as_of_date"),
                "dropped": [
                    {"id": law_id, "reason": "TEMPORAL_APPLICABILITY_PROVENANCE_REQUIRED"}
                    for law_id in catalog_laws
                ] + [{"id": None, "reason": "STATUS_UNKNOWN"}],
            }
            return []

        # Also check implicit comparison routes: when query asks to compare before/after of a target law
        # (e.g. Case 4 or Test #6 naming only 151) and a published route has verified_comparison_targets covering that target law!
        implicit_comparison_laws = []
        if req_cap == "SCOPED_AMENDMENT_COMPARISON" and legacy_laws:
            for r_law, r_info in self.routes.items():
                if (
                    r_law not in catalog_laws
                    and "SCOPED_AMENDMENT_COMPARISON" in (r_info.get("capabilities") or [])
                    and any(t in (r_info.get("verified_comparison_targets") or {}) for t in legacy_laws)
                ):
                    implicit_comparison_laws.append(r_law)

        routed_laws = (
            list(self.routes.keys())
            if not refs
            else list(dict.fromkeys([*catalog_laws, *implicit_comparison_laws]))
        )
        routed = [self.routes[law] for law in routed_laws]
        legacy_needed = (not refs) or bool(legacy_laws)

        # Map provisions by resolved document_id
        all_provs = list(understanding.get("source_provisions") or []) + list(understanding.get("target_provisions") or [])
        provs_by_doc = {}
        unassigned_provs = []
        for p in all_provs:
            d_idx = p.get("document_reference_index")
            if d_idx is not None and len(resolved_by_ref.get(d_idx) or []) == 1:
                provs_by_doc.setdefault(resolved_by_ref[d_idx][0], []).append(p)
            else:
                unassigned_provs.append(p)

        snap_cache = {}
        revision_groups = []
        verified_target_blocks = []
        handled_legacy_targets = set()
        paired_legacy_sources = set()
        capability_blocked_reasons = []

        # 1. Process published catalog routes
        for route in routed:
            law_id = route["law"]
            try:
                snap = self._open_verified_snapshot(route, cleaned, query_vector, top_k)
                snap_cache[law_id] = snap
            except PreviewError:
                raise
            except Exception as exc:
                cleaned["retrieval_trace"] = {
                    "catalog_snapshot": self.snapshot_id,
                    "backend_failure": True,
                    "failed_backend": f"revision:{law_id}",
                    "error_type": type(exc).__name__,
                    "dropped": [{"id": law_id, "reason": "RETRIEVAL_BACKEND_UNAVAILABLE"}],
                }
                return []

            is_amendment = snap["root"]["manifest_metadata"]["document_type"] == "AMENDMENT"
            route_ref_indices = [i for i, ids in resolved_by_ref.items() if ids == [law_id]]
            route_refs = [refs[i] for i in route_ref_indices]
            route_provs = list(provs_by_doc.get(law_id) or [])
            if not route_provs and len(refs) == 1 and route_refs:
                route_provs = list(understanding.get("source_provisions") or [])

            local_understanding = deepcopy(understanding)
            local_understanding["document_references"] = route_refs
            local_understanding["source_provisions"] = [
                {**p, "document_reference_index": 0 if route_refs else None}
                for p in route_provs
            ]
            local_understanding["target_provisions"] = []

            if not is_amendment:
                if (req_cap == "SCOPED_AMENDMENT_COMPARISON" and not route_provs and route_refs
                        and all(ref.get("role") == "target" for ref in route_refs)):
                    # The verified amendment proof selects the target unit in this same snapshot.
                    continue
                if not refs and req_cap == "TEMPORAL_OR_CURRENT_APPLICABILITY":
                    continue
                local = dict(cleaned, query_understanding=local_understanding)
                doc, hits = revision_blocks(
                    snap, local, query_text or "",
                    unified_mode="ORIGINAL_PUBLISHED",
                    catalog_snapshot=self.snapshot_id,
                )
                if hits:
                    self.revision_artifacts[law_id] = revision_artifact(doc, route)
                    revision_groups.append((law_id, hits))
                continue

            # Amendment route capability enforcement
            caps = route.get("capabilities") or ["QUOTATION_ONLY"]
            if req_cap == "TEMPORAL_OR_CURRENT_APPLICABILITY":
                if route_refs:
                    capability_blocked_reasons.append("TEMPORAL_APPLICABILITY_PROVENANCE_REQUIRED")
                continue

            if req_cap == "QUOTATION_ONLY":
                if not route_refs:
                    # Unscoped general query: do not read QUOTATION_ONLY amendment and do not clobber legacy trace
                    continue
                if not documentary_quotation_allowed(cleaned, route, route_refs, local_understanding["source_provisions"]):
                    cleaned["retrieval_trace"] = {
                        "catalog_snapshot": self.snapshot_id,
                        "catalog_scope": "AMENDMENT_QUOTATION_ONLY",
                        "dropped": [{"id": law_id, "reason": "CAPABILITY_B_REQUIRED"}],
                    }
                    return []
                local = dict(cleaned, query_understanding=local_understanding)
                doc, hits = revision_blocks(
                    snap, local, query_text or "",
                    unified_mode="QUOTATION_ONLY",
                    catalog_snapshot=self.snapshot_id,
                )
                self.revision_artifacts[law_id] = revision_artifact(doc, route)
                revision_groups.append((law_id, hits))
                continue

            # req_cap == "SCOPED_AMENDMENT_COMPARISON"
            if "SCOPED_AMENDMENT_COMPARISON" not in caps:
                if route_refs:
                    cleaned["retrieval_trace"] = {
                        "catalog_snapshot": self.snapshot_id,
                        "catalog_scope": "AMENDMENT_QUOTATION_ONLY",
                        "dropped": [{"id": law_id, "reason": "CAPABILITY_B_REQUIRED"}],
                    }
                    return []
                continue

            # Capability B authorized in LOCAL_TEST: match verified proofs!
            comp_targets = route.get("verified_comparison_targets") or {}
            valid_proofs = [
                p for p in snap["root"]["amendment_proofs"]
                if p.get("profile") == "scoped-v1"
                and p.get("status") == "valid"
                and (p.get("target_endpoint") or {}).get("document_id") in comp_targets
            ]

            target_provs_for_route = []
            for t_doc in comp_targets:
                for p in provs_by_doc.get(t_doc) or []:
                    target_provs_for_route.append((t_doc, p))
            if not target_provs_for_route and len(comp_targets) == 1 and unassigned_provs:
                sole_t = next(iter(comp_targets))
                for p in unassigned_provs:
                    target_provs_for_route.append((sole_t, p))

            matched_proofs = []
            if route_provs and target_provs_for_route:
                for vp in valid_proofs:
                    t_doc = vp["target_endpoint"]["document_id"]
                    if (
                        any(_prov_matches_source_id(rp, vp["source"]) for rp in route_provs)
                        and any(td == t_doc and _prov_matches_scope(tp, vp.get("scope") or {}) for td, tp in target_provs_for_route)
                    ):
                        matched_proofs.append(vp)
            elif route_provs:
                named_comp_docs = [d for d in legacy_laws + catalog_laws if d in comp_targets]
                for vp in valid_proofs:
                    t_doc = vp["target_endpoint"]["document_id"]
                    if named_comp_docs and t_doc not in named_comp_docs:
                        continue
                    if any(_prov_matches_source_id(rp, vp["source"]) for rp in route_provs):
                        matched_proofs.append(vp)
            elif target_provs_for_route:
                for vp in valid_proofs:
                    t_doc = vp["target_endpoint"]["document_id"]
                    if any(td == t_doc and _prov_matches_scope(tp, vp.get("scope") or {}) for td, tp in target_provs_for_route):
                        matched_proofs.append(vp)

            if not matched_proofs and not route_refs:
                # Implicit comparison candidate had no proof matching the queried target provision (e.g. 236 amends A9-K1, not 184)
                continue

            extra_uids = []
            proofs_by_unit = {}
            try:
                for vp in matched_proofs:
                    t_doc = vp["target_endpoint"]["document_id"]
                    mapped_src = _resolve_unit_id(snap["units"], vp["source"])
                    if mapped_src:
                        if mapped_src not in extra_uids:
                            extra_uids.append(mapped_src)
                        proofs_by_unit.setdefault(mapped_src, []).append({
                            "source": vp["source"],
                            "target": vp["target"],
                            "target_document_id": t_doc,
                            "target_revision": vp["target_revision"],
                            "kind": vp["kind"],
                            "operation": vp["operation"],
                            "after_origin": vp.get("after_origin"),
                        })
                    t_block = self._fetch_verified_target_block(
                        engine, t_doc, vp, route, cleaned, query_vector, top_k, snap_cache,
                    )
                    verified_target_blocks.append(t_block)
                    sc = vp.get("scope") or {}
                    handled_legacy_targets.add((
                        t_doc,
                        str(sc.get("article") or "").casefold(),
                        str(sc.get("clause") or "").casefold(),
                    ))

                # A different named amending instrument may own the remaining part of a comparison.
                for target_doc, provision in target_provs_for_route:
                    key = (target_doc, str(provision["article_number"]).casefold(),
                           str(provision.get("clause_number") or "").casefold())
                    named_sources = [law for law in legacy_laws if law != target_doc]
                    if key in handled_legacy_targets or not named_sources:
                        continue
                    pair = self._legacy_amendment_pair(engine, target_doc, provision, query_text or "",
                                                       cleaned, named_sources)
                    if pair:
                        verified_target_blocks.extend(pair)
                        handled_legacy_targets.add(key)
                        paired_legacy_sources.add(pair[0]["law_document_id"])

                # Negative amendment scope check (e.g. Case 8: "Điều 27 của 184 có sửa khoản 1 Điều 9 của 151 không?")
                if (
                    not matched_proofs
                    and route_provs
                    and target_provs_for_route
                    and re.search(r"\bcó\s+(?:phải\s+)?sửa\b", q_full, re.I)
                ):
                    for t_doc, tp in target_provs_for_route:
                        scope_fake = {
                            "article": tp["article_number"],
                            "clause": tp.get("clause_number"),
                            "point": tp.get("point_number"),
                        }
                        # Fetch verbatim target provision as historical/documentary context + distinguishing legacy amendment
                        if t_doc not in self.routes and self._has_neo_driver(engine):
                            with engine.neo_session() as session:
                                p_rows = [dict(r) for r in session.run(PROVISION_LOOKUP, provisions=[{
                                    "document_id": t_doc,
                                    "article_number": str(scope_fake["article"]).lower(),
                                    "clause_number": str(scope_fake["clause"]).lower() if scope_fake.get("clause") else None,
                                    "point_number": str(scope_fake["point"]).lower() if scope_fake.get("point") else None,
                                }])]
                                if len(p_rows) == 1:
                                    prow = p_rows[0]
                                    c_rows = [dict(r) for r in session.run(NEO4J_CONTEXT_BATCH_QUERY, matches=[{
                                        "vector_id": f"negative-check:{prow.get('clause_id') or prow['article_id']}",
                                        "document_id": prow["document_id"],
                                        "chapter_id": prow["chapter_id"],
                                        "article_id": prow["article_id"],
                                        "clause_id": prow["clause_id"],
                                        "pinecone_score": 1.0,
                                    }])]
                                    if c_rows:
                                        verified_target_blocks.append(_legacy_block_from_ctx(
                                            {**c_rows[0], "document_status": prow.get("document_status")},
                                            source_role="historical_target",
                                            capability_restriction="SCOPED_AMENDMENT_COMPARISON",
                                            as_of_date=cleaned.get("as_of_date"),
                                        ))
                                        handled_legacy_targets.add((
                                            t_doc,
                                            str(scope_fake["article"]).casefold(),
                                            str(scope_fake.get("clause") or "").casefold(),
                                        ))
                            verified_target_blocks.extend(
                                self._legacy_amendment_pair(
                                    engine, t_doc, tp, query_text or "", cleaned, None,
                                )
                            )
            except PreviewError:
                raise
            except Exception as exc:
                cleaned["retrieval_trace"] = {
                    "catalog_snapshot": self.snapshot_id,
                    "backend_failure": True,
                    "failed_backend": "legacy_target_verification",
                    "error_type": type(exc).__name__,
                    "dropped": [{"id": None, "reason": "RETRIEVAL_BACKEND_UNAVAILABLE"}],
                }
                return []

            # Determine whether written commencement date belongs to this amending route
            amending_date_followup = bool(
                understanding.get("asks_written_effective_date")
                and (
                    route_refs
                    or re.search(r"(?:điều\s+khoản|quy\s+định|phần|nội\s+dung)\s+sửa\s+đổi.*hiệu\s+lực", q_full, re.I)
                )
            )
            local_understanding["asks_written_effective_date"] = amending_date_followup
            local = dict(cleaned, query_understanding=local_understanding)
            doc, hits = revision_blocks(
                snap, local, query_text or "",
                unified_mode="SCOPED_COMPARISON",
                extra_unit_ids=extra_uids,
                scoped_proofs_by_unit=proofs_by_unit,
                verified_target_docs=set(comp_targets.keys()),
                catalog_snapshot=self.snapshot_id,
            )
            if hits:
                self.revision_artifacts[law_id] = revision_artifact(doc, route)
                revision_groups.append((law_id, hits))

        # 2. Process legacy serving corpus when needed
        legacy_blocks = list(verified_target_blocks)
        # Check if all legacy provisions were already satisfied by verified_target_blocks!
        remaining_legacy_laws = []
        if refs:
            for l_doc in legacy_laws:
                l_provs = provs_by_doc.get(l_doc) or []
                if not l_provs:
                    if l_doc not in paired_legacy_sources:
                        remaining_legacy_laws.append(l_doc)
                elif any(
                    (l_doc, str(p.get("article_number") or "").casefold(), str(p.get("clause_number") or "").casefold())
                    not in handled_legacy_targets
                    for p in l_provs
                ):
                    remaining_legacy_laws.append(l_doc)

        # An implicit before/after request on one original needs both proved endpoints.
        # Similar provisions from the same document cannot supply the amendment.
        if (req_cap == "SCOPED_AMENDMENT_COMPARISON" and not routed
                and len(legacy_laws) == 1 and provs_by_doc.get(legacy_laws[0])
                and re.search(r"trước\s+và\s+sau", q_full, re.I)):
            owner = legacy_laws[0]
            for provision in provs_by_doc[owner]:
                try:
                    pair = self._legacy_amendment_pair(engine, owner, provision, q_full, cleaned, None)
                except Exception as exc:
                    cleaned["retrieval_trace"] = {
                        "catalog_snapshot": self.snapshot_id, "backend_failure": True,
                        "failed_backend": "legacy_target_verification", "error_type": type(exc).__name__,
                        "dropped": [{"id": owner, "reason": "RETRIEVAL_BACKEND_UNAVAILABLE"}],
                    }
                    return []
                if not pair:
                    cleaned["retrieval_trace"] = {
                        "catalog_snapshot": self.snapshot_id,
                        "catalog_scope": "SCOPED_COMPARISON_PROOF_REQUIRED",
                        "dropped": [{"id": owner, "reason": "NO_AUTHORIZED_AMENDMENT_PAIR"}],
                    }
                    return []
                legacy_blocks.extend(pair)
            remaining_legacy_laws = []

        run_legacy_hybrid = (not refs) or bool(remaining_legacy_laws)
        legacy_trace = {}
        if legacy_needed and run_legacy_hybrid:
            legacy_cleaned = deepcopy(cleaned)
            if refs:
                leg_ref_indices = [
                    i for i, ids in resolved_by_ref.items()
                    if len(ids) == 1 and ids[0] in remaining_legacy_laws
                ]
                idx_remap = {old_i: new_i for new_i, old_i in enumerate(leg_ref_indices)}
                leg_u = deepcopy(understanding)
                leg_u["document_references"] = [deepcopy(refs[i]) for i in leg_ref_indices]
                # If remaining legacy laws include both an active amending law (e.g. 236) and a target law (e.g. 151),
                # ensure comparison/amendment role allows _AMENDMENT_PAIR to run cleanly.
                leg_u["source_provisions"] = [
                    {**p, "document_reference_index": idx_remap[p["document_reference_index"]]}
                    for p in (understanding.get("source_provisions") or [])
                    if p.get("document_reference_index") in idx_remap
                    and (
                        resolved_by_ref[p["document_reference_index"]][0],
                        str(p.get("article_number") or "").casefold(),
                        str(p.get("clause_number") or "").casefold(),
                    ) not in handled_legacy_targets
                ]
                leg_u["target_provisions"] = [
                    {**p, "document_reference_index": idx_remap[p["document_reference_index"]]}
                    for p in (understanding.get("target_provisions") or [])
                    if p.get("document_reference_index") in idx_remap
                    and (
                        resolved_by_ref[p["document_reference_index"]][0],
                        str(p.get("article_number") or "").casefold(),
                        str(p.get("clause_number") or "").casefold(),
                    ) not in handled_legacy_targets
                ]
                # When a follow-up asks for the effective date of an amending provision owned by a catalog route,
                # do NOT run legacy commencement lookup on the historical target document.
                if catalog_laws and re.search(r"(?:điều\s+khoản|quy\s+định|phần|nội\s+dung)\s+sửa\s+đổi.*hiệu\s+lực", q_full, re.I):
                    leg_u["asks_written_effective_date"] = False
                legacy_cleaned["query_understanding"] = leg_u
            try:
                raw_legacy = step_retrieve_hybrid(
                    engine=engine,
                    cleaned=legacy_cleaned,
                    query_vector=query_vector,
                    top_k=top_k,
                    query_text=query_text,
                )
                legacy_trace = legacy_cleaned.get("retrieval_trace") or {}
            except Exception as exc:
                cleaned["retrieval_trace"] = {
                    "catalog_snapshot": self.snapshot_id,
                    "backend_failure": True,
                    "failed_backend": "legacy_hybrid",
                    "error_type": type(exc).__name__,
                    "dropped": [{"id": None, "reason": "RETRIEVAL_BACKEND_UNAVAILABLE"}],
                }
                return []

            for item in raw_legacy:
                owner = item.get("law_document_id") or (item.get("pinecone_meta") or {}).get("document_id")
                if req_cap == "QUOTATION_ONLY" and provs_by_doc.get(owner) and re.search(
                        r"\b(?:trích|đọc|nêu)\s+nguyên\s+văn\b", q_full, re.I):
                    if not any(
                        str(item.get("article_number") or "").casefold() == str(p["article_number"]).casefold()
                        and str(item.get("clause_number") or "").casefold() == str(p.get("clause_number") or "").casefold()
                        and (not p.get("point_number") or any(str(pt.get("number")).casefold() == p["point_number"]
                             for pt in item.get("clause_points") or []))
                        for p in provs_by_doc[owner]
                    ):
                        continue
                # Never fallback to legacy version of a law superseded in pinned catalog routes
                if self.routes and (not owner or owner in self.routes):
                    continue
                # Strip only edges pointing to superseded routes rather than dropping valid legacy owners
                if item.get("related_amendments"):
                    item["related_amendments"] = [
                        edge for edge in item["related_amendments"]
                        if edge.get("source_document_id") not in self.routes
                        and edge.get("target_document_id") not in self.routes
                    ]
                if not item.get("source_role"):
                    if item.get("applicability", {}).get("use") == "source_only":
                        item["source_role"] = "historical_target" if understanding.get("amendment_query") else "quotation_only"
                    elif any(e.get("type") in ("AMENDS", "REPLACES", "REPEALS", "ADDS") for e in (item.get("related_amendments") or [])):
                        item["source_role"] = "amendment_source"
                    else:
                        item["source_role"] = "original_source"
                legacy_blocks.append(item)

        merged = _normalize_and_merge(legacy_blocks, revision_groups, top_k)
        cleaned["retrieval_trace"] = {
            **legacy_trace,
            "catalog_snapshot": self.snapshot_id,
            "catalog_generation": self.generation,
            "unified_resolved_by_ref": resolved_by_ref,
            "channels_used": (
                (["legacy"] if legacy_blocks else [])
                + [f"revision:{lid}" for lid, grp in revision_groups if grp]
            ),
            "status_filter": legacy_trace.get("status_filter") or {
                "required": True,
                "before": len(merged),
                "after": len(merged),
                "dropped": [
                    {"id": None, "reason": r} for r in capability_blocked_reasons
                ],
            },
        }
        if merged:
            merged[0]["retrieval_trace"] = cleaned["retrieval_trace"]
        return merged
