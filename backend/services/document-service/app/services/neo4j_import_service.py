"""Neo4j import service — Lift from data_import/import_data_neo4j.py.

Lift & integrate logic import từ `data_import/import_data_neo4j.py` thành
service trong document-service để:
    1. Auto-trigger sau khi parse xong law.json/relationships.json
    2. Idempotent (MERGE) — re-upload an toàn
    3. Có thể xoá cascade (xóa Document + relationships)

Usage:
    svc = Neo4jImportService(driver=get_neo4j_driver())
    result = svc.import_document(law_dict)
    result = svc.import_relationships(rel_dict)
    result = svc.delete_document(law_id)
"""
from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import Any, Dict, List, Optional

from neo4j import Driver, GraphDatabase

from app.services.document_integrity import validate_document_integrity
from app.services.relationship_contracts import resolve_endpoint, whole_clause_amendment, source_instruction

from app.core.config import (
    NEO4J_URI,
    NEO4J_USERNAME,
    NEO4J_PASSWORD,
    NEO4J_DATABASE,
)

log = logging.getLogger("document-service.neo4j_import")


def _safe_str(v: Any) -> Optional[str]:
    """Trim string or return None."""
    if v is None:
        return None
    if isinstance(v, str):
        s = v.strip()
        return s or None
    return v


def _neo4j_property(value: Any) -> Any:
    """Coerce a value into something Neo4j can store as a property.

    Neo4j only accepts primitives and arrays of primitives as property
    values. A nested map (for example the `scope` of a proof:
    `{article: "7", clause: "2"}`) is REJECTED by the server, which would
    abort the whole write and lose every other edge of the batch.

    A nested map is therefore serialised to a canonical JSON string. The
    information is preserved exactly; only the representation changes, and
    the reader can always parse it back.
    """
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if isinstance(value, (list, tuple)):
        items = [_neo4j_property(v) for v in value]
        # A list may only hold primitives; anything else is serialised too.
        if all(i is None or isinstance(i, (str, int, float, bool)) for i in items):
            return items
        return json.dumps(items, ensure_ascii=False, sort_keys=True)
    if isinstance(value, dict):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return str(value)


def _neo4j_properties(props: Dict[str, Any]) -> Dict[str, Any]:
    """Sanitize every value of a property map for Neo4j."""
    return {k: _neo4j_property(v) for k, v in (props or {}).items()}


def _infer_document_type(doc: Dict[str, Any]) -> str:
    """Đoán loại văn bản: 'Luật', 'Nghị định', 'Pháp lệnh', 'Văn bản'."""
    t = _safe_str(doc.get("type"))
    if t:
        return t
    law_id = (doc.get("id") or "").upper()
    if law_id.startswith("L"):
        return "Luật"
    if law_id.startswith("PL"):
        return "Pháp lệnh"
    return "Văn bản"


def _reference(ref: str, doc_id: str) -> tuple[str, str]:
    """Legacy standard IDs only. Opaque canonical IDs require the JSON catalog."""
    if not isinstance(ref, str) or not isinstance(doc_id, str) or not doc_id:
        raise ValueError("UNSUPPORTED_REFERENCE")
    full = re.fullmatch(re.escape(doc_id) + r"-A-(\d+[a-z]?)(?:-K(\d+[a-z]?)(?:-P([a-z\u0111]))?)?", ref, re.I)
    short = re.fullmatch(r"[Aa](\d+[a-z]?)(?:\.[Kk](\d+[a-z]?)(?:\.[Pp]([a-z\u0111]))?)?", ref, re.I)
    match = full or short
    if not match:
        raise ValueError("UNSUPPORTED_REFERENCE")
    article, clause, point = match.groups()
    node_id = ref if full else doc_id + "-A-" + article + ("-K" + clause if clause else "") + ("-P" + point if point else "")
    return node_id, "Point" if point else "Clause" if clause else "Article"


def normalize_node_id(target_ref: str, source_doc_id: str, target_doc_id: str) -> Optional[str]:
    """Compatibility helper: preserve full IDs and Unicode; existence is checked later."""
    try:
        return _reference(target_ref, target_doc_id)[0]
    except ValueError:
        return None


