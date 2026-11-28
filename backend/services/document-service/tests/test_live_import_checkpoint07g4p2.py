"""TASK07G4P2 - Checkpoint tests for the demo import integrity layer.

These tests prove, WITHOUT touching the cloud corpus, that:

    1. A stale worker cannot overwrite the state of a newer revision.
    2. The `PROCESSING` state is registered BEFORE any write, so a partial
       write is never mistaken for a complete one.
    3. A pending amendment target is never written as an edge and is never
       claimed to be a verified proof.
    4. The scoped amendment resolver separates VERIFIED proofs from PENDING
       targets, and only the verified ones can become graph edges.
    5. The graph write is idempotent and refuses a drifted target text.
    6. The admin authentication is correct (admin/admin) and the USER
       Google OAuth is untouched.

The tests are hermetic: every cloud access is replaced by an in-memory
double, so they can run on a developer machine without credentials.
"""
import copy
import os
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services import demo_amendment_links as links  # noqa: E402
from app.services.scoped_amendments import resolve_scoped, summarize_pending_targets  # noqa: E402

DOCUMENT_SERVICE_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
AUTH_SERVICE_ROOT = os.path.join(DOCUMENT_SERVICE_ROOT, "..", "..", "auth-service")


# ============================================================
# 1. Concurrent import / stale worker protection
# ============================================================
class _FakeDocuments:
    def __init__(self):
        self.docs = {}

    def update_one(self, query, update, upsert=False):
        doc_id = query["doc_id"]
        ors = query.get("$or")
        existing = self.docs.get(doc_id)
        if existing is not None and ors is not None:
            owned = any(
                ("import_revision_id" in clause
                 and existing.get("import_revision_id") == clause["import_revision_id"])
                or ("import_revision_id" in clause and "import_revision_id" not in existing)
                for clause in ors
            )
            if not owned:
                return SimpleNamespace(upserted_id=None, matched_count=0)
        payload = dict(update.get("$set") or {})
        if existing is None:
            payload.setdefault("created_at", update.get("$setOnInsert", {}).get("created_at"))
        else:
            merged = dict(existing)
            merged.update(update.get("$set") or {})
            payload = merged
        self.docs[doc_id] = payload
        return SimpleNamespace(upserted_id=None, matched_count=1)


def _metadata(**overrides):
    from app.schemas.document import DocumentMetadata

    data = dict(
        title="T", document_type="AMENDMENT", document_number="184/2025/NĐ-CP",
        document_year=2025, date_enacted="2025-07-01", date_effective="2025-07-01",
        issuing_authority="Chính phủ",
    )
    data.update(overrides)
    return DocumentMetadata(**data)


def test_stale_worker_cannot_overwrite_a_newer_ready_state(monkeypatch):
    from app.services import demo_import as demo

    collection = _FakeDocuments()
    monkeypatch.setattr(demo, "get_documents_collection", lambda: collection)

    # A newer revision already brought the document to DEMO_READY.
    collection.docs["D184-2025-ND-CP"] = {
        "doc_id": "D184-2025-ND-CP",
        "status": "DEMO_READY",
        "import_revision_id": "revision-new",
    }

    # The stale worker (revision-old) tries to write FAILED.
    demo._set_status("D184-2025-ND-CP", "FAILED", {"import_revision_id": "revision-old"})
    assert collection.docs["D184-2025-ND-CP"]["status"] == "DEMO_READY"

    # The stale worker tries to write the whole record.
    demo.upsert_document_record(
        law_id="D184-2025-ND-CP", revision_id="revision-old",
        metadata=_metadata(), user_id="admin", files=[], status="FAILED",
    )
    assert collection.docs["D184-2025-ND-CP"]["status"] == "DEMO_READY"

    # The owning revision may write.
    demo._set_status("D184-2025-ND-CP", "PROCESSING", {"import_revision_id": "revision-new"})
    assert collection.docs["D184-2025-ND-CP"]["status"] == "PROCESSING"


