"""Exercise production registration, parsing, CAS and writer adapters with isolated fake services."""
import copy
import json
from io import BytesIO
from contextlib import nullcontext
from types import SimpleNamespace as NS

import pytest

from app.services import document_processing_service as proc, revision_service as rev
from app.services import revision_staging as pipeline, revision_writers as adapters
from app.services.docx_parser import Paragraph
from test_batch07b2 import file
from test_ingestion07b1 import Background, env, finish, metadata
from test_revision_foundation07g3q import Collection


class Session:
    def __init__(self, store, name):
        self.store, self.name = store, name

    def execute_read(self, fn):
        return fn(self)

    def execute_write(self, fn):
        saved = copy.deepcopy(self.store.nodes[self.name])
        try:
            return fn(self)
        except Exception:
            self.store.nodes[self.name] = saved
            raise

    def run(self, query, rows=None):
        if query.startswith("CALL db.info"):
            result = {"id": self.store.ids[self.name]}
        elif query == adapters.CONSTRAINT:
            result = {"count": int(self.store.constraint)}
        else:
            assert query == adapters.WRITE_GRAPH
            bucket = self.store.nodes[self.name]
            count = 0
            for row in rows:
                count += bucket.setdefault(row["stage_id"], dict(row)) == row
            if self.store.fail == "neo4j":
                raise TimeoutError("graph")
            result = {"count": count}
        return NS(single=lambda strict: result)


class Index:
    def __init__(self, store, host):
        self.store, self.host = store, host

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def upsert(self, vectors, namespace):
        bucket = self.store.indexes[self.host].setdefault(namespace, {})
        for vector in vectors:
            bucket[vector["id"]] = copy.deepcopy(vector)
            if self.store.fail == "pinecone":
                raise TimeoutError("vector")
        return NS(upserted_count=len(vectors))

    def fetch(self, ids, namespace):
        rows = self.store.indexes[self.host][namespace]
        return NS(vectors={} if self.store.fail == "readback" else {i: NS(**rows[i]) for i in ids})


@pytest.fixture
def world(env, monkeypatch, request):
    s = NS(coll=Collection(), nodes={"active": {"old": {"id": "legacy"}}, "stage": {}},
           indexes={"serving.example": {"": {"old": {"id": "legacy"}}}, "stage.example": {}},
           ids={"active": "db-active", "stage": "db-stage"}, constraint=True, fail=None, events=[])
    hosts = {"serving": "serving.example", "stage": "stage.example"}
    s.hosts = hosts
    driver = NS(session=lambda database: nullcontext(Session(s, database)))
    pc = NS(describe_index=lambda name: NS(host=hosts[name]), Index=lambda host: Index(s, host))
    monkeypatch.setattr(adapters.GraphDatabase, "driver", lambda *a, **kw: nullcontext(driver))
    monkeypatch.setattr(adapters, "Pinecone", lambda **kw: pc)
    monkeypatch.setattr(adapters, "HFEmbedder", lambda: NS(embed=lambda texts: [[0.125]*384 for _ in texts]))
    monkeypatch.setattr(adapters.config, "NEO4J_DATABASE", "active")
    monkeypatch.setattr(adapters.config, "PINECONE_INDEX_NAME", "serving")
    monkeypatch.setattr(adapters.config, "PINECONE_NAMESPACE", "")
    monkeypatch.setenv("REVISION_STAGING_ENABLED", "true")
    monkeypatch.setenv("REVISION_STAGING_NEO4J_DATABASE", "stage")
    monkeypatch.setenv("REVISION_STAGING_PINECONE_INDEX", "stage")
    monkeypatch.setattr(rev, "revisions", lambda: s.coll)
    def decode(files):
        return [Paragraph(line, name) for data, name in files for line in data.decode().splitlines()]
    monkeypatch.setattr(proc, "extract_paragraphs_from_files", decode)

    def submit(key, text="Điều 1. Quy tắc\n1. Nội dung thử nghiệm", form=None):
        f = file("synthetic.doc", text.encode())
        worker = Background()
        try:
            receipt = finish(rev.handle_upload(files=[f], metadata=form or metadata(), user_id="tester",
                             operation_id=key, background_tasks=worker))
        finally:
            f.file.close()
        return s.coll.rows[receipt.revision_id], worker

    def capture(tag):
        s.events.append(dict(tag=tag,
            revisions={r: {k: v for k, v in row.items() if k in
                       ("law_id", "state", "writer_state", "writer_step", "graph_units_verified", "vectors_verified")}
                       for r, row in s.coll.rows.items()},
            graph={db: sorted(rows) for db, rows in s.nodes.items()},
            vectors={host: {ns: sorted(rows) for ns, rows in namespaces.items()}
                     for host, namespaces in s.indexes.items()}))
    s.submit, s.capture = submit, capture
    capture("before")
    yield s
    capture("after")
    assert s.nodes["active"] == {"old": {"id": "legacy"}}
    assert s.indexes["serving.example"] == {"": {"old": {"id": "legacy"}}}
    assert not env.mongo.documents
    assert all("/revisions/" in k for k in env.bucket.objects)
    request.node.user_properties.append(("revision_trace", s.events))


