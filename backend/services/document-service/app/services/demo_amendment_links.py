"""TASK07G4P2 - Scoped amendment resolution for the demo import path.

WHY THIS MODULE EXISTS
----------------------
`demo_import.run_demo_import` resolves the amendment edges of an AMENDMENT
document through `document_processing_service._synchronize_relationships`.
That path is the LEGACY single-target contract builder:

    * `detect_relationships` only understands ONE declared target document
      (`amends_document_id`). Every operative instruction that names a
      different decree is therefore reported as `UNVERIFIED_TARGET` /
      `INVALID_OPERATION`.
    * `build_relationship_contracts` promotes a candidate to `valid` only
      when the WHOLE CLAUSE of the target is replaced by a quoted clause of
      the source (`whole_clause_amendment`). It cannot represent a clause
      level `REPLACE_UNIT`, a point level `REPLACE_PHRASE`, a `REMOVE_PHRASE`
      or a `REPEAL_UNIT`.

Measured on Nghị định 184/2025/NĐ-CP (AMENDMENT profile) the legacy path
produced 152 candidates, 3 valid edges and 131 invalid ones. The scoped
resolver (`app.services.scoped_amendments.resolve_scoped`) produces the
same 3 edges PLUS 15 further VERIFIED edges = 18, and it separates the 24
target decrees that are not in the corpus into `pending` references instead
of pretending they are invalid or fabricating target nodes.

WHAT THIS MODULE DOES
----------------------
    1. Loads ONLY the explicitly configured target document
       (`amends_document_id`) from the repository. It never probes names,
       versions or other laws.
    2. Resolves every operative instruction with `resolve_scoped`
       (`scoped-v2` profile) so the target document of each instruction is
       the decree the instruction ACTUALLY names.
    3. Splits the result into
         * `verified` - a proof whose target document AND target unit were
           both found and whose text was compared against the target's
           current text. Only these may become graph edges.
         * `pending_targets` - a stable reference to a target document that
           is not in the corpus. No node and no edge is ever created for
           them, and they can never be used as evidence.
    4. Writes the verified edges into Neo4j WITH their proof provenance, so
       a reader can tell a verified amendment apart from an unverified one.

WHAT THIS MODULE IS NOT
------------------------
This is NOT an independent verifier and it never produces a production seal.
It reuses the SAME application credentials that perform the writes. It never
upgrades an `UNKNOWN` / `PARTIAL` / `pending` state to an active one, and it
never hardcodes a document number or a provision reference.
"""
from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Dict, List, Optional, Tuple

from app.schemas.document import DocumentMetadata
from app.services.relationship_contracts import catalog, normalize_number
from app.services.scoped_amendments import resolve_scoped, summarize_pending_targets

log = logging.getLogger("document-service.demo_amendment_links")

# Operations that may become a graph edge. The graph vocabulary is fixed.
EDGE_OPERATIONS = ("AMENDS", "ADDS", "REPLACES", "REPEALS")

# Proof rows that are NOT verified must never become an edge.
VERIFIED_STATUS = "valid"


