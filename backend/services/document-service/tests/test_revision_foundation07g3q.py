"""Revision staging contracts. All persistence adapters are in memory."""
import copy
import hashlib
import threading
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from unittest.mock import Mock

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError, NetworkTimeout
import pytest

from app.api.routes import admin
from app.services import revision_service as rev
from test_batch07b2 import file
from test_ingestion07b1 import Background, LAW, env, finish, metadata


class Collection:
    """Model Mongo unique _id and one conditional document update under a mutex."""
    def __init__(self):
        self.rows = {}
        self.lock = threading.Lock()
        self.insertion = self.update = None
        self.filters = []

    def insert_one(self, row):
        with self.lock:
            fault, self.insertion = self.insertion, None
            if fault == 'before':
                raise NetworkTimeout()
            if row['_id'] in self.rows:
                raise DuplicateKeyError('synthetic')
            self.rows[row['_id']] = copy.deepcopy(row)
            if fault == 'after':
                raise NetworkTimeout()
            return SimpleNamespace(acknowledged=True)

    def find_one(self, query):
        with self.lock:
            row = self.rows.get(query['_id'])
            if row and all(row.get(k) == v for k, v in query.items()):
                return copy.deepcopy(row)

    def update_one(self, query, mutation):
        with self.lock:
            self.filters.append(dict(query))
            fault, self.update = self.update, None
            if fault == 'before':
                raise NetworkTimeout()
            row = self.rows[query['_id']]
            matched = fault != 'miss' and all(row.get(k) == v for k, v in query.items())
            if matched:
                row.update(mutation['$set'])
            if fault == 'after':
                raise NetworkTimeout()
            return SimpleNamespace(acknowledged=True, matched_count=int(matched))


@pytest.fixture
def staging(env, monkeypatch, request):
    collection = Collection()
    requests = []
    monkeypatch.setattr(rev, 'revisions', lambda: collection)
    monkeypatch.setattr(rev, 'get_documents_collection', lambda: env.mongo)
    def submit(key, data=b'first', title=None):
        form = metadata()
        if title:
            form.title = title
        background = Background()
        f = file('same.doc', data)
        try:
            receipt = finish(rev.handle_upload(files=[f], metadata=form, user_id='synthetic',
                             operation_id=key, background_tasks=background))
            requests.append(dict(operation_id=key, receipt=receipt.model_dump(mode='json')))
        except HTTPException as exc:
            requests.append(dict(operation_id=key, status_code=exc.status_code, error=exc.detail))
            raise
        finally:
            f.file.close()
        return receipt, background
    yield SimpleNamespace(env=env, collection=collection, submit=submit)
    request.node.user_properties.append(('revision_trace', {
        'requests': requests, 'manifests': copy.deepcopy(collection.rows), 'CAS':collection.filters,
        'object_hashes': {k: hashlib.sha256(v).hexdigest() for k,v in env.bucket.objects.items()},
        'serving_docs': list(env.mongo.documents),
    }))


def test_independent_and_idempotent(staging):
    a, worker = staging.submit('one')
    b, _ = staging.submit('one')
    c, _ = staging.submit('two')
    d, _ = staging.submit('three', b'short')
    assert a == b and len({a.revision_id, c.revision_id, d.revision_id}) == 3
    worker.run()
    again, jobs = staging.submit('one')
    assert again.status == 'STAGED' and not again.search_ready and not jobs.tasks
    objects = staging.env.bucket.objects
    assert len(objects)==3 and objects[a.files[0].supabase_path]==b'first'
    assert not staging.env.mongo.documents and all('/revisions/' in k for k in objects)
    with pytest.raises(HTTPException, match='OPERATION_INPUT_CONFLICT'):
        staging.submit('one', b'different')


def test_pinned_job_after_new_job(staging):
    a, old = staging.submit('old', b'old', 'Old form')
    b, new = staging.submit('new', b'new', 'New form')
    new.run()
    rows = staging.collection.rows
    saved = copy.deepcopy(rows[b.revision_id])
    old.run()
    assert rows[a.revision_id]['metadata']['title']=='Old form' and rows[a.revision_id]['state']=='STAGED'
    assert rows[b.revision_id]==saved
    stale = rev.identity(rows[a.revision_id])
    stale['_id'] = b.revision_id
    with pytest.raises(HTTPException, match='REVISION_FENCE_CONFLICT'):
        rev.transition(staging.collection, stale, 'STAGED', 'INPUT_MISMATCH')
    assert rows[b.revision_id] == saved and not staging.env.mongo.documents


