"""Read and authenticate a G3R snapshot. Internal tooling only, no serving fallback."""
import json
import math
import struct
from collections import defaultdict
from uuid import UUID

from pymongo import ReadPreference
from pymongo.read_concern import ReadConcern

from app.core import config
from app.rag.revision_preview_identity import PreviewError, digest, encode_verified, require, writer_binding


def physical_id(revision, unit):
    return revision + ":" + digest(unit)


# G3R graph_units emits sections before direct articles. build_units emits direct
# articles first. Both orders are part of the immutable writer_plan digest.
CHILDREN = {"document": ("chapter",), "chapter": ("section", "article"), "section": ("article",),
            "article": ("clause",), "clause": ("point",), "point": ()}
PARENT_FIELD = {"section": "chapter_id", "clause": "article_id", "point": "clause_id"}
GRAPH_QUERY = """
MATCH (n:RevisionStagingUnit {law_id: $owner, revision_id: $revision})
RETURN properties(n) AS row LIMIT $limit
"""
PARTITION_QUERY = """
MATCH (n:RevisionStagingUnit)
WHERE n.revision_id = $revision OR n.stage_id STARTS WITH $prefix
RETURN properties(n) AS row LIMIT $limit
"""


def reconstruct(rows, record):
    owner, revision = record["law_id"], record["_id"]
    groups = defaultdict(list)
    ids = set()
    for row in rows:
        uid = row["legal_unit_id"]
        require(row["law_id"] == owner and row["revision_id"] == revision and isinstance(uid, str) and uid
                and uid not in ids and row["stage_id"] == revision + ":" + uid, "GRAPH_IDENTITY")
        require(row["kind"] in CHILDREN and type(row["ordinal"]) is int, "GRAPH_STRUCTURE")
        ids.add(uid)
        groups[row["parent_unit_id"], row["kind"]].append(row)
    ordered = []
    def children(parent, kind, chapter=None):
        siblings = sorted(groups.get((parent, kind), []), key=lambda r: r["ordinal"])
        result = []
        for ordinal, row in enumerate(siblings):
            uid = row["legal_unit_id"]
            node = json.loads(row["payload"])
            require(isinstance(node, dict) and node["id"] == uid and row["ordinal"] == ordinal, "GRAPH_ORDER")
            if kind != "document":
                require(node["document_id"] == owner, "GRAPH_OWNER")
            if kind in PARENT_FIELD:
                require(node[PARENT_FIELD[kind]] == parent, "GRAPH_PARENT")
            if kind == "article":
                require(node["chapter_id"] == chapter and node["section_id"] == (None if parent == chapter else parent),
                        "ARTICLE_PARENT")
            ordered.append(row)
            for subkind in CHILDREN[kind]:
                field = subkind + "s"
                require(field not in node, "EMBEDDED_CHILDREN")
                node[field] = children(uid, subkind, uid if kind == "chapter" else chapter)
            result.append(node)
        return result
    roots = children("", "document")
    require(len(roots) == 1 and roots[0]["id"] == owner and len(ordered) == len(rows), "GRAPH_INCOMPLETE")
    root = roots[0]
    metadata = dict(record["metadata"])
    if record.get("declared_status") is None and metadata.get("status") == "active":
        metadata.pop("status", None)
    require(root["manifest_metadata"] == metadata and root["original_files"] == record["files"]
            and root["declared_status"] == record.get("declared_status")
            and root["number"] == metadata["document_number"]
            and root["status"] == (metadata["status"] if metadata.get("status") in ("expired", "partial_expired")
                                   else "unknown"), "MANIFEST_MISMATCH")
    require(metadata["document_type"] in ("AMENDMENT", "ORIGINAL"), "DOCUMENT_ROLE")
    return root, ordered


def indexed_units(root):
    units = {}
    for chapter in root["chapters"]:
        for articles in [chapter["articles"], *(s["articles"] for s in chapter["sections"])]:
            for article in articles:
                if article["title"] or article["text"].strip():
                    units[article["id"]] = (chapter, article, None)
                for clause in article["clauses"]:
                    if clause["text"].strip() or any(p["text"].strip() for p in clause["points"]):
                        units[clause["id"]] = (chapter, article, clause)
    return units


