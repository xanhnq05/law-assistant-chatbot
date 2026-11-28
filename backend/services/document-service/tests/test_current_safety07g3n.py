"""Offline safety checks for publishing current and creating recovery snapshots."""
import json
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock

import pytest
from storage3.exceptions import StorageApiError

from app.services import document_processing_service as processing
from app.services.cloud_storage.exceptions import StorageBackendError, StorageConflictError
from app.services.cloud_storage.repository import DocumentRepository
from app.services.cloud_storage.versioning import list_versions, snapshot_if_exists
from test_delete07k2 import Bucket
from test_ingestion07b1 import env
from test_parser_integrity import METADATA_LINES, pipeline

OWNER = "D137-2020-ND-CP"
KEY = OWNER + "/structured/law.json"
BACKUP = OWNER + "/versions/v1-test/law.json"


def seed(env):
    previous = b'{ "revision": "old" }\n'
    env.bucket.objects[KEY] = previous
    return previous


def backup(env):
    return snapshot_if_exists(cs=env.cs, law_id=OWNER, filenames=["law.json"], version_label="v1-test")


@pytest.mark.parametrize("failure", ["parse", "schema", "schema_missing"])
def test_rejected_input_preserves_current_and_diagnostics(env, pipeline, monkeypatch, tmp_path, failure):
    old = seed(env)
    run = processing.process_document_from_cloud
    def with_storage(**kwargs):
        kwargs.update(law_id=OWNER, doc_repo=DocumentRepository(env.cs))
        return run(**kwargs)
    monkeypatch.setattr(processing, "process_document_from_cloud", with_storage)
    overrides = {}
    if failure == "parse":
        monkeypatch.setattr(processing, "parse_document", Mock(side_effect=ValueError("unreadable input")))
    elif failure == "schema_missing":
        monkeypatch.setattr(processing, "DOCUMENT_SCHEMA_PATH", tmp_path / "missing.json")
    else:
        overrides["title"] = ""
    result, _, neo, pine, coll = pipeline(METADATA_LINES, **overrides)
    assert result["status"] == "FAILED" and not result["success"] and result["message"]
    assert "indexing" not in result
    assert coll.update_one.call_args.args[1]["$set"]["status"] == "FAILED"
    neo.assert_not_called()
    pine.assert_not_called()
    assert env.bucket.objects == {KEY: old}
    assert not [c for c in env.bucket.calls if c["op"] == "upload"]


def test_first_publication_and_exact_retry(env):
    repo = DocumentRepository(env.cs)
    assert not repo.law_exists(OWNER)
    assert repo.save_law(OWNER, {"revision": "new"}) == ""
    assert repo.law_exists(OWNER)
    assert repo.save_law(OWNER, {"revision": "new"}) == ""
    writes = [c for c in env.bucket.calls if c["op"] == "upload"]
    assert len(writes) == 1 and writes[0]["options"]["upsert"] == "false"


@pytest.mark.parametrize("snapshot", [True, False])
def test_retry_after_blocked_replacement_preserves_current_and_backup(env, snapshot):
    old = seed(env)
    assert backup(env) == "v1-test"
    repo = DocumentRepository(env.cs)
    for attempt in range(2):
        with pytest.raises(StorageConflictError, match="CURRENT_REPLACEMENT_BLOCKED"):
            repo.save_law(OWNER, {"revision": "new"}, snapshot=snapshot)
        assert env.bucket.objects == {KEY: old, BACKUP: old}


def test_raw_upload_cannot_overwrite_current_or_snapshot(env):
    old = seed(env)
    backup(env)
    for path in (KEY, BACKUP):
        with pytest.raises(StorageConflictError):
            env.cs.upload_json(path, {"revision": "replacement"})
    assert env.bucket.objects == {KEY: old, BACKUP: old}


@pytest.mark.parametrize("failure", ["list", "read_current", "upload", "verify_read", "verify_bytes"])
def test_failed_snapshot_preserves_current(env, monkeypatch, failure):
    old = seed(env)
    upload, download = env.bucket.upload, env.bucket.download
    def read(path):
        if (failure == "read_current" and path == KEY) or (failure == "verify_read" and path == BACKUP):
            raise RuntimeError("temporary failure 404 from proxy")
        if path == BACKUP and failure == "verify_bytes":
            return b"unexpected"
        return download(path)
    def write(**kwargs):
        if failure == "upload":
            raise TimeoutError("write unconfirmed")
        return upload(**kwargs)
    monkeypatch.setattr(env.bucket, "download", read)
    monkeypatch.setattr(env.bucket, "upload", write)
    if failure == "list":
        monkeypatch.setattr(env.cs, "list_object_keys", Mock(side_effect=StorageBackendError("cannot list versions")))
    label = None if failure == "list" else "v1-test"
    with pytest.raises(StorageBackendError):
        snapshot_if_exists(cs=env.cs, law_id=OWNER, filenames=["law.json"], version_label=label)
    assert env.bucket.objects[KEY] == old
    assert all(c["key"] != KEY for c in env.bucket.calls if c["op"] == "upload")