def test_import_shorter_revision_and_late_old_worker(world):
    s = world
    old, a = s.submit("long", "Điều 1. Tiêu đề\n1. Giữ lại\n2. Khoản riêng của bản cũ")
    new, b = s.submit("short")
    b.run()
    snapshot = copy.deepcopy(new)
    s.capture("new_finished")
    a.run()
    assert new == snapshot
    for row, count in [(old, 3), (new, 2)]:
        assert row["writer_state"] == "INDEX_STAGED" and row["vectors_verified"] == count
        assert not rev.receipt(row).search_ready
        vectors = s.indexes["stage.example"]["revision-" + row["_id"]]
        assert len(vectors) == count
        for v in vectors.values():
            m = v["metadata"]
            assert m["revision_id"] == row["_id"] and m["law_id"] == row["law_id"]
            graph = s.nodes["stage"][row["_id"] + ":" + m["legal_unit_id"]]
            assert graph["legal_unit_id"] == m["legal_unit_id"]
        root = json.loads(s.nodes["stage"][row["_id"] + ":" + row["law_id"]]["payload"])
        assert root["status"] == "unknown"
    saved = copy.deepcopy(s.nodes)
    pipeline.stage_revision(rev.identity(new))
    assert s.nodes == saved


@pytest.mark.parametrize("fault", ["neo4j", "pinecone", "readback"])
def test_retry_after_partial_or_uncertain_write(world, fault):
    s = world
    row, worker = s.submit("retry")
    s.fail = fault
    with pytest.raises((ValueError, TimeoutError)):
        worker.run()
    assert row["writer_state"] == "STAGING_FAILED"
    assert bool(s.nodes["stage"]) == (fault != "neo4j")
    assert row["writer_step"] == ("neo4j" if fault == "neo4j" else "pinecone")
    s.capture("failed")
    s.fail = None
    _, retry = s.submit("retry")
    retry.run()
    assert row["writer_state"] == "INDEX_STAGED"
    assert len(s.nodes["stage"]) == row["graph_units_verified"] == 4
    assert len(s.indexes["stage.example"]["revision-" + row["_id"]]) == row["vectors_verified"] == 2


@pytest.mark.parametrize("fault", ["parser", "validation", "tamper"])
def test_bad_input_cannot_reach_writers(world, env, monkeypatch, fault):
    s = world
    row, worker = s.submit("reject")
    if fault == "tamper":
        rev.verify_revision(rev.identity(row))
        env.bucket.objects[row["files"][0]["supabase_path"]] = b"changed"
    else:
        def reject(*a, **kw):
            raise ValueError("invalid")
        monkeypatch.setattr(proc, "parse_document" if fault == "parser" else "validate_document_json", reject)
    with pytest.raises(ValueError):
        worker.run()
    assert row["writer_state"] == "STAGING_FAILED" and row["writer_step"] == "parse"
    assert not s.nodes["stage"] and not s.indexes["stage.example"]


@pytest.mark.parametrize("fault", ["database_alias", "index_alias", "constraint"])
def test_preconditions_fail_closed(world, fault):
    s = world
    if fault == "database_alias":
        s.ids["stage"] = s.ids["active"]
    elif fault == "index_alias":
        s.hosts["stage"] = s.hosts["serving"]
    else:
        s.constraint = False
    row, worker = s.submit("isolated")
    with pytest.raises(ValueError):
        worker.run()
    assert row["writer_state"] == "STAGING_FAILED"
    assert not s.nodes["stage"] and not s.indexes["stage.example"]