def database_id(tx):
    value = tx.run("CALL db.info() YIELD id RETURN id").single(strict=True)["id"]
    require(isinstance(value, str) and value.strip(), "DATABASE_ID_UNKNOWN")
    return value


def read_revision(collection, driver, pc, *, law_id, revision_id, principal, database, index_name,
                  query_text, top_k=8, release_readback=False, expected_query_vector=None):
    """The caller supplies a trusted internal principal and SDK handles with read-only grants."""
    require(all(isinstance(value, str) and value.strip() for value in (law_id, revision_id, principal)),
            "INVALID_PIN")
    try:
        normalized_revision = str(UUID(revision_id))
    except ValueError as exc:
        raise PreviewError("INVALID_PIN") from exc
    require(normalized_revision == revision_id, "INVALID_PIN")
    require(isinstance(top_k, int) and 1 <= top_k <= 32, "INVALID_VECTOR_QUERY")
    namespace = "revision-" + revision_id
    require(database and database != config.NEO4J_DATABASE and index_name and index_name != config.PINECONE_INDEX_NAME
            and namespace != config.PINECONE_NAMESPACE, "SERVING_DESTINATION")
    pin = {"_id": revision_id, "law_id": law_id, "doc_id": law_id, "user_id": principal,
           "state": "STAGED", "writer_state": "INDEX_STAGED", "writer_step": "complete"}
    manifests = collection.with_options(read_concern=ReadConcern("majority"), read_preference=ReadPreference.PRIMARY)
    record = manifests.find_one(pin)
    require(record and all(record.get(k) == v for k, v in pin.items()), "REVISION_NOT_READY_OR_NOT_OWNED")
    binding = writer_binding(record)
    count = record["graph_units_verified"]
    require(type(count) is int and count > 0 and record["vectors_verified"] > 0, "EMPTY_RECEIPT")
    with driver.session(database=config.NEO4J_DATABASE, default_access_mode="READ") as active:
        serving_id = active.execute_read(database_id)
    def read_graph(tx):
        graph_id = database_id(tx)
        require(graph_id != serving_id, "DATABASE_ALIAS")
        if release_readback:
            result = tx.run(PARTITION_QUERY, revision=revision_id, prefix=revision_id + ":", limit=count+1)
        else:
            result = tx.run(GRAPH_QUERY, owner=law_id, revision=revision_id, limit=count+1)
        rows = [r["row"] for r in result]
        return graph_id, rows
    with driver.session(database=database, default_access_mode="READ") as stage:
        graph_id, rows = stage.execute_read(read_graph)
    require(len(rows) == count, "GRAPH_COUNT")
    root, ordered = reconstruct(rows, record)
    units = indexed_units(root)
    require(len(units) == record["vectors_verified"], "VECTOR_COUNT")
    expected = {physical_id(revision_id, uid): uid for uid in units}
    descriptor = pc.describe_index(index_name)
    host = descriptor.host
    active_host = pc.describe_index(config.PINECONE_INDEX_NAME).host
    require(host and active_host and host.rstrip(".").lower() != active_host.rstrip(".").lower(), "INDEX_ALIAS")
    dimension = getattr(descriptor, "dimension", None)
    metric = getattr(descriptor, "metric", None)
    require(dimension is not None and metric is not None, "MODEL_IDENTITY_UNVERIFIED")
    require(dimension == 384 and metric == "cosine", "EMBEDDING_MISMATCH")
    index_identity = dict(name=index_name, host=host, dimension=dimension, metric=metric)
    require(binding.get("index") == index_identity, "EMBEDDING_RECEIPT_MISMATCH")
    writer = binding["writer"]
    receipt_pin = {**pin, "writer_plan": record["writer_plan"], "writer_attempt": record["writer_attempt"],
                   "embedding_binding_sha256": record["embedding_binding_sha256"], "embedding_binding": binding,
                   "graph_units_verified": count, "vectors_verified": len(expected)}
    vectors = []
    with pc.Index(host=host) as index:
        ids = list(expected)
        listed = [i for batch in index.list(namespace=namespace) for i in batch]
        require(len(listed) == len(ids) and set(listed) == set(ids), "VECTOR_INVENTORY")
        for start in range(0, len(ids), 64):
            batch = ids[start:start + 64]
            found = index.fetch(ids=batch, namespace=namespace).vectors
            require(set(found) == set(batch), "VECTOR_MISSING")
            for vid in batch:
                v = found[vid]
                uid = expected[vid]
                m = dict(v.metadata)
                if release_readback:
                    require(set(m) == {"law_id", "revision_id", "legal_unit_id", "kind", "content_sha256",
                                       "embedding_sha256", "encoder_identity_sha256"}, "VECTOR_METADATA_SCHEMA")
                require(v.id == vid and m["law_id"] == law_id and m["revision_id"] == revision_id
                        and m["legal_unit_id"] == uid and m["kind"] == ("clause" if units[uid][2] else "article"),
                        "VECTOR_IDENTITY")
                values = [struct.unpack("!f", struct.pack("!f", x))[0] for x in v.values]
                require(len(values) == dimension and all(math.isfinite(value) for value in values)
                        and math.isclose(math.fsum(value*value for value in values), 1.0, abs_tol=1e-5)
                        and digest(values) == m["embedding_sha256"], "VECTOR_CONTENT")
                vectors.append(dict(id=vid, metadata=m, values=values))
        destination = {"graph_id": graph_id, "vector_host": host}
        require(digest([destination, ordered, vectors]) == record["writer_plan"], "WRITER_PLAN_MISMATCH")
        vector_digest = digest(vectors)
        require(vector_digest == binding["vector_sha256"] and all(
            v["metadata"].get("encoder_identity_sha256") == writer["identity_sha256"] for v in vectors),
            "EMBEDDING_RECEIPT_MISMATCH")
        query_vector, reader = encode_verified(query_text, index_identity, writer)
        if expected_query_vector is not None:
            require(len(expected_query_vector) == len(query_vector)
                    and all(math.isclose(a,b,rel_tol=1e-5,abs_tol=1e-6)
                            for a,b in zip(expected_query_vector,query_vector)), "B3_ENCODER_MISMATCH")
            query_vector = expected_query_vector
        require(manifests.find_one(receipt_pin) is not None, "RECEIPT_CHANGED")
        matches = index.query(namespace=namespace, vector=query_vector, top_k=top_k, include_metadata=True,
                              filter={"law_id": {"$eq": law_id}, "revision_id": {"$eq": revision_id}}).matches
        verified = {v["id"]: v["metadata"] for v in vectors}
        require(len(matches) <= top_k and len({m.id for m in matches}) == len(matches), "QUERY_RESULT_COUNT")
        for m in matches:
            require(m.id in verified and dict(m.metadata) == verified[m.id] and math.isfinite(m.score), "QUERY_IDENTITY")
    require(manifests.find_one(receipt_pin) is not None, "RECEIPT_CHANGED")
    snapshot = dict(root=root, units=units, matches=[(expected[m.id], m.score) for m in matches],
                revision=revision_id, writer_plan=record["writer_plan"], namespace=namespace,
                embedding=dict(writer=writer, reader=reader))
    if release_readback:
        snapshot["readback"] = dict(
            graph=dict(database_id=graph_id, partition_id=revision_id),
            pinecone=dict(index_id=index_name, namespace=namespace, dimension=dimension, metric=metric),
            inventory=dict(graph_count=len(ordered), graph_sha256=digest(ordered),
                           vector_count=len(vectors), vector_sha256=vector_digest),
            unit_hashes={v["metadata"]["legal_unit_id"]: v["metadata"]["content_sha256"] for v in vectors},
            revision_sha256=digest(record),
        )
    return snapshot