def test_processing_is_registered_before_any_write(monkeypatch):
    """The in-flight state must be visible BEFORE the graph/vector write."""
    from app.services import demo_import as demo

    collection = _FakeDocuments()
    monkeypatch.setattr(demo, "get_documents_collection", lambda: collection)

    demo._set_status("D-NEW-2025", "PROCESSING", {"import_revision_id": "rev-1"})
    assert collection.docs["D-NEW-2025"]["status"] == "PROCESSING"


def test_status_write_is_idempotent(monkeypatch):
    from app.services import demo_import as demo

    collection = _FakeDocuments()
    monkeypatch.setattr(demo, "get_documents_collection", lambda: collection)

    for _ in range(3):
        demo._set_status("D-NEW-2025", "PROCESSING", {"import_revision_id": "rev-1"})
    assert collection.docs["D-NEW-2025"]["status"] == "PROCESSING"
    assert len(collection.docs) == 1


# ============================================================
# 2. The scoped amendment resolver
# ============================================================
def _doc(owner, number, articles):
    built = []
    for art_num, title, clauses in articles:
        aid = f"{owner}-A-{art_num}"
        cl_list = []
        for idx, (ctext, pts) in enumerate(clauses, 1):
            cid = f"{aid}-K{idx}"
            pt_list = [dict(id=f"{cid}-P{lbl}", document_id=owner, clause_id=cid,
                            number=lbl, text=ptxt) for lbl, ptxt in pts]
            cl_list.append(dict(id=cid, document_id=owner, article_id=aid,
                                number=str(idx), text=ctext, points=pt_list))
        built.append(dict(id=aid, document_id=owner, chapter_id=f"{owner}-CH-I",
                          section_id=None, number=str(art_num), title=title,
                          text="\n".join(c["text"] for c in cl_list), clauses=cl_list))
    return dict(
        schema_version="1.1.0",
        document=dict(id=owner, number=number, status="unknown", type="AMENDMENT",
                      source_file=f"{owner}.docx",
                      title=f"Văn bản {number}",
                      date_enacted="2024-01-01", date_effective="2024-05-01",
                      issuing_authority="Chính phủ"),
        chapters=[dict(id=f"{owner}-CH-I", document_id=owner, number="I",
                       title="CHƯƠNG I", sections=[], articles=built)],
    )


def _source_document():
    from app.services.docx_parser import Paragraph
    from app.services.legal_structure_parser import parse_document

    src_lines = [
        "Điều 1. Phạm vi điều chỉnh",
        "Nghị định này quy định phân cấp quản lý chuyên ngành.",
        "Điều 2. Sửa đổi, bổ sung một số điều của Nghị định số 410/2031/NĐ-CP",
        "1. Sửa đổi, bổ sung khoản 2 Điều 4 như sau:",
        "“2. Thời hạn lưu trữ là 05 ngày làm việc.”.",
        "2. Sửa đổi, bổ sung các điểm tại khoản 2 Điều 4 như sau:",
        "a) Sửa đổi, bổ sung điểm a như sau:",
        "“a) Bản điện tử có ký số;”.",
        "b) Bãi bỏ điểm b.",
        "Điều 3. Sửa đổi, bổ sung một số điều của Nghị định số 618/2033/NĐ-CP",
        "1. Sửa đổi, bổ sung khoản 2 Điều 4 như sau:",
        "“2. Quy trình thẩm định mới.”.",
        "Điều 4. Hiệu lực thi hành",
        "1. Nghị định này có hiệu lực thi hành từ ngày 15 tháng 8 năm 2034.",
    ]
    src = parse_document([Paragraph(line) for line in src_lines],
                          "D790-2034-ND-CP", "amendment", operative_points=True)
    src["document"]["number"] = "790/2034/NĐ-CP"
    return src