@pytest.mark.parametrize('fault', ['before','after'])
def test_registration_timeout(staging, fault):
    staging.collection.insertion = fault
    with pytest.raises(HTTPException, match='REGISTRATION_UNCONFIRMED') as error:
        staging.submit('retry')
    assert bool(staging.collection.rows) == (fault=='after') and not staging.env.bucket.objects
    receipt, _ = staging.submit('retry')
    assert receipt.revision_id == error.value.detail['revision_id']
    assert len(staging.collection.rows)==1 and receipt.status=='QUEUED'


@pytest.mark.parametrize('fault', ['before','after','miss'])
def test_cas_lost_ack_or_zero_matches(staging, fault):
    staging.collection.update=fault
    with pytest.raises(HTTPException) as error:
        staging.submit('retry')
    assert error.value.status_code == (409 if fault=='miss' else 503)
    row=next(iter(staging.collection.rows.values()))
    assert row['state']==('QUEUED' if fault=='after' else 'REGISTERED')
    receipt, worker=staging.submit('retry')
    worker.run()
    assert row['state']=='STAGED' and len(staging.env.bucket.objects)==1
    assert receipt.revision_id==row['_id']


@pytest.mark.parametrize('committed', [True,False])
def test_upload_failure_after_registration(staging, monkeypatch, committed):
    original=staging.env.bucket.upload
    def fail(**kw):
        if committed:
            original(**kw)
        raise TimeoutError()
    with monkeypatch.context() as patch:
        patch.setattr(staging.env.bucket,'upload',fail)
        with pytest.raises(HTTPException,match='ORIGINAL_WRITE_UNCONFIRMED'):
            staging.submit('one')
    row=next(iter(staging.collection.rows.values()))
    assert row['state']=='REGISTERED' and bool(staging.env.bucket.objects)==committed
    receipt,worker=staging.submit('one')
    worker.run()
    assert receipt.revision_id==row['_id'] and row['state']=='STAGED'


def test_conflicting_object_preserved(staging):
    staging.collection.update='miss'
    with pytest.raises(HTTPException):
        staging.submit('one')
    key=next(iter(staging.env.bucket.objects))
    staging.env.bucket.objects[key]=b'unexpected'
    with pytest.raises(HTTPException,match='REVISION_INPUT_MISMATCH'):
        staging.submit('one')
    assert staging.env.bucket.objects[key]==b'unexpected'
    assert next(iter(staging.collection.rows.values()))['state']=='REGISTERED'


def test_worker_hash_failure_scoped_to_old_revision(staging):
    a,old=staging.submit('old')
    b,new=staging.submit('new')
    new.run()
    staging.env.bucket.objects[a.files[0].supabase_path]=b'corrupt'
    with pytest.raises(HTTPException,match='REVISION_INPUT_MISMATCH'):
        old.run()
    assert staging.collection.rows[a.revision_id]['state']=='INPUT_MISMATCH'
    assert staging.collection.rows[b.revision_id]['state']=='STAGED'


@pytest.mark.parametrize('fault', ['before', 'after', 'miss'])
def test_worker_completion_requires_ack_and_matched_row(staging, fault):
    receipt, _ = staging.submit('worker-timeout')
    row = staging.collection.rows[receipt.revision_id]
    job = rev.identity(row)
    staging.collection.update = fault
    with pytest.raises(HTTPException) as error:
        rev.verify_revision(job)
    assert error.value.status_code == (409 if fault == 'miss' else 503)
    assert row['state'] == ('STAGED' if fault == 'after' else 'QUEUED')
    retry, background = staging.submit('worker-timeout')
    background.run()
    assert retry.revision_id == receipt.revision_id and row['state'] == 'STAGED'
    assert all(set(query) == {'_id', 'law_id', 'operation_id', 'job_id', 'state'}
               for query in staging.collection.filters)


def test_low_level_upsert_preserves_revision_original(staging):
    from app.services.cloud_storage.exceptions import StorageConflictError
    receipt, _ = staging.submit('original')
    key = receipt.files[0].supabase_path
    with pytest.raises(StorageConflictError):
        staging.env.cs.upload_bytes(key, b'changed', content_type='application/msword', upsert=True)
    assert staging.env.bucket.objects[key] == b'first'