def _canonical_digest(doc: Dict[str, Any]) -> str:
    payload = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _node_index(doc: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Map every legal unit id to its level and its EXACT stored text.

    The text is taken from the structured JSON that the SAME import writes
    into Neo4j, so the graph guard compares like with like.
    """
    index: Dict[str, Dict[str, Any]] = {}
    for row in catalog(doc or {}):
        node = row["node"]
        node_id = node.get("id")
        if not node_id:
            continue
        index[node_id] = {
            "id": node_id,
            "level": row["level"],
            "text": (node.get("text") or "").strip(),
            "title": (node.get("title") or "").strip(),
            "number": node.get("number"),
        }
    return index


def _target_document_id(proof: Dict[str, Any]) -> Optional[str]:
    endpoint = proof.get("target_endpoint") or {}
    value = endpoint.get("document_id")
    return value if isinstance(value, str) and value else None


def resolve_scoped_amendment_proofs(
    *,
    doc_dict: Dict[str, Any],
    law_id: str,
    revision_id: str,
    metadata: DocumentMetadata,
    doc_repo: Any,
) -> Dict[str, Any]:
    """Resolve the amendment proofs of one demo import.

    Returns a receipt with the resolved proofs, the verified edges that may
    be written to the graph and the pending target references. A failure to
    resolve NEVER fails the import: a document without a proven amendment
    edge is still correctly retrievable for its own text, it simply cannot
    be used for a legal-conclusion capability.
    """
    from app.services import document_processing_service as processing

    receipt: Dict[str, Any] = {
        "profile": "scoped-v2",
        "resolved": False,
        "targets": [],
        "verified_count": 0,
        "pending_target_count": 0,
        "pending_operation_count": 0,
        "verified_edges": [],
        "pending_targets": [],
        "proofs": [],
    }

    # --- 1) Load ONLY the explicitly configured target document ---------
    try:
        targets, diagnostics = processing._load_relationship_targets(
            doc_repo, metadata, None, None
        )
    except Exception as exc:  # pragma: no cover - defensive
        log.warning("Amendment target loading failed for %s: %s", law_id, exc)
        receipt["error"] = f"TARGET_LOADING_FAILED: {exc}"
        return receipt

    receipt["targets"] = [
        {
            "document_id": d.get("document_id"),
            "status": d.get("status"),
            "sha256": d.get("sha256"),
            "code": d.get("code"),
        }
        for d in diagnostics
    ]
    if not targets:
        receipt["state"] = "no_target_configured"
        return receipt

    target_hashes = {
        tid: _canonical_digest(tdoc) for tid, tdoc in targets.items()
    }
    known_target_ids = {
        normalize_number((tdoc.get("document") or {}).get("number") or ""): tid
        for tid, tdoc in targets.items()
        if (tdoc.get("document") or {}).get("number")
    }
    primary_target = metadata.amends_document_id or next(iter(targets))

    # --- 2) Resolve every operative instruction -------------------------
    record = {
        "_id": revision_id,
        "law_id": law_id,
        "amendment_profile": "scoped-v2",
        "metadata": metadata.model_dump(mode="json"),
    }
    try:
        proofs = resolve_scoped(
            record,
            doc_dict,
            targets.get(primary_target),
            target_hashes.get(primary_target),
            [],
            target_documents=targets,
            target_hashes=target_hashes,
            target_revisions={},
            known_target_ids=known_target_ids,
        )
    except Exception as exc:
        log.warning("Scoped amendment resolution failed for %s: %s", law_id, exc)
        receipt["error"] = f"SCOPED_RESOLUTION_FAILED: {exc}"
        receipt["state"] = "resolution_failed"
        return receipt

    receipt["resolved"] = True
    receipt["proofs"] = proofs

    # --- 3) Split verified proofs from pending references ----------------
    source_index = _node_index(doc_dict)
    target_index: Dict[str, Dict[str, Dict[str, Any]]] = {
        tid: _node_index(tdoc) for tid, tdoc in targets.items()
    }

    verified: List[Dict[str, Any]] = []
    for proof in proofs:
        if proof.get("status") != VERIFIED_STATUS:
            continue
        operation = proof.get("operation")
        if operation not in EDGE_OPERATIONS:
            continue
        source_id = proof.get("source")
        target_id = proof.get("target")
        target_document_id = _target_document_id(proof)
        if not source_id or not target_id or not target_document_id:
            continue
        source_node = source_index.get(source_id)
        target_node = (target_index.get(target_document_id) or {}).get(target_id)
        if source_node is None or target_node is None:
            # The proof claims a target unit that the corpus does not hold.
            # Fail closed: it is NOT a verified edge.
            continue
        verified.append(
            {
                "source_id": source_id,
                "source_label": source_node["level"].capitalize(),
                "source_document_id": law_id,
                "source_text": source_node["text"],
                "target_id": target_id,
                "target_label": target_node["level"].capitalize(),
                "target_document_id": target_document_id,
                "target_text": target_node["text"],
                "operation": operation,
                "proof": {
                    "proof_status": VERIFIED_STATUS,
                    "proof_kind": proof.get("kind"),
                    "proof_scope": proof.get("scope"),
                    "proof_source_sha256": proof.get("source_sha256"),
                    "proof_target_unit_sha256": proof.get("target_unit_sha256"),
                    "proof_target_document_sha256": proof.get("target_document_sha256"),
                    "proof_target_document_number": proof.get("target_document_number"),
                    "proof_before": proof.get("before"),
                    "proof_after": proof.get("after"),
                    "proof_after_origin": proof.get("after_origin"),
                    "source_instruction": proof.get("instruction"),
                    "source_text": source_node["text"],
                    "target_text": target_node["text"],
                    "source_document_title": (doc_dict.get("document") or {}).get("title"),
                    "target_document_title": (
                        (targets.get(target_document_id, {}).get("document") or {}).get("title")
                    ),
                    "source_json_sha256": _canonical_digest(doc_dict),
                    "target_json_sha256": target_hashes.get(target_document_id),
                },
            }
        )

    pending_targets = summarize_pending_targets(proofs)
    receipt["verified_edges"] = verified
    receipt["verified_count"] = len(verified)
    receipt["pending_targets"] = pending_targets
    receipt["pending_target_count"] = len(pending_targets)
    receipt["pending_operation_count"] = sum(
        int(p.get("pending_operation_count") or 0) for p in pending_targets
    )
    receipt["state"] = "resolved"
    return receipt


def write_verified_amendment_edges(
    *,
    verified_edges: List[Dict[str, Any]],
    law_id: str,
) -> Dict[str, Any]:
    """Write the verified amendment edges into the serving graph.

    Every edge carries its proof provenance. The writer refuses an edge whose
    endpoints do not exist, do not belong to the declared documents, or whose
    stored text differs from the proven text. A refused edge is reported,
    never repaired and never replaced.
    """
    from app.core.config import NEO4J_IMPORT_ENABLED
    from app.services.neo4j_import_service import Neo4jImportService

    result: Dict[str, Any] = {
        "enabled": bool(NEO4J_IMPORT_ENABLED),
        "imported": False,
        "edges": 0,
        "verified": [],
        "refused": [],
    }
    if not NEO4J_IMPORT_ENABLED:
        result["skipped"] = True
        return result
    if not verified_edges:
        result["imported"] = True
        result["state"] = "no_verified_edge"
        return result

    try:
        service = Neo4jImportService()
    except Exception as exc:
        result["error"] = f"NEO4J_UNAVAILABLE: {exc}"
        return result
    try:
        report = service.import_proof_relationships(verified_edges)
        # NOTE: `report["imported"]` is the LIST of imported edges, while
        # `result["imported"]` is a BOOLEAN flag. They must not be confused.
        result["imported"] = not report["refused"]
        result["edges"] = len(report["imported"])
        result["verified"] = report["imported"]
        result["refused"] = report["refused"]
        result["state"] = "completed" if result["imported"] else "review_required"
    except Exception as exc:
        result["error"] = f"GRAPH_WRITE_FAILED: {exc}"
        result["state"] = "failed"
    finally:
        try:
            service.close()
        except Exception:
            pass
    return result
