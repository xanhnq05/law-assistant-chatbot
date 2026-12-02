"""Admin detail route against the FE04R canonical fixture and read-only fakes."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
from unittest.mock import Mock

import jwt
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.routes import admin
from app.repositories import auth_guard
from app.schemas.document import DocumentRecord
from app.services import document_detail_reader as reader, document_upload_service as uploads
from app.services.cloud_storage import structured_law_path, structured_relationships_path
from app.services.cloud_storage.exceptions import StorageBackendError, StorageNotFoundError, StorageValidationError


LAW = "D168-2024-ND-CP"
PEER = "D200-2025-ND-CP"
SUBJECT = "000000000000000000000168"
SECRET = "only-used-to-sign-test-tokens-in-admin02"
URL = f"/admin/documents/{LAW}"
LAW_KEY = structured_law_path(LAW)
RELATIONSHIP_KEY = structured_relationships_path(LAW)


def pointer(key):
    return f"cloud:{reader.SUPABASE_BUCKET_DOCUMENTS}:{key}"


def credentials(role="admin"):
    return {"Authorization": "Bearer " + jwt.encode(
        {"sub": SUBJECT, "role": role, "iat": datetime.now(timezone.utc), "exp": 4_102_444_800},
        SECRET, algorithm="HS256",
    )}


@pytest.fixture
def world(monkeypatch):
    fixture_path = Path(__file__).with_name("admin02_fe04r_canonical.json")
    content = json.loads(fixture_path.read_text(encoding="utf-8"))
    now = datetime.now(timezone.utc)
    relation = {"law_id": LAW, "incoming": [], "outgoing": [], "updated_at": now.isoformat()}
    record = {
        "doc_id": LAW, "law_id": LAW, "user_id": SUBJECT, "document_type": "ORIGINAL",
        "status": "READY", "created_at": now, "updated_at": now,
        "structured_law_path": pointer(LAW_KEY), "structured_relationships_path": pointer(RELATIONSHIP_KEY),
        "metadata": {
            "title": "Fixture", "document_type": "ORIGINAL", "document_number": "168/2024/NĐ-CP",
            "document_year": 2024, "date_enacted": "2024-12-26", "date_effective": "2025-01-01",
            "issuing_authority": "Chính phủ",
        },
        "files": [{
            "filename": "law.pdf", "supabase_path": f"{LAW}/original/law.pdf",
            "size_bytes": 42, "content_type": "application/pdf",
        }],
    }
    objects = {LAW_KEY: content, RELATIONSHIP_KEY: relation}

    def download(key):
        value = objects.get(key, StorageNotFoundError(key))
        if isinstance(value, Exception):
            raise value
        return deepcopy(value)

    storage = Mock(side_effect=download)
    document = Mock()
    document.find_one.side_effect = lambda query: deepcopy(record) if query["doc_id"] == LAW else None
    document.find.return_value.sort.return_value.limit.return_value = [deepcopy(record)]
    logs = [{"stage": "parse", "status": "success", "message": "done", "timestamp": now}]
    monkeypatch.setattr(reader.CloudStorage, "download_json", storage)
    monkeypatch.setattr(uploads, "get_documents_collection", lambda: document)
    monkeypatch.setattr(uploads, "get_processing_logs", lambda doc_id: logs)
    users = {"role": "admin"}
    monkeypatch.setattr(auth_guard, "get_database", lambda: {"users": Mock(find_one=Mock(return_value=users))})
    monkeypatch.setattr(auth_guard, "JWT_SECRET_KEY", SECRET)
    monkeypatch.setattr(auth_guard, "JWT_ALGORITHM", "HS256")
    app = FastAPI()
    app.include_router(admin.router)
    with TestClient(app) as client:
        yield client, record, objects, storage, users


def detail(world):
    response = world[0].get(URL, headers=credentials())
    assert response.status_code == 200, response.text
    return response.json()


def test_fe04r_canonical_and_legacy_fields_and_list(world):
    client, record, objects, storage, _ = world
    content = objects[LAW_KEY]
    content["chapters"][0]["articles"][0]["text"] += "\n Nội dung dài giữ nguyên. " * 30_000
    body = detail(world)
    assert body["content"] == content
    assert body["history"] == []
    assert body["logs"][0]["message"] == "done"
    assert body["original_download_ids"] == [admin.original_id(LAW, LAW, record["files"][0]["supabase_path"])]
    assert set(body) == {"document", "logs", "original_download_ids", "content", "history"}
    legacy = DocumentRecord.model_validate(record).model_dump(mode="json")
    assert {k: v for k, v in body["document"].items() if k != "metadata"} == {
        k: v for k, v in legacy.items() if k != "metadata"
    }
    assert body["document"]["metadata"] == {
        **legacy["metadata"], "legal_type": "Nghị định", "signer": None, "field": None,
        "effective_date_notes": content["document"]["effective_date_notes"],
    }
    listed = client.get("/admin/documents", headers=credentials()).json()
    assert listed == {"documents": [legacy], "total": 1}
    assert [call.args[0] for call in storage.call_args_list] == [LAW_KEY, RELATIONSHIP_KEY]


def test_real_metadata_precedence_and_digest_is_internal(world):
    _, record, objects, _, _ = world
    content = objects[LAW_KEY]
    content["document"]["effective_date_notes"] = "Ghi chú canonical"
    record["metadata"].update(
        legal_type="Loại đã lưu", signer="Người ký đã lưu", field="Lĩnh vực đã lưu", effective_date_notes="   ",
        source_json_sha256=hashlib.sha256(
            json.dumps(content, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
    )
    meta = detail(world)["document"]["metadata"]
    assert [meta[key] for key in ("legal_type", "signer", "field", "effective_date_notes")] == [
        "Loại đã lưu", "Người ký đã lưu", "Lĩnh vực đã lưu", "Ghi chú canonical",
    ]
    assert "source_json_sha256" not in meta
    record["metadata"]["effective_date_notes"] = "Ghi chú đã lưu"
    assert detail(world)["document"]["metadata"]["effective_date_notes"] == "Ghi chú đã lưu"


@pytest.mark.parametrize("mode,code", [
    ("missing_pointer", "NO_POINTER"), ("missing", "MISSING_OBJECT"), ("bad_json", "MALFORMED_JSON"),
    ("provider", "PROVIDER_FAILURE"), ("bad_structure", "MALFORMED_STRUCTURE"),
    ("unsupported", "UNSUPPORTED_SCHEMA"), ("wrong_document", "IDENTITY_MISMATCH"),
    ("wrong_number", "IDENTITY_MISMATCH"), ("wrong_parent", "INVALID_HIERARCHY"),
    ("wrong_revision", "REVISION_MISMATCH"), ("wrong_path", "POINTER_MISMATCH"),
    ("wrong_bucket", "POINTER_MISMATCH"), ("revision_path", "POINTER_MISMATCH"),
])
def test_unavailable_content_keeps_legacy_detail(world, caplog, mode, code):
    _, record, objects, storage, _ = world
    content = objects[LAW_KEY]
    if mode == "missing_pointer":
        record.pop("structured_law_path")
    elif mode == "missing":
        del objects[LAW_KEY]
    elif mode == "bad_json":
        objects[LAW_KEY] = StorageValidationError("provider-private-error")
    elif mode == "provider":
        objects[LAW_KEY] = StorageBackendError("provider-private-error")
    elif mode == "unsupported":
        content["schema_version"] = "2.0.0"
    elif mode == "bad_structure":
        content["preamble"] = "not part of canonical schema"
    elif mode == "wrong_document":
        content["document"]["id"] = PEER
    elif mode == "wrong_number":
        content["document"]["number"] = "200/2025/NĐ-CP"
    elif mode == "wrong_parent":
        content["chapters"][0]["document_id"] = PEER
    elif mode == "wrong_revision":
        record["metadata"]["source_json_sha256"] = "f" * 64
    elif mode == "wrong_path":
        record["structured_law_path"] = pointer(structured_law_path(PEER))
    elif mode == "wrong_bucket":
        record["structured_law_path"] = f"cloud:other:{LAW_KEY}"
    elif mode == "revision_path":
        record["structured_law_path"] = pointer(f"{LAW}/revisions/other/structured/law.json")
    caplog.set_level("DEBUG")
    body = detail(world)
    assert body["content"] is None and body["history"] is None
    assert body["document"]["doc_id"] == LAW and body["logs"] and body["original_download_ids"][0]
    assert "provider-private-error" not in json.dumps(body)
    assert code in caplog.text
    assert all(call.args[0] == LAW_KEY for call in storage.call_args_list)
    if code in {"NO_POINTER", "POINTER_MISMATCH"}:
        storage.assert_not_called()


@pytest.mark.parametrize("state", ["DRAFT", "PROCESSING", "FAILED", "AMBIGUOUS"])
def test_unfinished_parsing_has_no_artifact_read(world, state):
    _, record, _, storage, _ = world
    record["status"] = state
    body = detail(world)
    assert body["content"] is None and body["history"] is None
    assert body["document"]["status"] == state
    storage.assert_not_called()


def test_other_admin_cannot_read_new_fields_and_legacy_owner_can(world):
    _, record, _, storage, _ = world
    record["user_id"] = "another-admin"
    record["metadata"]["signer"] = "private to that record"
    body = detail(world)
    assert body["content"] is None and body["history"] is None and body["document"]["metadata"]["signer"] is None
    assert body["logs"] and body["original_download_ids"][0]
    storage.assert_not_called()
    record["user_id"] = "admin"
    assert detail(world)["content"] is not None


def relation_endpoint(world):
    article = world[2][LAW_KEY]["chapters"][1]["sections"][0]["articles"][0]
    # The FE04R fixture tests opaque viewer IDs. The storage relationship
    # writer uses law-qualified endpoints, so use its ID shape in these cases.
    article["id"] = f"{LAW}-A-{article['number']}"
    for clause in article["clauses"]:
        clause["article_id"] = article["id"]
        clause["id"] = f"{article['id']}-K{clause['number']}"
        for point in clause["points"]:
            point["clause_id"] = clause["id"]
            point["id"] = f"{clause['id']}-P{point['number']}"
    return {"document_id": LAW, "article_id": article["id"], "clause_id": article["clauses"][0]["id"]}


def test_history_mirrored_direction_scoped_types_and_stable_identity(world):
    local = relation_endpoint(world)
    other = {"document_id": PEER, "article_id": f"{PEER}-A-1", "clause_id": f"{PEER}-A-1-K2"}
    relationships = world[2][RELATIONSHIP_KEY]
    relationships["outgoing"] = [
        {"source": local, "target": other, "type": "AMENDS", "description": "Sửa đổi khoản được lưu."},
        {"source": local, "target": other, "type": "ADDS"},
        {"source": local, "target": other, "type": "REPEALS"},
    ]
    relationships["incoming"] = [
        {"source": local, "target": other, "type": "REPLACES", "detected_at": "2026-01-02"},
        {"source": local, "target": other, "type": "REPEALS"},
        {"source": local, "target": other, "type": "AMENDS"},
        {"source": local, "target": other, "type": "ADDS"},
    ]
    relationships["incoming"].append(deepcopy(relationships["incoming"][0]))
    events = detail(world)["history"]
    assert [e["event_type"] for e in events] == [
        "REPLACED", "REPEALED", "AMENDED", "SUPPLEMENTED", "AMENDS", "ADDS", "REPEALS",
    ]
    assert events[0]["title"] == "Quy định được thay thế"
    assert events[0]["source_ref"] == other["clause_id"] and events[0]["target_ref"] == local["clause_id"]
    assert events[4]["source_ref"] == local["clause_id"] and events[4]["target_ref"] == other["clause_id"]
    assert events[4]["description"] == relationships["outgoing"][0]["description"]
    assert all(e["related_doc_id"] == PEER and e["date"] is None for e in events)
    assert len({e["id"] for e in events}) == len(events)
    assert events == detail(world)["history"]


@pytest.mark.parametrize("mode", ["missing", "bad_json", "provider", "wrong_owner", "ordinary_reference",
                                 "wrong_endpoint", "foreign_endpoint", "invalid_peer_id", "wrong_pointer"])
def test_history_unavailable_never_fabricates_events_or_drops_content(world, mode):
    _, record, objects, _, _ = world
    relationships = objects[RELATIONSHIP_KEY]
    if mode == "missing":
        del objects[RELATIONSHIP_KEY]
    elif mode == "bad_json":
        objects[RELATIONSHIP_KEY] = StorageValidationError("invalid json")
    elif mode == "provider":
        objects[RELATIONSHIP_KEY] = StorageBackendError("network error")
    elif mode == "wrong_owner":
        relationships["law_id"] = PEER
    elif mode == "wrong_pointer":
        record["structured_relationships_path"] = pointer(structured_relationships_path(PEER))
    else:
        local = relation_endpoint(world)
        peer = PEER if mode != "invalid_peer_id" else "PEER-invalid"
        other = {"document_id": peer, "article_id": f"{peer}-A-1"}
        if mode == "wrong_endpoint":
            local["clause_id"] = f"{LAW}-A-999-K99"
        if mode == "foreign_endpoint":
            other["article_id"] = f"{LAW}-A-1"
        relationships["outgoing"] = [{
            "source": local, "target": other, "type": "REFERENCES" if mode == "ordinary_reference" else "AMENDS",
        }]
    body = detail(world)
    assert body["history"] is None and body["content"] == objects[LAW_KEY]


def test_auth_and_invalid_or_unknown_ids_do_not_read_artifacts(world):
    client, _, _, storage, users = world
    assert client.get(URL).status_code == 401
    assert client.get(URL, headers={"Authorization": "Bearer invalid"}).status_code == 401
    users["role"] = "user"
    assert client.get(URL, headers=credentials("user")).status_code == 403
    users["role"] = "admin"
    for doc_id in ("D999-2024-ND-CP", "%24invalid%21"):
        assert client.get(f"/admin/documents/{doc_id}", headers=credentials()).status_code == 404
    storage.assert_not_called()