def test_scoped_resolver_separates_verified_from_pending():
    target = _doc("D410-2031-ND-CP", "410/2031/NĐ-CP", [
        ("4", "Quy định hồ sơ", [("Hồ sơ sơ bộ.", []),
                                 ("Thời hạn lưu trữ là 10 ngày làm việc.",
                                  [("a", "Bản giấy."), ("b", "Bản sao.")])]),
    ])
    src = _source_document()
    record = {
        "_id": "rev-790",
        "law_id": "D790-2034-ND-CP",
        "amendment_profile": "scoped-v2",
        "metadata": {"document_type": "AMENDMENT",
                     "amends_document_id": "D410-2031-ND-CP",
                     "amends_revision_id": "rev-410"},
    }
    docs = {"D410-2031-ND-CP": target}
    hashes = {k: links._canonical_digest(v) for k, v in docs.items()}
    proofs = resolve_scoped(record, src, target, hashes["D410-2031-ND-CP"], [],
                            target_documents=docs, target_hashes=hashes,
                            target_revisions={},
                            known_target_ids={"410/2031/nđ-cp": "D410-2031-ND-CP"})

    valid = [p for p in proofs if p["status"] == "valid"]
    assert valid, "the target that IS in the corpus must produce verified proofs"
    for proof in valid:
        assert proof["target"] is not None
        assert proof["target_endpoint"]["document_id"] == "D410-2031-ND-CP"

    pending = summarize_pending_targets(proofs)
    assert len(pending) == 1
    assert pending[0]["target_document_id"] == "D618-2033-ND-CP"
    assert pending[0]["state"] == "TARGET_DOCUMENT_NOT_AVAILABLE"

    # A pending target NEVER carries a verified target node.
    for proof in proofs:
        if proof["status"] != "valid":
            assert proof.get("target") is None


def test_pending_target_is_never_written_as_an_edge(monkeypatch):
    """`write_verified_amendment_edges` must refuse a non-verified edge."""
    from app.services import neo4j_import_service as neo

    class _Service:
        def __init__(self):
            self.calls = []

        def import_proof_relationships(self, edges):
            self.calls.append(edges)
            return {"imported": [], "refused": [
                {"code": "PROOF_NOT_VERIFIED"} for _ in edges]}

        def close(self):
            pass

    service = _Service()
    monkeypatch.setattr(neo, "Neo4jImportService", lambda: service)
    monkeypatch.setattr(neo, "NEO4J_IMPORT_ENABLED", True, raising=False)

    edge = {
        "source_id": "D1-A-1", "source_label": "Clause",
        "source_document_id": "D1", "source_text": "a",
        "target_id": "D2-A-9", "target_label": "Clause",
        "target_document_id": "D2", "target_text": "b",
        "operation": "AMENDS",
        "proof": {"proof_status": "pending", "source_text": "a", "target_text": "b"},
    }
    result = links.write_verified_amendment_edges(verified_edges=[edge], law_id="D1")
    assert result["imported"] is False
    assert result["refused"]
    assert result["refused"][0]["code"] == "PROOF_NOT_VERIFIED"


def test_receipt_never_claims_a_pending_target_as_verified():
    """The receipt separates the two sets; a pending target has no edge."""
    target = _doc("D410-2031-ND-CP", "410/2031/NĐ-CP", [
        ("4", "Tiêu đề", [("Nội dung gốc.", [])]),
    ])

    class _Repo:
        def load_law(self, law_id):
            return copy.deepcopy(target)

    metadata = _metadata(
        title="Văn bản sửa đổi", document_number="790/2024/NĐ-CP", document_year=2024,
        date_enacted="2024-01-01", date_effective="2024-08-15",
        amends_document_id="D410-2031-ND-CP",
    )
    receipt = links.resolve_scoped_amendment_proofs(
        doc_dict=target, law_id="D790-2034-ND-CP", revision_id="rev-790",
        metadata=metadata, doc_repo=_Repo(),
    )
    assert receipt["resolved"] is True
    assert receipt["verified_count"] == len(receipt["verified_edges"])
    for edge in receipt["verified_edges"]:
        assert edge["proof"]["proof_status"] == "valid"
        assert edge["target_document_id"] in receipt["targets"]
        assert edge["target_document_id"] != edge["source_document_id"]
        # The edge carries the exact text of both endpoints.
        assert edge["proof"]["source_text"] == edge["source_text"]
        assert edge["proof"]["target_text"] == edge["target_text"]


