"""Cascade regressions with the leaf-name contract of Supabase Storage.list."""
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

from app.services import document_upload_service as upload
from app.services.cloud_storage.client import CloudStorage
from app.services.cloud_storage.repository import DocumentRepository


OWNER = "D236-2026-ND-CP"
BASE = "D151-2024-ND-CP"


class Bucket:
    def __init__(self):
        self.keys = {"law.json", BASE + "/structured/law.json",
                     OWNER + "/structured/law.json", OWNER + "/original/original.doc",
                     OWNER + "/versions/v1/law.json"}
        self.fail = None

    def list(self, path, options):
        if path == self.fail:
            raise RuntimeError("listing unavailable")
        entries = {}
        for key in self.keys:
            if key.startswith(path + "/"):
                name, folder, _ = key[len(path) + 1:].partition("/")
                entries[name] = {"name": name, "id": None if folder else key,
                                 "metadata": None if folder else {}}
        return sorted(entries.values(), key=lambda r: r["name"])[
            options.get("offset", 0):options.get("offset", 0) + options["limit"]]

    def remove(self, paths):
        self.keys.difference_update(paths)


def test_delete_only_exact_owner_including_versions_and_repeat(monkeypatch):
    bucket = Bucket()
    cs = CloudStorage("fake")
    monkeypatch.setattr(cs, "_bucket_handle", lambda: bucket)
    repo = DocumentRepository(cs)
    original = set(bucket.keys)
    result = repo.delete_law_folder(OWNER)
    assert set(result["paths"]) == {p for p in original if p.startswith(OWNER + "/")}
    assert bucket.keys == {"law.json", BASE + "/structured/law.json"}
    assert repo.delete_law_folder(OWNER)["deleted"] == 0


def test_listing_failure_preserves_manifest_and_objects(monkeypatch):
    bucket = Bucket()
    bucket.fail = OWNER + "/structured"
    before = set(bucket.keys)
    cs = CloudStorage("fake")
    monkeypatch.setattr(cs, "_bucket_handle", lambda: bucket)
    coll = Mock()
    coll.find_one.return_value = {"doc_id": OWNER, "law_id": OWNER}
    coll.find.return_value.sort.return_value = []
    monkeypatch.setattr(upload, "get_documents_collection", lambda: coll)
    monkeypatch.setattr(upload, "CloudStorage", lambda *_: cs)
    import app.core.config as cfg
    monkeypatch.setattr(cfg, "NEO4J_IMPORT_ENABLED", False)
    monkeypatch.setattr(cfg, "PINECONE_IMPORT_ENABLED", False)
    monkeypatch.setattr(upload, "get_processing_logs_collection", Mock())
    with pytest.raises(HTTPException) as err:
        upload.delete_document(OWNER)
    assert err.value.status_code == 502
    coll.delete_one.assert_not_called()
    assert bucket.keys == before