def test_retry_after_unconfirmed_worker_read(staging, monkeypatch):
    receipt, background = staging.submit('read-timeout')
    row = staging.collection.rows[receipt.revision_id]
    with monkeypatch.context() as patch:
        patch.setattr(rev.CloudStorage, 'download_bytes', Mock(side_effect=TimeoutError()))
        with pytest.raises(HTTPException, match='REVISION_READ_UNCONFIRMED'):
            background.run()
    assert row['state'] == 'QUEUED'
    _, retry = staging.submit('read-timeout')
    retry.run()
    assert row['state'] == 'STAGED'


@pytest.mark.parametrize('same_operation',[True,False])
def test_parallel_registrations(staging, monkeypatch, same_operation):
    barrier=threading.Barrier(2)
    insert=staging.collection.insert_one
    def synchronize(row):
        barrier.wait(timeout=5)
        return insert(row)
    with monkeypatch.context() as patch:
        patch.setattr(staging.collection,'insert_one',synchronize)
        with ThreadPoolExecutor(max_workers=2) as pool:
            jobs=[pool.submit(staging.submit, 'same' if same_operation else str(i)) for i in range(2)]
            for job in jobs:
                try:
                    job.result()
                except HTTPException as exc:
                    assert same_operation and exc.detail['code']=='REVISION_FENCE_CONFLICT'
    assert len(staging.collection.rows)==len(staging.env.bucket.objects)==(1 if same_operation else 2)
    if same_operation:
        _,job=staging.submit('same')
        job.run()
        assert next(iter(staging.collection.rows.values()))['state']=='STAGED'


def test_http_entrypoints_and_legacy_read(staging, monkeypatch):
    app=FastAPI()
    app.include_router(admin.router)
    app.dependency_overrides[admin.require_admin]=lambda: {'id':'synthetic'}
    old=LAW+'/original/old.doc'
    staging.env.bucket.objects[old]=b'legacy'
    now = datetime.now(timezone.utc)
    stored=dict(doc_id=LAW,law_id=LAW,metadata=metadata().model_dump(mode='json'),
                document_type='ORIGINAL',user_id='synthetic',created_at=now,updated_at=now,
                files=[dict(supabase_path=old,filename='old.doc',content_type='application/msword',size_bytes=6)],
                status='READY')
    staging.env.mongo.documents[LAW]=copy.deepcopy(stored)
    legacy=Mock(side_effect=AssertionError('legacy writer reached'))
    assert admin.document_upload_service.handle_upload is rev.handle_upload
    assert admin.document_upload_service.trigger_reparse is rev.stage_legacy_reparse
    monkeypatch.setattr(admin.document_upload_service,'get_documents_collection', lambda: staging.env.mongo)
    monkeypatch.setattr(admin.document_upload_service,'get_processing_logs',lambda doc_id: [])
    monkeypatch.setattr('app.services.document_processing_service.process_document_from_cloud',legacy)
    monkeypatch.setattr('app.services.neo4j_import_service.Neo4jImportService',legacy)
    monkeypatch.setattr('app.services.pinecone_import_service.PineconeImportService',legacy)
    with TestClient(app) as api:
        detail = api.get('/admin/documents/'+LAW)
        assert detail.status_code == 200 and detail.json()['document']['status'] == 'READY'
        headers={'Idempotency-Key':'http'}
        data=dict(metadata_json=metadata().model_dump_json())
        response=api.post('/admin/documents/upload',headers=headers,data=data,files={'files':('file.doc',b'upload','application/msword')})
        assert response.status_code==201, response.text
        row=response.json()
        assert row['status']=='QUEUED' and row['operation_id']=='http' and not row['search_ready']
        assert api.get(f"/admin/documents/{LAW}/revisions/{row['revision_id']}").json()['status']=='STAGED'
        assert api.delete('/admin/documents/'+LAW).status_code==503
        for _ in range(2):
            result=api.post('/admin/documents/'+LAW+'/reparse',headers={'Idempotency-Key':'reparse'})
            assert result.status_code==200, result.text
            assert result.json()['revision_id']!=row['revision_id']
    assert staging.env.mongo.documents[LAW]==stored and staging.env.bucket.objects[old]==b'legacy'
    assert len(staging.collection.rows)==2
    assert not any('/structured/' in k for k in staging.env.bucket.objects)
    legacy.assert_not_called()