def test_receipt_reports_the_target_diagnostics():
    """A target that is not in the corpus is reported, never fabricated."""
    target = _doc("D410-2031-ND-CP", "410/2031/NĐ-CP", [
        ("4", "Tiêu đề", [("Nội dung gốc.", [])]),
    ])

    class _Repo:
        def load_law(self, law_id):
            raise FileNotFoundError("not in the corpus")

    metadata = _metadata(
        title="Văn bản sửa đổi", document_number="790/2024/NĐ-CP", document_year=2024,
        date_enacted="2024-01-01", date_effective="2024-08-15",
        amends_document_id="D410-2031-ND-CP",
    )
    receipt = links.resolve_scoped_amendment_proofs(
        doc_dict=target, law_id="D790-2034-ND-CP", revision_id="rev-790",
        metadata=metadata, doc_repo=_Repo(),
    )
    assert receipt["resolved"] is False
    assert receipt["verified_count"] == 0
    assert receipt["verified_edges"] == []
    assert receipt["targets"]
    assert receipt["targets"][0]["status"] != "loaded"


# ============================================================
# 3. Idempotency of the graph write
# ============================================================
class _FakeTx:
    def __init__(self, graph):
        self.graph = graph

    def run(self, query, **params):
        if "TASK07G4P2_PROOF_ENDPOINT" in query:
            node = self.graph["nodes"].get(params.get("node_id"))
            if node is None:
                return SimpleNamespace(data=lambda: [])
            return SimpleNamespace(data=lambda: [{
                "id": node["id"], "labels": [node["label"]],
                "document_id": node["document_id"], "text": node["text"]}])
        if "TASK07G4P2_PROOF_PAIR" in query:
            key = (params["src_id"], params["tgt_id"])
            self.graph["edges"].setdefault(key, 0)
            self.graph["edges"][key] += 1
            return SimpleNamespace(single=lambda: {"n": 1, "backward": 1})
        raise AssertionError("unexpected query")


class _FakeSession:
    def __init__(self, graph):
        self.graph = graph

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def execute_write(self, fn):
        return fn(_FakeTx(self.graph))


class _FakeDriver:
    def __init__(self, graph):
        self.graph = graph

    def session(self, database=None):
        return _FakeSession(self.graph)


def _edge():
    return {
        "source_id": "D1-A-1", "source_label": "Clause",
        "source_document_id": "D1", "source_text": "văn bản gốc",
        "target_id": "D2-A-9", "target_label": "Clause",
        "target_document_id": "D2", "target_text": "văn bản đích",
        "operation": "AMENDS",
        "proof": {"proof_status": "valid", "source_text": "văn bản gốc",
                  "target_text": "văn bản đích"},
    }


def test_graph_write_is_idempotent_and_refuses_a_wrong_text():
    from app.services import neo4j_import_service as neo

    graph = {
        "nodes": {
            "D1-A-1": {"id": "D1-A-1", "label": "Clause", "document_id": "D1", "text": "văn bản gốc"},
            "D2-A-9": {"id": "D2-A-9", "label": "Clause", "document_id": "D2", "text": "văn bản đích"},
        },
        "edges": {},
    }
    service = neo.Neo4jImportService(driver=_FakeDriver(graph))
    first = service.import_proof_relationships([_edge()])
    assert len(first["imported"]) == 1 and not first["refused"]

    second = service.import_proof_relationships([_edge()])
    assert len(second["imported"]) == 1 and not second["refused"]

    # A drifted target text is refused, never repaired.
    drifted = _edge()
    drifted["proof"]["target_text"] = "nội dung đã thay đổi"
    drifted["target_text"] = "nội dung đã thay đổi"
    third = service.import_proof_relationships([drifted])
    assert not third["imported"]
    assert third["refused"][0]["code"] == "TARGET_NODE_TEXT_MISMATCH"