def test_leaf_listing_and_immutable_recovery_copy(env, monkeypatch):
    old = seed(env)
    def leaf_listing(path, options):
        bucket = Bucket()
        bucket.keys = set(env.bucket.objects)
        return bucket.list(path, options)
    monkeypatch.setattr(env.bucket, "list", leaf_listing)
    first = snapshot_if_exists(cs=env.cs, law_id=OWNER, filenames=["law.json"])
    second = snapshot_if_exists(cs=env.cs, law_id=OWNER, filenames=["law.json"])
    assert first.startswith("v1-") and second.startswith("v2-")
    assert list_versions(env.cs, OWNER) == [{"label": second, "files": ["law.json"]},
                                             {"label": first, "files": ["law.json"]}]
    path = f"{OWNER}/versions/{first}/law.json"
    assert env.bucket.objects[path] == old
    with pytest.raises(StorageConflictError):
        snapshot_if_exists(cs=env.cs, law_id=OWNER, filenames=["law.json"], version_label=first)
    assert env.bucket.objects[path] == old


@pytest.mark.parametrize("failure", [RuntimeError("404 not found upstream"),
    StorageApiError("denied", "Unauthorized", "403"), StorageApiError("missing bucket", "NoSuchBucket", "404"), None])
def test_unknown_read_never_authorizes_create(env, monkeypatch, failure):
    old = seed(env)
    def unreadable(path):
        if failure:
            raise failure
        return None
    monkeypatch.setattr(env.bucket, "download", unreadable)
    repo = DocumentRepository(env.cs)
    with pytest.raises(StorageBackendError):
        repo.law_exists(OWNER)
    with pytest.raises(StorageBackendError):
        repo.save_law(OWNER, {"revision": "new"})
    assert env.bucket.objects == {KEY: old}
    assert not env.bucket.calls


@pytest.mark.parametrize("committed", [False, True])
def test_upload_timeout_is_unconfirmed_and_retry_is_safe(env, monkeypatch, committed):
    upload = env.bucket.upload
    def uncertain(**kwargs):
        if committed:
            upload(**kwargs)
        raise TimeoutError("unknown outcome")
    monkeypatch.setattr(env.bucket, "upload", uncertain)
    repo = DocumentRepository(env.cs)
    with pytest.raises(StorageBackendError):
        repo.save_law(OWNER, {"revision": "new"})
    assert (KEY in env.bucket.objects) == committed
    monkeypatch.setattr(env.bucket, "upload", upload)
    assert repo.save_law(OWNER, {"revision": "new"}) == ""
    assert repo.load_law(OWNER) == {"revision": "new"}


def test_two_clients_racing_on_absent_current(env, monkeypatch):
    barrier = Barrier(2, timeout=5)
    download = env.bucket.download
    def read(path):
        try:
            return download(path)
        except StorageApiError:
            barrier.wait()
            raise
    monkeypatch.setattr(env.bucket, "download", read)
    def publish(value):
        try:
            DocumentRepository(env.cs).save_law(OWNER, {"revision": value})
            return "saved", value
        except StorageConflictError:
            return "conflict", value
    with ThreadPoolExecutor(max_workers=2) as pool:
        outcomes = dict(pool.map(publish, ("one", "two")))
    assert set(outcomes) == {"saved", "conflict"}
    assert json.loads(env.bucket.objects[KEY]) == {"revision": outcomes["saved"]}


def test_two_updates_to_existing_current_cannot_displace_each_other(env, monkeypatch):
    previous = seed(env)
    gate = Barrier(2, timeout=5)
    download = env.bucket.download

    def read(path):
        data = download(path)
        gate.wait()
        return data

    monkeypatch.setattr(env.bucket, "download", read)

    def update(value):
        with pytest.raises(StorageConflictError, match="CURRENT_REPLACEMENT_BLOCKED"):
            DocumentRepository(env.cs).save_law(OWNER, {"revision": value})

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(update, ("one", "two")))
    assert env.bucket.objects == {KEY: previous}
    assert all(call["op"] == "download" for call in env.bucket.calls)


def test_partial_snapshot_set_does_not_return_a_label(env):
    old = seed(env)
    with pytest.raises(StorageBackendError, match="SNAPSHOT_SOURCE_SET_INCOMPLETE"):
        snapshot_if_exists(cs=env.cs, law_id=OWNER, filenames=["law.json", "relationships.json"])
    assert env.bucket.objects == {KEY: old}


def test_first_write_requires_matching_readback(env, monkeypatch):
    download = env.bucket.download

    def read(path):
        if path in env.bucket.objects:
            return b"unexpected response"
        return download(path)

    monkeypatch.setattr(env.bucket, "download", read)
    repo = DocumentRepository(env.cs)
    with pytest.raises(StorageBackendError, match="CURRENT_WRITE_UNVERIFIED"):
        repo.save_law(OWNER, {"revision": "new"})
    monkeypatch.setattr(env.bucket, "download", download)
    assert repo.save_law(OWNER, {"revision": "new"}) == ""
    assert len([call for call in env.bucket.calls if call["op"] == "upload"]) == 1
