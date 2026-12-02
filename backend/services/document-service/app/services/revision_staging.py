"""Prepare immutable, revision-scoped writer input from verified original bytes."""
import hashlib
import json
from uuid import UUID, uuid4

from app.schemas.document import DocumentMetadata
from app.core import config
from app.services import document_processing_service as processing
from app.services import revision_service as revisions
from app.services.amendment_detection_service import detect_relationships
from app.services.cloud_storage import CloudStorage, slugify_from_metadata
from app.services.cloud_storage.exceptions import StorageConflictError
from app.services.document_integrity import validate_metadata_consistency
from app.services.pinecone_import_service import build_units
from app.services.relationship_contracts import build_relationship_contracts, normalize_number


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def pinned_document(record):
    owner, revision = record["law_id"], record["_id"]
    meta = DocumentMetadata.model_validate(record["metadata"])
    if slugify_from_metadata(meta) != owner or not record["files"]:
        raise ValueError("Invalid manifest owner or files")
    storage = CloudStorage(record["bucket"])
    files = []
    for i, entry in enumerate(record["files"]):
        key = f"{owner}/revisions/{revision}/original/{i}"
        if entry["supabase_path"] != key:
            raise ValueError("Invalid pinned key")
        payload = storage.download_bytes(key)
        if len(payload) != entry["size_bytes"] or hashlib.sha256(payload).hexdigest() != entry["sha256"]:
            raise ValueError("Original hash mismatch")
        files.append((payload, entry["filename"]))
    doc = processing.parse_document(paragraphs=processing.extract_paragraphs_from_files(files),
                                    doc_id=owner, mode=meta.document_type.value,
                                    source_filenames=[name for _, name in files],
                                    operative_points=record.get("parser_profile") == "revision-v2")
    root = doc["document"]
    if root["id"] != owner:
        raise ValueError("Parser returned a different owner")
    parsed_title = root.get("title")
    # Both the parser and the legacy form default to active. Neither default proves validity.
    known_status = meta.status if meta.status in ("expired", "partial_expired") else "unknown"
    supplied = dict(number=meta.document_number, title=meta.title,
                    type=processing._detect_document_type(meta, parsed_type=root.get("type")),
                    date_enacted=meta.date_enacted, date_effective=meta.date_effective,
                    issuing_authority=meta.issuing_authority, status=known_status)
    validate_metadata_consistency(root, supplied)
    root.update(supplied)
    if meta.source:
        root["source_version"] = meta.source
    processing.validate_document_json(doc)
    return doc, parsed_title


def amendment_proofs(record, doc, parsed_title, collection):
    meta = record["metadata"]
    if meta["document_type"] != "AMENDMENT":
        return []
    profile = record.get("amendment_profile")
    target = meta.get("amends_document_id")
    pin = meta.get("amends_revision_id")
    target_pins = dict(meta.get("target_revisions") or {})
    if target and pin:
        target_pins.setdefault(target, pin)
    targets = {}
    target_hashes = {}
    for target_law, target_pin in sorted(target_pins.items()):
        # A target pin is an immutable input. Never resolve an owner to its latest revision.
        target_record = collection.find_one({"_id": target_pin, "law_id": target_law, "state": "STAGED",
                                            "user_id": record["user_id"]})
        if not target_record or target_law == record["law_id"]:
            raise ValueError("Unverified amendment target revision")
        targets[target_law], _ = pinned_document(target_record)
        target_hashes[target_law] = digest(targets[target_law])
    target_digest = target_hashes.get(target) if target else None
    multi_scoped = profile == "scoped-v2"
    candidates = detect_relationships(parsed_doc=doc, target_doc_id=target,
                                      source_doc_id=record["law_id"], target_documents=targets,
                                      allow_unscoped_default=not multi_scoped)
    configured = list(dict.fromkeys([*( [target] if target else [] ), *target_pins.keys(),
                                     *(c["target"]["document_id"] for c in candidates
                                       if multi_scoped and c.get("target", {}).get("document_id"))]))
    contract = build_relationship_contracts(candidates, source_document=doc, target_documents=targets,
                                            metadata_target_id=target, source_title_evidence=parsed_title,
                                            configured_target_ids=configured if multi_scoped else None)
    proofs = []
    for item in contract["items"]:
        candidate = item["candidate"]
        cand_target = (candidate.get("target") or {}).get("document_id")
        proofs.append(dict(source=item["source_ref"], source_endpoint=candidate["source"],
                           target=item["target_ref"], target_endpoint=candidate["target"],
                           operation=candidate["type"],
                           target_revision=target_pins.get(cand_target, pin if cand_target == target else None),
                           target_document_sha256=target_hashes.get(cand_target, target_digest if cand_target == target else None),
                           status=item["status"],
                           codes=item["codes"], instruction=candidate["description"],
                           source_basis=item.get("source_basis")))
    if profile in ("scoped-v1", "scoped-v2"):
        from app.services.scoped_amendments import resolve_scoped
        if multi_scoped:
            return resolve_scoped(record, doc, targets.get(target) if target else None, target_digest, proofs,
                                  target_documents=targets, target_hashes=target_hashes, target_revisions=target_pins,
                                  known_target_ids={normalize_number(t["document"]["number"]): k
                                                    for k, t in targets.items() if t.get("document", {}).get("number")}
                                  if targets else None)
        return resolve_scoped(record, doc, targets.get(target), target_digest, proofs)
    return proofs


CHILDREN = {"chapters": "chapter", "sections": "section", "articles": "article",
            "clauses": "clause", "points": "point"}


