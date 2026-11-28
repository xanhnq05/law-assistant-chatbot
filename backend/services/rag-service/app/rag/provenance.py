"""Bind citations to an operator-pinned, read-only structured source artifact."""
from hashlib import sha256
import json
from pathlib import Path


def _index(document, owner):
    nodes = {}
    def visit(node, kind, parents):
        node_id = node["id"]
        if node_id in nodes or not node_id or node.get("document_id", owner) != owner:
            raise ValueError("AMBIGUOUS_OR_WRONG_OWNER")
        for level, parent in parents.items():
            if node.get(level + "_id") not in (None, parent):
                raise ValueError("WRONG_PARENT")
        path = {**parents, kind:node_id}
        nodes[node_id] = (kind, path, node)
        for child, field in (("chapter","chapters"),("section","sections"),("article","articles"),
                             ("clause","clauses"),("point","points")):
            for item in node.get(field, []):
                visit(item, child, path)
    for chapter in document["chapters"]:
        visit(chapter, "chapter", {})
    return nodes


def _load(owner, manifest, base):
    entry = manifest.get(owner)
    if not entry:
        return None
    document = json.loads((base / entry["path"]).read_bytes())
    actual = sha256(json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()).hexdigest()
    if actual != entry["source_json_sha256"] or document["document"]["id"] != owner:
        raise ValueError("ARTIFACT_HASH_OR_OWNER_MISMATCH")
    return document["document"], _index(document, owner), actual, entry.get("source_artifact")


def _check(ev, artifact):
    doc, nodes, fingerprint, locator = artifact
    meta, sid = ev.metadata, ev.stable_id
    levels = {k:getattr(sid,k+"_id") for k in ("chapter","article","clause","point") if getattr(sid,k+"_id")}
    if not levels or meta.get("text_source") != "neo4j":
        return {"status":"UNVERIFIED","reason":"NO_GRAPH_SOURCE_UNIT"}
    node_id = list(levels.values())[-1]
    if node_id not in nodes:
        raise ValueError("NODE_ABSENT_FROM_ARTIFACT")
    _, path, _ = nodes[node_id]
    if any(path.get(k)!=v for k,v in levels.items()) or any(
        path.get(k)!=levels.get(k) for k in ("chapter","article","clause","point")):
        raise ValueError("CITATION_PARENT_MISMATCH")
    for source in (meta, meta.get("pinecone_meta") or {}):
        if source.get("source_json_sha256") and source["source_json_sha256"] != fingerprint:
            raise ValueError("CLAIMED_HASH_MISMATCH")
        if source.get("source_version") and doc.get("source_version") != source["source_version"]:
            raise ValueError("CLAIMED_VERSION_MISMATCH")
    for field, value in (("law_document_number",doc.get("number")),("law_title",doc.get("title")),
                         ("law_date_enacted",doc.get("date_enacted")),("law_date_effective",doc.get("date_effective")),
                         ("law_document_type",doc.get("type")),("law_issuing_authority",doc.get("issuing_authority"))):
        if meta.get(field) and meta[field]!=value:
            raise ValueError("DOCUMENT_HEADER_MISMATCH")
    for kind, key in levels.items():
        n = nodes[key][2]
        for field in ("title","number"):
            supplied = meta.get(kind+"_"+field)
            if supplied and str(supplied)!=str(n.get(field)):
                raise ValueError("PROVISION_HEADER_MISMATCH")
    segments = meta.get("raw_legal_segments") or []
    if not segments or not any(s.get("node_id")==node_id for s in segments):
        return {"status":"UNVERIFIED","reason":"NO_DIRECT_LEGAL_PASSAGE"}
    for field in ("article_clauses", "article_points", "clause_points"):
        for row in meta.get(field) or []:
            found = nodes.get(row.get("id"))
            if not found or str(found[2].get("number")) != str(row.get("number")):
                raise ValueError("DESCENDANT_LABEL_MISMATCH")
            if found[1].get("article") != sid.article_id:
                raise ValueError("DESCENDANT_OWNER_MISMATCH")
            if row.get("clause_id") and found[1].get("clause") != row["clause_id"]:
                raise ValueError("DESCENDANT_PARENT_MISMATCH")
    for segment in segments:
        found = nodes.get(segment["node_id"])
        if not found:
            raise ValueError("SEGMENT_ID_MISMATCH")
        kind, segment_path, item = found
        if not (node_id in segment_path.values() or item["id"] in path.values()):
            raise ValueError("SEGMENT_OUTSIDE_CITATION")
        direct = item.get("text") or ""
        if segment["kind"] == "ArticleOpening" and kind=="article":
            if not direct.startswith(segment["text"]+"\n"):
                raise ValueError("ARTICLE_OPENING_MISMATCH")
        elif segment["kind"].lower()!=kind or segment["text"]!=direct:
            raise ValueError("SEGMENT_TEXT_MISMATCH")
    return {"status":"VERIFIED","reason":"PINNED_ARTIFACT_PATH_AND_PASSAGES","source_json_sha256":fingerprint,
            "source_version":doc.get("source_version"),"raw_node_id":node_id,"source_artifact":locator}


def revision_artifact(document, route):
    """Bind the authenticated graph reconstruction to the catalog's physical revision."""
    owner = route["law"]
    fingerprint = sha256(json.dumps(document, ensure_ascii=False, sort_keys=True, separators=(",",":")).encode()).hexdigest()
    if document["document"]["id"] != owner or fingerprint != route["document_sha256"]:
        raise ValueError("ARTIFACT_HASH_OR_OWNER_MISMATCH")
    header = dict(document["document"], source_version=route["revision"])
    return header, _index(document,owner), fingerprint, route["structured"]["key"]


def attest_citations(evidence, manifest_path, *, revisions=None):
    """Read each cited owner's file once per request. Missing mounts cannot certify a hash."""
    if not evidence:
        return
    manifest = {}
    base = None
    if manifest_path:
        try:
            file = Path(manifest_path)
            manifest = json.loads(file.read_bytes())
            if not isinstance(manifest,dict):
                manifest = {}
            base = file.parent
        except (OSError,ValueError):
            pass
    cache = dict(revisions or {})
    for ev in evidence:
        owner = ev.stable_id.document_id
        try:
            if owner not in cache:
                cache[owner] = _load(owner, manifest, base) if manifest else None
            artifact = cache[owner]
            check = _check(ev,artifact) if artifact else {"status":"UNVERIFIED","reason":"PINNED_ARTIFACT_UNAVAILABLE"}
        except OSError:
            cache[owner] = None
            check = {"status":"UNVERIFIED","reason":"PINNED_ARTIFACT_UNAVAILABLE"}
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            check = {"status":"MISMATCH","reason":str(exc) if type(exc) is ValueError else "INVALID_SOURCE_STRUCTURE"}
        if revisions and owner in revisions and check["status"] != "VERIFIED":
            check = {"status":"MISMATCH","reason":check["reason"]}
        ev.metadata["artifact_verification"] = check
