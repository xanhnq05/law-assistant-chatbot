"""Revision upload, authorization, portable parsing and immutable structured data."""
import copy
import json
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import admin
from app.repositories import auth_guard
from app.services import revision_staging

from app.services.docx_parser import Paragraph, extract_paragraphs
from app.services.legal_structure_parser import parse_document
from app.services.amendment_detection_service import detect_relationships
from app.services.relationship_contracts import build_relationship_contracts
from test_ingestion07b1 import env, metadata
from test_original_download07g4g import SECRET, token
from test_revision_foundation07g3q import staging
from test_revision_writers07g3r import world


@pytest.fixture
def client(staging, monkeypatch):
    users = Mock(spec=["find_one"])
    users.find_one.return_value = {"role": "admin"}
    monkeypatch.setattr(auth_guard, "get_database", lambda: {"users": users})
    monkeypatch.setattr(auth_guard, "JWT_SECRET_KEY", SECRET)
    monkeypatch.setattr(auth_guard, "JWT_ALGORITHM", "HS256")
    api = FastAPI()
    api.include_router(admin.router)
    with TestClient(api) as test:
        yield test


def send(client, name="x.doc", payload=b"original"):
    return client.post("/admin/documents/upload", data={"metadata_json": metadata().model_dump_json()},
                       files={"files": (name, payload, "application/msword")})


@pytest.mark.parametrize("role,expected", [(None, 401), ("user", 403)])
def test_denied_upload_has_zero_mutations(client, staging, role, expected):
    if role:
        client.headers["Authorization"] = "Bearer " + token(role)
    assert send(client).status_code == expected
    assert not staging.collection.rows and not staging.env.bucket.calls


def test_admin_replays_same_bytes_and_keeps_first_name(client, staging):
    client.headers["Authorization"] = "Bearer " + token()
    first = send(client)
    replay = send(client, "renamed.doc")
    changed = send(client, "renamed.doc", b"other")
    assert first.status_code == replay.status_code == changed.status_code == 201
    a, b, c = [r.json() for r in (first, replay, changed)]
    assert a["revision_id"] == b["revision_id"] != c["revision_id"]
    assert a["doc_id"] == b["doc_id"] == c["doc_id"] and len(staging.collection.rows) == 2
    assert b["files"] == a["files"] and b["files"][0]["filename"] == "x.doc"
    assert b["status"] == "STAGED" and not b["search_ready"]


def test_retry_is_bound_to_owner_and_revision(client, staging):
    client.headers["Authorization"] = "Bearer " + token()
    r = send(client).json()
    url = f"/admin/documents/{r['doc_id']}/revisions/{r['revision_id']}/retry"
    assert client.post(url).json()["search_ready"] is False
    staging.collection.rows[r["revision_id"]]["user_id"] = "different-admin"
    assert client.post(url).status_code == 404


def test_structured_object_conflict_does_not_replace_existing_bytes(env):
    record = {"law_id": "D15-2023-SYN", "_id": "a", "bucket": "test"}
    pinned = revision_staging.persist_structured(record, {"body": "first"})
    assert pinned == revision_staging.persist_structured(record, {"body": "first"})
    with pytest.raises(ValueError, match="readback"):
        revision_staging.persist_structured(record, {"body": "different"})
    assert json.loads(env.bucket.objects[pinned["key"]]) == {"body": "first"}


def test_invalid_binary_doc_cannot_be_scraped_as_legal_text():
    with pytest.raises(ValueError, match="INVALID_BINARY_DOC"):
        extract_paragraphs(b"not a DOC" * 100, "valid-name.doc")


def test_unquoted_point_owns_instruction_and_quoted_labels_are_preserved():
    source = ["Điều 3. Sửa đổi", "1. Bãi bỏ một số quy định như sau:",
              "a) Bãi bỏ khoản 3 Điều 8.", "b) Thay thế khoản 2 Điều 9:", "“2. Quy định mới:",
              "a) Nhãn trong trích dẫn.”"]
    doc = parse_document([Paragraph(t) for t in source], "D71-2023-SYN", "amendment", operative_points=True)
    points = doc["chapters"][0]["articles"][0]["clauses"][0]["points"]
    assert [p["number"] for p in points] == ["a", "b"] and source[-1] in points[1]["text"]


@pytest.mark.parametrize("reverse", [False, True])
def test_pinned_relations_ignore_import_order_and_reject_foreign_title(reverse):
    target = parse_document([Paragraph("Điều 5. Đối tượng"), Paragraph("2. Nội dung cũ")], "D51-2021-SYN")
    target["document"]["number"] = "51/2021/NĐ-CP"
    sources = {}
    for idx in ([2, 1] if reverse else [1, 2]):
        law = f"D{idx}-2024-SYN"
        words = ["Điều 4. Sửa đổi, bổ sung một số điều của Nghị định số 51/2021/NĐ-CP",
                 "1. Sửa đổi, bổ sung khoản 2 Điều 5 như sau:", f"“2. Nội dung {idx}.”"]
        sources[law] = parse_document([Paragraph(x) for x in words], law, "amendment", operative_points=True)
    dest = target["document"]["id"]
    def edges(doc):
        candidates = detect_relationships(parsed_doc=doc, target_doc_id=dest, target_documents={dest:target})
        return build_relationship_contracts(candidates, source_document=doc, target_documents={dest:target},
                                            metadata_target_id=dest)["items"]
    for law, doc in sources.items():
        item, = edges(doc)
        assert (item["source_ref"], item["target_ref"], item["status"]) == (law+"-A-4-K1", dest+"-A-5-K2", "valid")
        other = copy.deepcopy(doc)
        article = other["chapters"][0]["articles"][0]
        article["title"] = article["title"].replace("51/2021", "52/2021")
        assert all(edge["status"] != "valid" for edge in edges(other))


def test_structured_failure_is_durable_and_retry_keeps_one_inventory(world, monkeypatch):
    row, worker = world.submit("structured-fault")
    with monkeypatch.context() as isolated:
        isolated.setattr(revision_staging, "persist_structured", Mock(side_effect=TimeoutError()))
        with pytest.raises(TimeoutError):
            worker.run()
    assert row["writer_state"] == "STAGING_FAILED" and row["writer_step"] == "structured"
    assert row["writer_plan"] and not world.nodes["stage"] and not world.indexes["stage.example"]
    _, retry = world.submit("structured-fault")
    retry.run()
    assert row["writer_state"] == "INDEX_STAGED"
    assert row["structured"]["key"].endswith("/structured/law.json")
    assert len(world.nodes["stage"]) == row["graph_units_verified"]


def test_empty_legal_body_from_corrupt_or_contentless_docx_rejected():
    from io import BytesIO
    from docx import Document
    from app.services.docx_parser import extract_paragraphs_from_files
    stream = BytesIO()
    Document().save(stream)
    for data in (b"invalid docx", stream.getvalue()):
        with pytest.raises(ValueError, match="EMPTY_DOCUMENT_EXTRACTION"):
            extract_paragraphs_from_files([(data, "sample.docx")])