def graph_units(record, doc, proofs):
    rows = []
    def visit(node, kind, parent, ordinal):
        unit_id = node["id"]
        body = {k: v for k, v in node.items() if k not in CHILDREN}
        if kind == "document":
            metadata = dict(record["metadata"])
            if record.get("declared_status") is None and metadata.get("status") == "active":
                metadata.pop("status", None)
            body.update(schema_version=doc["schema_version"], original_files=record["files"],
                        manifest_metadata=metadata, declared_status=record.get("declared_status"),
                        amendment_proofs=proofs)
        rows.append(dict(stage_id=record["_id"] + ":" + unit_id, revision_id=record["_id"],
                         law_id=record["law_id"], legal_unit_id=unit_id, kind=kind,
                         parent_unit_id=parent, ordinal=ordinal, payload=canonical(body)))
        for key, child_kind in CHILDREN.items():
            for index, child in enumerate(node.get(key, [])):
                visit(child, child_kind, unit_id, index)
    visit({**doc["document"], "chapters": doc["chapters"]}, "document", "", 0)
    return rows


def persist_structured(record, doc):
    """Create once, then verify the exact revision object, including after a lost ACK."""
    key = f"{record['law_id']}/revisions/{record['_id']}/structured/law.json"
    data = canonical(doc).encode("utf-8")
    store = CloudStorage(record["bucket"])
    try:
        store.upload_bytes(key, data, content_type="application/json", upsert=False)
    except StorageConflictError:
        pass
    if store.download_bytes(key) != data:
        raise ValueError("Structured revision readback differs")
    return {"key": key, "size_bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def stage_revision(job):
    from app.services.revision_embedding import binding, read_binding

    job = revisions.identity(job)
    collection = revisions.revisions()
    fence = {**job, "state": "STAGED"}
    record = collection.find_one(fence)
    if not record:
        raise revisions.problem(409, "REVISION_FENCE_CONFLICT", job)
    completed = record.get("writer_state") == "INDEX_STAGED"
    prior_binding = read_binding(record)
    if completed and prior_binding is None:
        # Completed G3R receipts never acquire attestation retroactively.
        return

    attempt = str(uuid4())
    def update(selector, **fields):
        result = collection.update_one(selector, {"$set": fields})
        if not result.acknowledged or result.matched_count != 1:
            raise revisions.problem(409, "REVISION_WRITER_FENCE_CONFLICT", job)

    if not completed:
        update({**fence, "writer_attempt": record.get("writer_attempt"), "writer_state": record.get("writer_state")},
               writer_attempt=attempt, writer_state="STAGING", writer_step="parse")
    owned = {**fence, "writer_attempt": attempt, "writer_state": "STAGING"}
    step = "parse"
    try:
        doc, title = pinned_document(record)
        proofs = amendment_proofs(record, doc, title, collection)
        rows = graph_units(record, doc, proofs)
        units = build_units([doc])
        if not units:
            raise ValueError("No indexable units")
        step = "isolation"
        if "revision-" + str(UUID(record["_id"])) == config.PINECONE_NAMESPACE:
            raise ValueError("Staging namespace overlaps configured reader")
        from app.services.revision_writers import open_writers
        with open_writers() as writers:
            step = "embedding"
            vectors = writers.vectors(record, units)
            plan = digest([writers.destination, rows, vectors])
            previous = record.get("writer_plan")
            if previous is not None and previous != plan:
                raise ValueError("Pinned staging plan changed")
            evidence = binding(record, plan, vectors, writers.observation, writers.index_identity)
            evidence_sha = digest(evidence)
            previous_sha = record.get("embedding_binding_sha256")
            if previous_sha is not None and previous_sha != evidence_sha:
                raise ValueError("Pinned embedding binding changed")
            if completed:
                if "structured" in record:
                    data = canonical(doc).encode()
                    expected_key = f"{record['law_id']}/revisions/{record['_id']}/structured/law.json"
                    if (record["structured"] != {"key": expected_key, "size_bytes": len(data),
                                                 "sha256": hashlib.sha256(data).hexdigest()}
                            or CloudStorage(record["bucket"]).download_bytes(expected_key) != data):
                        raise ValueError("Structured revision readback differs")
                writers.readback_vectors(record["_id"], vectors)
                if not collection.find_one({**fence, "writer_state": "INDEX_STAGED",
                                             "writer_attempt": record["writer_attempt"],
                                             "embedding_binding_sha256": evidence_sha, "writer_plan": plan}):
                    raise revisions.problem(409, "REVISION_WRITER_FENCE_CONFLICT", job)
                return
            update({**owned, "writer_plan": previous, "embedding_binding_sha256": previous_sha},
                   writer_plan=plan, embedding_binding=evidence, embedding_binding_sha256=evidence_sha,
                   writer_step="structured")
            step = "structured"
            structured = persist_structured(record, doc)
            update(owned, structured=structured, writer_step="neo4j")
            step = "neo4j"
            writers.write_graph(rows)
            update(owned, writer_step="pinecone", graph_units_verified=len(rows))
            step = "pinecone"
            writers.write_vectors(record["_id"], vectors)
        update({**owned, "embedding_binding_sha256": evidence_sha, "writer_plan": plan},
               writer_state="INDEX_STAGED", writer_step="complete", vectors_verified=len(vectors))
    except Exception:
        # An old attempt cannot mark its replacement failed. Replays use the same write plan.
        if not completed:
            update(owned, writer_state="STAGING_FAILED", writer_step=step)
        raise