def _build_node_id_from_ref(ref: str, doc_id: str) -> Optional[str]:
    return normalize_node_id(ref, doc_id, doc_id)


REL_FORWARD = {
    "AMENDS":   "AMENDS",
    "ADDS":     "ADDS",
    "REPLACES": "REPLACES",
    "REPEALS":  "REPEALS",
}
REL_BACKWARD = {
    "AMENDS":   "AMENDED_BY",
    "ADDS":     "ADDED_IN",
    "REPLACES": "REPLACED_BY",
    "REPEALS":  "REPEALED_BY",
}


class Neo4jImportService:
    """Service import law.json + relationships.json vào Neo4j graph."""

    def __init__(self, driver: Optional[Driver] = None):
        if driver is not None:
            self._driver = driver
        else:
            if not all([NEO4J_URI, NEO4J_USERNAME, NEO4J_PASSWORD]):
                raise ValueError("Missing Neo4j credentials (NEO4J_URI/USERNAME/PASSWORD)")
            self._driver = GraphDatabase.driver(
                NEO4J_URI,
                auth=(NEO4J_USERNAME, NEO4J_PASSWORD),
            )
            self._driver.verify_connectivity()
        self._database = NEO4J_DATABASE or "neo4j"

    # ---------------- Schema ----------------
    def ensure_constraints(self) -> None:
        """Tạo unique constraints + indexes (idempotent)."""
        constraint_queries = [
            "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (n:Document) REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT chapter_id IF NOT EXISTS FOR (n:Chapter)   REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT article_id IF NOT EXISTS FOR (n:Article)   REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT clause_id IF NOT EXISTS FOR (n:Clause)     REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT point_id IF NOT EXISTS FOR (n:Point)       REQUIRE n.id IS UNIQUE",
        ]
        extra_indexes = [
            "CREATE INDEX article_doc IF NOT EXISTS FOR (n:Article) ON (n.document_id)",
            "CREATE INDEX clause_doc  IF NOT EXISTS FOR (n:Clause)  ON (n.document_id)",
            "CREATE INDEX point_doc   IF NOT EXISTS FOR (n:Point)   ON (n.document_id)",
        ]
        with self._driver.session(database=self._database) as session:
            for q in constraint_queries + extra_indexes:
                try:
                    session.run(q)
                except Exception as e:
                    log.warning("Constraint/Index skip: %s | %s",
                                q.split("FOR")[0].strip(), e)

    # ---------------- Document hierarchy import ----------------
    def import_document(self, doc: Dict[str, Any]) -> Dict[str, int]:
        """Commit root, hierarchy and verification together; counts are verified."""
        validate_document_integrity(doc)
        doc_id = doc["document"]["id"]
        chapters = doc.get("chapters") or []
        rows = [{"id": doc_id, "label": "Document", "parent_id": None,
                 "relationship": None, "document_id": None, "text": None}]
        def row(node, label, parent_id, relationship):
            rows.append({"id": node["id"], "label": label, "parent_id": parent_id,
                         "relationship": relationship, "document_id": doc_id,
                         "text": _safe_str(node.get("text"))})
        for chapter in chapters:
            row(chapter, "Chapter", doc_id, "HAS_CHAPTER")
        for article, chapter in self._iter_articles(chapters):
            row(article, "Article", chapter["id"], "HAS_ARTICLE")
            for clause in article.get("clauses") or []:
                row(clause, "Clause", article["id"], "HAS_CLAUSE")
                for point in clause.get("points") or []:
                    row(point, "Point", clause["id"], "HAS_POINT")
        def write(tx):
            self._tx_upsert_document(tx, doc)
            self._tx_upsert_hierarchy(tx, chapters)
            actual = tx.run("""// TASK03_VERIFY_NODES
                UNWIND $rows AS row
                OPTIONAL MATCH (n {id: row.id})
                OPTIONAL MATCH (parent {id: row.parent_id})-[link]->(n)
                WHERE type(link) = row.relationship
                WITH row, n, count(link) AS link_count
                RETURN row.id AS id, labels(n) AS labels, n.document_id AS document_id,
                       n.text AS text, link_count > 0 OR row.parent_id IS NULL AS parent_ok
                """, rows=rows).data()
            by_id = {r["id"]: r for r in actual}
            if len(actual) != len(rows) or len(by_id) != len(rows):
                raise ValueError("GRAPH_VERIFICATION: missing or ambiguous IDs")
            for expected in rows:
                found = by_id[expected["id"]]
                if (set(found["labels"] or []) != {expected["label"]}
                    or (expected["label"] != "Document" and found["document_id"] != doc_id)
                    or not found["parent_ok"] or found["text"] != expected["text"]):
                    raise ValueError("GRAPH_VERIFICATION: " + expected["id"])
        with self._driver.session(database=self._database) as session:
            self.ensure_constraints_with_session(session)
            session.execute_write(write)
        return {name: sum(r["label"] == label for r in rows) for name, label in
                (("document", "Document"), ("chapters", "Chapter"), ("articles", "Article"),
                 ("clauses", "Clause"), ("points", "Point"))}

    def ensure_constraints_with_session(self, session) -> None:
        """Same as ensure_constraints() but reuses open session (for tx)."""
        constraint_queries = [
            "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (n:Document) REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT chapter_id IF NOT EXISTS FOR (n:Chapter)   REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT article_id IF NOT EXISTS FOR (n:Article)   REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT clause_id IF NOT EXISTS FOR (n:Clause)     REQUIRE n.id IS UNIQUE",
            "CREATE CONSTRAINT point_id IF NOT EXISTS FOR (n:Point)       REQUIRE n.id IS UNIQUE",
        ]
        for q in constraint_queries:
            try:
                session.run(q)
            except Exception as exc:
                log.warning("Constraint could not be ensured: %s", exc)

    @staticmethod
    def _tx_upsert_document(tx, doc: Dict[str, Any]) -> None:
        d = doc.get("document") or {}
        tx.run(
            """
            MERGE (l:Document {id: $id})
            SET l.number            = $number,
                l.title             = $title,
                l.type              = $type,
                l.source_file       = $source_file,
                l.status            = $status,
                l.date_enacted      = $date_enacted,
                l.date_effective    = $date_effective,
                l.issuing_authority = $issuing_authority,
                l.part_note         = $part_note,
                l.effective_notes   = $effective_notes,
                l.source_version    = $source_version
            """,
            id=d.get("id"),
            number=d.get("number"),
            title=_safe_str(d.get("title")),
            type=_infer_document_type(d),
            source_file=d.get("source_file"),
            status=d.get("status"),
            date_enacted=d.get("date_enacted"),
            date_effective=d.get("date_effective"),
            issuing_authority=_safe_str(d.get("issuing_authority")),
            part_note=_safe_str(d.get("part_note")),
            effective_notes=_safe_str(d.get("effective_date_notes")),
            source_version=d.get("source_version"),
        )

    @staticmethod
    def _iter_articles(chapters: List[Dict[str, Any]]):
        """Yield (article, chapter) cho tất cả articles trong document,
        bao gồm cả articles lồng trong sections[].articles[].
        """
        for c in chapters:
            for a in c.get("articles", []) or []:
                yield a, c
            for s in c.get("sections", []) or []:
                for a in s.get("articles", []) or []:
                    yield a, c

    @staticmethod
    def _tx_upsert_hierarchy(tx, chapters: List[Dict[str, Any]]) -> None:
        """Upsert chapters + articles + clauses + points trong 1 transaction.

        Lưu ý: Articles có thể nằm trực tiếp trong chapter hoặc trong
        section (chapter → sections[].articles). Cả 2 đều được import.
        """
        # --- Chapters ---
        ch_rows = [
            {
                "id": c.get("id"),
                "document_id": c.get("document_id") or (c.get("id") and c["id"].rsplit("-CH-", 1)[0]),
                "number": c.get("number"),
                "title": _safe_str(c.get("title")),
            }
            for c in chapters if c.get("id")
        ]
        if ch_rows:
            # Gộp UNWIND MERGE và MATCH luôn trong cùng 1 query (Neo4j không
            # cho phép MATCH không có RETURN/FINISH ở cuối).
            tx.run(
                """
                UNWIND $rows AS row
                MERGE (c:Chapter {id: row.id})
                SET c.document_id = row.document_id,
                    c.number      = row.number,
                    c.title       = row.title
                WITH c, row
                MATCH (d:Document {id: row.document_id})
                MERGE (d)-[:HAS_CHAPTER]->(c)
                """,
                rows=ch_rows,
            )

        # --- Articles (cả trong chapter lẫn trong sections) ---
        art_rows = []
        for a, c in Neo4jImportService._iter_articles(chapters):
            if a.get("id"):
                art_rows.append({
                    "id": a.get("id"),
                    "document_id": a.get("document_id") or c.get("document_id"),
                    "chapter_id": a.get("chapter_id") or c.get("id"),
                    "number": a.get("number"),
                    "title": _safe_str(a.get("title")),
                    "text": _safe_str(a.get("text")),
                })
        if art_rows:
            tx.run(
                """
                UNWIND $rows AS row
                MERGE (a:Article {id: row.id})
                SET a.document_id = row.document_id,
                    a.chapter_id  = row.chapter_id,
                    a.number      = row.number,
                    a.title       = row.title,
                    a.text        = row.text
                WITH a, row
                MATCH (c:Chapter {id: row.chapter_id})
                MERGE (c)-[:HAS_ARTICLE]->(a)
                """,
                rows=art_rows,
            )

        # --- Clauses ---
        cl_rows = []
        for a, c in Neo4jImportService._iter_articles(chapters):
            for k in a.get("clauses", []) or []:
                if k.get("id"):
                    cl_rows.append({
                        "id": k.get("id"),
                        "document_id": k.get("document_id") or a.get("document_id"),
                        "article_id": k.get("article_id") or a.get("id"),
                        "number": k.get("number"),
                        "text": _safe_str(k.get("text")),
                    })
        if cl_rows:
            tx.run(
                """
                UNWIND $rows AS row
                MERGE (k:Clause {id: row.id})
                SET k.document_id = row.document_id,
                    k.article_id  = row.article_id,
                    k.number      = row.number,
                    k.text        = row.text
                WITH k, row
                MATCH (a:Article {id: row.article_id})
                MERGE (a)-[:HAS_CLAUSE]->(k)
                """,
                rows=cl_rows,
            )

        # --- Points ---
        pt_rows = []
        for a, c in Neo4jImportService._iter_articles(chapters):
            for k in a.get("clauses", []) or []:
                for p in k.get("points", []) or []:
                    if p.get("id"):
                        pt_rows.append({
                            "id": p.get("id"),
                            "document_id": p.get("document_id") or k.get("document_id"),
                            "clause_id": p.get("clause_id") or k.get("id"),
                            "article_id": k.get("article_id") or a.get("id"),
                            "number": p.get("number"),
                            "text": _safe_str(p.get("text")),
                        })
        if pt_rows:
            tx.run(
                """
                UNWIND $rows AS row
                MERGE (p:Point {id: row.id})
                SET p.document_id = row.document_id,
                    p.clause_id   = row.clause_id,
                    p.article_id  = row.article_id,
                    p.number      = row.number,
                    p.text        = row.text
                WITH p, row
                MATCH (k:Clause {id: row.clause_id})
                MERGE (k)-[:HAS_POINT]->(p)
                """,
                rows=pt_rows,
            )

    # ---------------- Relationships import ----------------
    def import_relationships(self, rel_file: Dict[str, Any]) -> int:
        """Legacy integer result; diagnostics also available as last_relationship_report."""
        report = self.import_relationships_detailed(rel_file)
        if any(report[k] for k in ("pending", "invalid", "failed")):
            log.warning("Legacy relationship caller must review diagnostics: %s", report)
        return len(report["imported"])

    def import_relationships_detailed(self, rel_file: Dict[str, Any], *,
                                      source_document: dict | None = None,
                                      target_document: dict | None = None,
                                      source_title_evidence: str | None = None) -> dict:
        """Verify each endpoint and atomically MERGE its two directed edges.

        Replaying the same canonical payload retries pending edges idempotently.
        No endpoint is created here. Fixed labels/types are the only interpolations.
        """
        report = {k: [] for k in ("imported", "pending", "invalid", "failed", "skipped")}
        self.last_relationship_report = report
        if not isinstance(rel_file, dict):
            report["invalid"].append({"code": "INVALID_ENVELOPE"})
            return report
        source_id = rel_file.get("source_document") or rel_file.get("source_document_id") or rel_file.get("source")
        target_id = rel_file.get("target_document") or rel_file.get("target_document_id") or rel_file.get("target")
        records = rel_file.get("relationships")
        if not isinstance(source_id, str) or not source_id or not isinstance(target_id, str) or not target_id or not isinstance(records, list):
            report["invalid"].append({"code": "INVALID_ENVELOPE"})
            return report
        def endpoint(ref, doc_id, document, side):
            if document is not None:
                if (document.get("document") or {}).get("id") != doc_id:
                    raise ValueError(side + "_DOCUMENT_MISMATCH")
                entry, errors = resolve_endpoint({"document_id": doc_id, "ref": ref}, document, side.lower())
                if errors:
                    raise ValueError(";".join(errors))
                return entry["node"]["id"], entry["level"].capitalize(), entry
            return (*_reference(ref, doc_id), None)
        seen = set()
        with self._driver.session(database=self._database) as session:
            for index, edge in enumerate(records):
                item = {"index": index, "source_document": source_id, "target_document": target_id,
                        "relationship": edge}
                try:
                    if not isinstance(edge, dict):
                        raise ValueError("INVALID_RELATIONSHIP")
                    operation = edge.get("type") or edge.get("relationship")
                    if operation not in REL_FORWARD:
                        raise ValueError("UNSUPPORTED_OPERATION")
                    sid, slabel, source = endpoint(edge.get("source_ref") or edge.get("source"), source_id, source_document, "SOURCE")
                    tid, tlabel, target = endpoint(edge.get("target_ref") or edge.get("target"), target_id, target_document, "TARGET")
                    if slabel not in {"Article", "Clause", "Point"} or tlabel not in {"Article", "Clause", "Point"}:
                        raise ValueError("UNSUPPORTED_LABEL")
                    item.update(source_ref=sid, target_ref=tid, source_label=slabel, target_label=tlabel, type=operation)
                    proof = {}
                    basis = whole_clause_amendment(source, source_document, target_document, target_id)
                    if basis:
                        if source_title_evidence != basis["document_title"]:
                            raise ValueError("SOURCE_DOCUMENT_TITLE_UNVERIFIED")
                        if operation != "AMENDS" or not target or target["parts"] != source_instruction(source)["parts"]:
                            raise ValueError("TARGET_OR_OPERATION_MISMATCH")
                        proof = {"source_instruction": basis["instruction"], "source_text": basis["quoted_text"],
                                 "source_document_title": basis["document_title"], "target_text": target["node"]["text"],
                                 "basis": basis["basis"]}
                        for side, doc in (("source", source_document), ("target", target_document)):
                            raw = json.dumps(doc, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()
                            proof[side + "_json_sha256"] = hashlib.sha256(raw).hexdigest()
                    identity = (sid, tid, operation)
                    if identity in seen:
                        report["skipped"].append({**item, "code": "DUPLICATE_INPUT"})
                        continue
                    seen.add(identity)
                except (ValueError, TypeError, AttributeError) as exc:
                    report["invalid"].append({**item, "code": str(exc)})
                    continue
                def write(tx):
                    for side, node_id, owner, label in (("SOURCE", sid, source_id, slabel), ("TARGET", tid, target_id, tlabel)):
                        matches = tx.run("""// TASK03_ENDPOINT
                            MATCH (n {id: $node_id})
                            RETURN n.id AS id, labels(n) AS labels, n.document_id AS document_id
                            """, node_id=node_id).data()
                        if not matches:
                            return "pending", side + "_NODE_MISSING"
                        if len(matches) != 1 or set(matches[0]["labels"] or []) != {label}:
                            return "invalid", side + "_NODE_LABEL_MISMATCH"
                        if matches[0]["document_id"] != owner:
                            return "invalid", side + "_NODE_OWNER_MISMATCH"
                    # Both MERGEs are in one transaction/query; never one direction alone.
                    count = tx.run(f"""// TASK03_PAIR
                        MATCH (a:{slabel} {{id: $src_id}}), (b:{tlabel} {{id: $tgt_id}})
                        WHERE a.document_id = $src_doc AND b.document_id = $tgt_doc
                          AND (size(keys($proof)) = 0 OR
                              (a.text = $proof.source_text AND a.title = $proof.source_instruction
                               AND b.text = $proof.target_text))
                        MERGE (a)-[r:{REL_FORWARD[operation]}]->(b)
                        MERGE (b)-[back:{REL_BACKWARD[operation]}]->(a)
                        SET r += $proof, back += $proof, r.reason = $reason, back.reason = $reason,
                            r.source_ref = $src_id, r.target_ref = $tgt_id,
                            back.source_ref = $tgt_id, back.target_ref = $src_id,
                            r.target_label = $tgt_label, back.target_label = $src_label
                        RETURN count(r) AS n, count(back) AS backward
                        """, src_id=sid, tgt_id=tid, src_doc=source_id, tgt_doc=target_id,
                        proof=proof, src_label=slabel, tgt_label=tlabel, reason=edge.get("description") or edge.get("reason")).single()
                    if not count or count["n"] != 1 or count["backward"] != 1:
                        raise ValueError("EDGE_VERIFICATION_FAILED")
                    return "imported", "IMPORTED"
                try:
                    status, code = session.execute_write(write)
                    report[status].append({**item, "code": code})
                except Exception as exc:
                    report["failed"].append({**item, "code": "GRAPH_WRITE_FAILED", "error": str(exc)})
        if any(report[k] for k in ("pending", "invalid", "failed")):
            log.warning("Relationship import incomplete: %s", {k: len(v) for k, v in report.items()})
        return report

    # ---------------- Proof-backed relationships ----------------
    def import_proof_relationships(self, verified_edges: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Write VERIFIED amendment edges with their proof provenance.

        `verified_edges` are edges whose source unit, target unit and text
        were already proven against the structured JSON of both documents.
        This method re-verifies every endpoint in the graph before it writes,
        so an edge can never be attached to a node that does not exist, does
        not belong to the declared document, or whose stored text differs
        from the proven text.

        An edge that fails the guard is REFUSED. It is never repaired, never
        partially written and never silently dropped.
        """
        report: Dict[str, Any] = {"imported": [], "refused": []}
        seen: set = set()
        with self._driver.session(database=self._database) as session:
            for edge in verified_edges or []:
                item = {
                    "source_id": edge.get("source_id"),
                    "source_label": edge.get("source_label"),
                    "source_document_id": edge.get("source_document_id"),
                    "target_id": edge.get("target_id"),
                    "target_label": edge.get("target_label"),
                    "target_document_id": edge.get("target_document_id"),
                    "operation": edge.get("operation"),
                }
                try:
                    operation = edge.get("operation")
                    if operation not in REL_FORWARD:
                        raise ValueError("UNSUPPORTED_OPERATION")
                    slabel, tlabel = item["source_label"], item["target_label"]
                    if slabel not in {"Article", "Clause", "Point"} or tlabel not in {"Article", "Clause", "Point"}:
                        raise ValueError("UNSUPPORTED_LABEL")
                    src_id = item["source_id"]
                    tgt_id = item["target_id"]
                    src_doc = item["source_document_id"]
                    tgt_doc = item["target_document_id"]
                    if not src_id or not tgt_id or not src_doc or not tgt_doc or src_doc == tgt_doc:
                        raise ValueError("INVALID_ENDPOINTS")
                    identity = (src_id, tgt_id, operation)
                    if identity in seen:
                        raise ValueError("DUPLICATE_INPUT")
                    seen.add(identity)
                    proof = edge.get("proof") or {}
                    if not proof.get("proof_status") == "valid":
                        raise ValueError("PROOF_NOT_VERIFIED")
                except (ValueError, TypeError, AttributeError) as exc:
                    report["refused"].append({**item, "code": str(exc)})
                    continue

                def write(tx, src_id=src_id, tgt_id=tgt_id, src_doc=src_doc, tgt_doc=tgt_doc,
                          slabel=slabel, tlabel=tlabel, operation=operation, proof=proof, edge=edge):
                    # Neo4j only accepts primitives as property values. A proof
                    # carries a nested `scope` map, which the server rejects;
                    # it is serialised to canonical JSON so nothing is lost and
                    # the whole batch is not aborted.
                    proof_props = _neo4j_properties(proof)
                    for side, node_id, owner, label in (("SOURCE", src_id, src_doc, slabel),
                                                       ("TARGET", tgt_id, tgt_doc, tlabel)):
                        matches = tx.run("""// TASK07G4P2_PROOF_ENDPOINT
                            MATCH (n {id: $node_id})
                            RETURN n.id AS id, labels(n) AS labels, n.document_id AS document_id,
                                   n.text AS text
                            """, node_id=node_id).data()
                        if not matches:
                            return "refused", side + "_NODE_MISSING"
                        if len(matches) != 1 or set(matches[0]["labels"] or []) != {label}:
                            return "refused", side + "_NODE_LABEL_MISMATCH"
                        if matches[0]["document_id"] != owner:
                            return "refused", side + "_NODE_OWNER_MISMATCH"
                        expected_text = (proof.get("source_text")
                                         if side == "SOURCE" else proof.get("target_text"))
                        stored_text = (matches[0]["text"] or "").strip()
                        if expected_text is not None and stored_text != expected_text:
                            return "refused", side + "_NODE_TEXT_MISMATCH"
                    count = tx.run(f"""// TASK07G4P2_PROOF_PAIR
                        MATCH (a:{slabel} {{id: $src_id}}), (b:{tlabel} {{id: $tgt_id}})
                        WHERE a.document_id = $src_doc AND b.document_id = $tgt_doc
                          AND (size(keys($proof)) = 0 OR
                              (a.text = $proof.source_text AND b.text = $proof.target_text))
                        MERGE (a)-[r:{REL_FORWARD[operation]}]->(b)
                        MERGE (b)-[back:{REL_BACKWARD[operation]}]->(a)
                        SET r += $proof_props, back += $proof_props,
                            r.reason = $reason, back.reason = $reason,
                            r.source_ref = $src_id, r.target_ref = $tgt_id,
                            back.source_ref = $tgt_id, back.target_ref = $src_id,
                            r.target_label = $tgt_label, back.target_label = $src_label,
                            r.proof_status = 'valid',
                            back.proof_status = 'valid'
                        RETURN count(r) AS n, count(back) AS backward
                        """, src_id=src_id, tgt_id=tgt_id, src_doc=src_doc, tgt_doc=tgt_doc,
                        proof=proof, proof_props=proof_props,
                        src_label=slabel, tgt_label=tlabel,
                        reason=(edge.get("proof") or {}).get("source_instruction")).single()
                    if not count or count["n"] != 1 or count["backward"] != 1:
                        raise ValueError("EDGE_VERIFICATION_FAILED")
                    return "imported", "IMPORTED"

                try:
                    status, code = session.execute_write(write)
                    report[status].append({**item, "code": code})
                except Exception as exc:
                    report["refused"].append({**item, "code": "GRAPH_WRITE_FAILED", "error": str(exc)})
        if report["refused"]:
            log.warning("Proof relationship import incomplete: %s",
                        {"imported": len(report["imported"]), "refused": len(report["refused"])})
        return report

    # ---------------- Delete cascade ----------------
    def delete_document(self, law_id: str) -> Dict[str, int]:
        """Xoá toàn bộ Document + chapters/articles/clauses/points
        + forward/backward relationships liên quan.

        Returns dict đếm số node/edge đã xoá.
        """
        with self._driver.session(database=self._database) as session:
            # First: DETACH all nodes belonging to this doc_id.
            # DETACH deletes relationships too.
            doc_res = session.run(
                """
                MATCH (n) WHERE n.document_id = $doc_id
                DETACH DELETE n
                RETURN count(n) AS n
                """,
                doc_id=law_id,
            ).single()

            # Then: delete Document root if exists
            root_res = session.run(
                """
                MATCH (d:Document {id: $doc_id})
                DETACH DELETE d
                RETURN count(d) AS n
                """,
                doc_id=law_id,
            ).single()

        return {
            "children_deleted": doc_res["n"] if doc_res else 0,
            "document_deleted": root_res["n"] if root_res else 0,
        }

    def close(self) -> None:
        self._driver.close()