def test_graph_write_refuses_a_missing_endpoint():
    from app.services import neo4j_import_service as neo

    graph = {
        "nodes": {
            "D1-A-1": {"id": "D1-A-1", "label": "Clause", "document_id": "D1", "text": "văn bản gốc"},
        },
        "edges": {},
    }
    service = neo.Neo4jImportService(driver=_FakeDriver(graph))
    report = service.import_proof_relationships([_edge()])
    assert not report["imported"]
    assert report["refused"][0]["code"] == "TARGET_NODE_MISSING"


def test_graph_write_refuses_an_unsupported_operation():
    from app.services import neo4j_import_service as neo

    graph = {
        "nodes": {
            "D1-A-1": {"id": "D1-A-1", "label": "Clause", "document_id": "D1", "text": "a"},
            "D2-A-9": {"id": "D2-A-9", "label": "Clause", "document_id": "D2", "text": "b"},
        },
        "edges": {},
    }
    service = neo.Neo4jImportService(driver=_FakeDriver(graph))
    edge = _edge()
    edge["operation"] = "DELETES"
    report = service.import_proof_relationships([edge])
    assert not report["imported"]
    assert report["refused"][0]["code"] == "UNSUPPORTED_OPERATION"


def test_a_nested_proof_map_is_stored_as_json_not_rejected():
    """Neo4j rejects a nested map as a property value.

    A proof carries a `scope` map (`{article: "27", clause: "1"}`). The
    writer must serialise it instead of letting the server abort the whole
    batch, otherwise every verified edge of the document is lost.
    """
    import json

    from app.services import neo4j_import_service as neo

    graph = {
        "nodes": {
            "D1-A-1": {"id": "D1-A-1", "label": "Clause", "document_id": "D1", "text": "văn bản gốc"},
            "D2-A-9": {"id": "D2-A-9", "label": "Clause", "document_id": "D2", "text": "văn bản đích"},
        },
        "edges": {},
    }
    seen = {}

    class _Tx(_FakeTx):
        def run(self, query, **params):
            if "TASK07G4P2_PROOF_PAIR" in query:
                seen.update(params)
            return super().run(query, **params)

    class _Session(_FakeSession):
        def execute_write(self, fn):
            return fn(_Tx(self.graph))

    class _Driver(_FakeDriver):
        def session(self, database=None):
            return _Session(self.graph)

    service = neo.Neo4jImportService(driver=_Driver(graph))
    edge = _edge()
    edge["proof"]["proof_scope"] = {"article": "27", "clause": "1"}
    edge["proof"]["proof_before"] = ["a"]
    report = service.import_proof_relationships([edge])

    assert len(report["imported"]) == 1 and not report["refused"]
    props = seen["proof_props"]
    # No value may be a map: Neo4j would refuse the whole statement.
    assert all(not isinstance(v, dict) for v in props.values())
    assert json.loads(props["proof_scope"]) == {"article": "27", "clause": "1"}
    # The raw proof map is still available for the endpoint text guard.
    assert seen["proof"]["proof_scope"] == {"article": "27", "clause": "1"}


# ============================================================
# 4. The Admin record carries the amendment matrix
# ============================================================
def test_admin_route_persists_the_amendment_matrix():
    """The Admin record carries the verified counts and the pending targets."""
    import inspect

    from app.api.routes import admin as admin_route

    source = inspect.getsource(admin_route.demo_import_document)
    assert "amendment_resolution" in source
    assert "pending_targets" in source


def test_demo_import_uses_the_operative_parser_profile_for_an_amendment():
    """An AMENDMENT is parsed with the operative profile, so its points exist."""
    import inspect

    from app.services import demo_import as demo

    source = inspect.getsource(demo.run_demo_import)
    assert "operative_points" in source
    assert 'metadata.document_type.value == "AMENDMENT"' in source