@pytest.mark.parametrize("pinned", [False, True])
def test_amendment_keeps_direction_proof_and_target_pin(world, pinned):
    s = world
    original, worker = s.submit("target")
    worker.run()
    form = metadata(2)
    form = type(form).model_validate({**form.model_dump(), "document_type": "AMENDMENT",
                                      "amends_document_id": original["law_id"],
                                      "amends_revision_id": original["_id"] if pinned else None})
    row, worker = s.submit("amend", "Điều 2. Sửa đổi Điều 1 Nghị định số 1/2020/NĐ-CP", form)
    worker.run()
    root = json.loads(s.nodes["stage"][row["_id"] + ":" + row["law_id"]]["payload"])
    proof, = root["amendment_proofs"]
    assert proof["operation"] == "AMENDS" and proof["source"].startswith(row["law_id"] + "-A-")
    assert proof["target_endpoint"]["document_id"] == original["law_id"]
    if pinned:
        assert proof["status"] == "valid" and proof["target_revision"] == original["_id"]
        assert proof["target"] == original["law_id"] + "-A-1"
    else:
        assert "UNVERIFIED_TARGET" in proof["codes"] and proof["target"] is None
    s.events.append({"proof": proof})


def test_same_revision_stale_attempt_cannot_undo_completion(world, monkeypatch):
    s = world
    row, worker = s.submit("race")
    write = adapters.RevisionWriters.write_graph
    def overlap(self, rows):
        monkeypatch.setattr(adapters.RevisionWriters, "write_graph", write)
        pipeline.stage_revision(rev.identity(row))
        s.capture("replacement_attempt_complete")
        write(self, rows)
    monkeypatch.setattr(adapters.RevisionWriters, "write_graph", overlap)
    from fastapi import HTTPException
    with pytest.raises(HTTPException, match="REVISION_WRITER_FENCE_CONFLICT"):
        worker.run()
    assert row["writer_state"] == "INDEX_STAGED" and row["vectors_verified"] == 2


def test_changed_embeddings_on_retry_cannot_overwrite_a_pinned_plan(world, monkeypatch):
    s = world
    row, worker = s.submit("retry")
    s.fail = "pinecone"
    with pytest.raises(TimeoutError):
        worker.run()
    previous = copy.deepcopy(s.indexes)
    plan = row["writer_plan"]
    s.fail = None
    monkeypatch.setattr(adapters, "HFEmbedder", lambda: NS(embed=lambda texts: [[0.25]*384 for _ in texts]))
    with pytest.raises(ValueError, match="plan changed"):
        pipeline.stage_revision(rev.identity(row))
    assert row["writer_plan"] == plan and row["writer_state"] == "STAGING_FAILED"
    assert s.indexes == previous


def test_real_docx_decoder_uses_pinned_bytes(world, monkeypatch):
    from docx import Document
    from app.services.docx_parser import extract_paragraphs_from_files
    doc = Document()
    doc.add_paragraph("Điều 1. Dữ liệu kiểm thử")
    doc.add_paragraph("1. Nội dung chỉ thuộc revision này.")
    stream = BytesIO()
    doc.save(stream)
    upload = file("source.docx", stream.getvalue())
    worker = Background()
    monkeypatch.setattr(proc, "extract_paragraphs_from_files", extract_paragraphs_from_files)
    try:
        receipt = finish(rev.handle_upload(files=[upload], metadata=metadata(), user_id="tester",
                         operation_id="word", background_tasks=worker))
    finally:
        upload.file.close()
    worker.run()
    root = world.coll.rows[receipt.revision_id]
    assert root["writer_state"] == "INDEX_STAGED"
    clause = next(r for r in world.nodes["stage"].values() if r["kind"] == "clause")
    assert "Nội dung chỉ thuộc revision này." in json.loads(clause["payload"])["text"]


@pytest.mark.parametrize("status,expected", [("active", "unknown"), ("expired", "expired"),
                                            ("partial_expired", "partial_expired")])
def test_status_declaration_is_separate_from_staged_legal_status(world, status, expected):
    form = metadata()
    form.status = status
    row, worker = world.submit("status", form=form)
    worker.run()
    root = json.loads(world.nodes["stage"][row["_id"] + ":" + row["law_id"]]["payload"])
    assert root["declared_status"] == status and root["status"] == expected
