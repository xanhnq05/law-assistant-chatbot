"""TASK07B.2: real upload handler against TASK07B.1's in-memory dependencies.

No legal labels, live IO, or changes to old assertions. Trace fixture also records
failed-before-fix state, including raw exceptions and retry behavior.
"""
import copy
import asyncio
import hashlib
import json
from tempfile import SpooledTemporaryFile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from storage3.exceptions import StorageApiError

from test_ingestion07b1 import Background, LAW, env, finish, metadata
import legacy_upload07b as uploads
from app.services.cloud_storage.original_repository import OriginalFileRepository

FIRST = LAW + '/original/first.doc'
SECOND = LAW + '/original/second.doc'


def file(name, content):
    stream = SpooledTemporaryFile(max_size=1024 * 1024)
    stream.write(content)
    stream.seek(0)
    return UploadFile(filename=name, file=stream, headers={'content-type': 'application/msword'})


def invoke(state, files):
    background = Background()
    try:
        result = finish(uploads.handle_upload(files=files, metadata=metadata(),
            user_id='OFFLINE_07B2', background_tasks=background))
    except HTTPException as exc:
        response = {'status': exc.status_code, 'detail': exc.detail}
    except Exception as exc:
        response = {'status': None, 'exception_type': type(exc).__name__, 'detail': str(exc)}
    else:
        response = {'status': 201, 'boundary': 'handler result; route declares 201; no ASGI transport', 'doc_id': result[0],
                    'files': [item.model_dump(mode='json') for item in result[1]]}
    state.responses.append(copy.deepcopy(response))
    state.snapshots.append({'response': response,
        'objects': {key: value.decode('utf-8') for key, value in state.bucket.objects.items()},
        'mongo': copy.deepcopy(state.mongo.documents), 'background_tasks': len(background.tasks)})
    return SimpleNamespace(**response), background


def retry(state):
    return invoke(state, [file('first.doc', b'FIRST'), file('second.doc', b'FIXED')])


def failure_diagnostics(state, code):
    entries = [json.loads(entry['message']) for entry in state.mongo.logs
               if entry.get('stage') == 'batch_upload']
    assert entries and entries[-1]['code'] == code
    return entries[-1]


@pytest.fixture
def state(env, monkeypatch, request, tmp_path):
    env.responses, env.snapshots = [], []
    monkeypatch.setattr(uploads, 'get_processing_logs_collection', lambda: env.mongo)
    yield env
    trace = {'case_id': request.node.nodeid,
        'dependencies': 'TASK07B.1 in-memory Supabase/Mongo; real upload handler',
        'responses': env.responses, 'state_after_each_request': env.snapshots,
        'storage_calls': env.bucket.calls,
        'final_storage': {key: value.decode('utf-8') for key, value in env.bucket.objects.items()},
        'final_mongo': env.mongo.documents, 'mongo_history': env.mongo.history, 'logs': env.mongo.logs}
    filename = request.node.name.split('[')[0] + '_' + hashlib.sha256(request.node.nodeid.encode()).hexdigest()[:10]
    (tmp_path / (filename + '.json')).write_text(json.dumps(trace, ensure_ascii=False, indent=2,
                                                           default=str), encoding='utf-8')


@pytest.mark.parametrize('invalid', ['empty', 'oversize'])
def test_second_validation_error_rolls_back_and_corrected_retry_succeeds(state, monkeypatch, invalid):
    monkeypatch.setattr(uploads, 'MAX_FILE_SIZE_BYTES', 8)
    response, bg = invoke(state, [file('first.doc', b'FIRST'),
        file('second.doc', b'' if invalid == 'empty' else b'X' * 9)])
    assert response.status == 400
    assert not state.bucket.objects and not state.mongo.documents and not bg.tasks
    diagnostics = failure_diagnostics(state, 'BATCH_UPLOAD_FAILED')
    assert diagnostics['cleanup']['status'] in {'not_required', 'verified_absent_at_check'}
    fixed, background = retry(state)
    assert fixed.status == 201
    background.run()
    assert state.mongo.documents[LAW]['status'] == 'READY'
    assert [item['filename'] for item in state.mongo.documents[LAW]['files']] == ['first.doc', 'second.doc']
    assert FIRST in state.bucket.objects and SECOND in state.bucket.objects


def test_second_read_exception_rolls_back_and_retry_succeeds(state):
    broken = file('second.doc', b'INPUT')
    async def fail_read(size=-1):
        raise OSError('FAKE_INPUT_READ_FAILED')
    broken.read = fail_read
    response, bg = invoke(state, [file('first.doc', b'FIRST'), broken])
    assert response.status == 400
    assert not state.bucket.objects and not state.mongo.documents and not bg.tasks
    assert any(call['op'] == 'upload' and call['key'] == FIRST for call in state.bucket.calls)
    assert failure_diagnostics(state, 'BATCH_UPLOAD_FAILED')['stage'] == 'read'
    fixed, _ = retry(state)
    assert fixed.status == 201 and state.mongo.documents[LAW]['status'] == 'PROCESSING'


def test_cancelled_second_read_cleans_owned_objects_and_preserves_cancellation(state):
    broken = file('second.doc', b'INPUT')
    async def cancelled(size=-1):
        raise asyncio.CancelledError()
    broken.read = cancelled
    bg = Background()
    with pytest.raises(asyncio.CancelledError):
        finish(uploads.handle_upload(files=[file('first.doc', b'FIRST'), broken],
            metadata=metadata(), user_id='OFFLINE_07B2', background_tasks=bg))
    state.responses.append({'status': None, 'exception_type': 'CancelledError', 'http_response': 'not_sent'})
    assert not state.bucket.objects and not state.mongo.documents and not bg.tasks
    assert failure_diagnostics(state, 'BATCH_UPLOAD_FAILED')['error_type'] == 'CancelledError'
    fixed, _ = retry(state)
    assert fixed.status == 201


@pytest.mark.parametrize('cleanup_fails', [False, True])
def test_second_conflict_never_deletes_concurrent_winner(state, cleanup_fails):
    winner = {'doc_id': LAW, 'law_id': LAW, 'status': 'READY',
              'files': [{'filename': 'second.doc', 'supabase_path': SECOND}], 'user_id': 'WINNER'}
    original_upload = state.bucket.upload
    def race(**kwargs):
        if kwargs['path'] == SECOND:
            state.bucket.objects[SECOND] = b'WINNER'
            state.mongo.documents[LAW] = copy.deepcopy(winner)
        return original_upload(**kwargs)
    state.bucket.upload = race
    if cleanup_fails:
        def remove_fails(paths):
            state.bucket.calls.append({'op': 'remove_failed', 'keys': list(paths)})
            raise RuntimeError('FAKE_DELETE_DENIED')
        state.bucket.remove = remove_fails
    response, bg = retry(state)
    assert response.status == 409 and not bg.tasks
    assert state.bucket.objects[SECOND] == b'WINNER'
    assert state.mongo.documents[LAW] == winner
    assert not any(call.get('key') == SECOND and call['op'] == 'remove' for call in state.bucket.calls)
    assert (FIRST in state.bucket.objects) == cleanup_fails
    diagnostics = failure_diagnostics(state, 'BATCH_UPLOAD_FAILED')
    assert diagnostics['unconfirmed_upload_paths'] == []
    assert diagnostics['cleanup']['status'] == ('incomplete' if cleanup_fails else 'verified_absent_at_check')
    again, _ = retry(state)
    assert again.status == 409
    assert state.mongo.documents[LAW] == winner and state.bucket.objects[SECOND] == b'WINNER'


@pytest.mark.parametrize('failure', ['exception', 'ack_without_deletion', 'verification_unavailable'])
def test_cleanup_failure_is_explicit_not_false_rollback_success(state, caplog, failure):
    original_download = state.bucket.download
    if failure == 'exception':
        def remove(paths):
            raise RuntimeError('FAKE_DELETE_DENIED')
        state.bucket.remove = remove
    elif failure == 'ack_without_deletion':
        def remove(paths):
            state.bucket.calls.append({'op': 'remove_ack_without_deletion', 'keys': list(paths)})
            return []
        state.bucket.remove = remove
    else:
        def download(path):
            if path == FIRST:
                raise StorageApiError('Verification unavailable', 'InternalError', '500')
            return original_download(path)
        state.bucket.download = download
    response, bg = invoke(state, [file('first.doc', b'FIRST'), file('second.doc', b'')])
    assert response.status == 400 and not state.mongo.documents and not bg.tasks
    assert 'BATCH_ROLLBACK_INCOMPLETE' in response.detail
    diagnostics = failure_diagnostics(state, 'BATCH_UPLOAD_FAILED')
    assert diagnostics['cleanup']['status'] == 'incomplete'
    assert diagnostics['cleanup']['confirmed_absent'] == []
    assert diagnostics['cleanup']['unconfirmed'][0]['path'] == FIRST
    assert diagnostics['recovery'] == 'RECONCILE_REQUIRED'
    assert 'BATCH_ROLLBACK_INCOMPLETE' in caplog.text
    assert 'rollback_success' not in response.detail
    if failure != 'verification_unavailable':
        again, _ = retry(state)
        assert again.status == 409 and state.bucket.objects[FIRST] == b'FIRST'
    else:
        assert not state.bucket.objects  # deletion happened, but verification was unavailable


@pytest.mark.parametrize('commit_outcome', ['not_committed', 'committed_then_timeout', 'unacknowledged'])
def test_mongo_write_failure_retains_objects_until_reconciliation(state, commit_outcome):
    original_update = state.mongo.update_one
    def uncertain_update(query, update, upsert=False):
        if commit_outcome != 'not_committed':
            original_update(query, update, upsert)
        if commit_outcome == 'unacknowledged':
            return SimpleNamespace(acknowledged=False)
        raise TimeoutError('FAKE_MONGO_WRITE_OUTCOME_UNKNOWN')
    state.mongo.update_one = uncertain_update
    response, bg = retry(state)
    assert response.status == 502 and not bg.tasks
    assert state.bucket.objects == {FIRST: b'FIRST', SECOND: b'FIXED'}
    assert not any(call['op'] == 'remove' for call in state.bucket.calls)
    assert ('MONGO_WRITE_UNCONFIRMED' in response.detail and 'RECONCILE_REQUIRED' in response.detail)
    diagnostics = failure_diagnostics(state, 'MONGO_WRITE_UNCONFIRMED')
    assert diagnostics['retained_paths'] == [FIRST, SECOND]
    assert diagnostics['commit_outcome'] == 'unknown'
    assert bool(state.mongo.documents) == (commit_outcome != 'not_committed')
    if state.mongo.documents:
        assert [item['supabase_path'] for item in state.mongo.documents[LAW]['files']] == [FIRST, SECOND]
    before = copy.deepcopy(state.mongo.documents)
    state.mongo.update_one = original_update
    again, _ = retry(state)
    assert again.status == 409 and state.mongo.documents == before
    assert not any(call['op'] == 'remove' for call in state.bucket.calls)


def test_mongo_handle_unavailable_is_reported_without_blind_delete(state, monkeypatch):
    def unavailable():
        raise RuntimeError('FAKE_MONGO_HANDLE_UNAVAILABLE')
    monkeypatch.setattr(uploads, 'get_documents_collection', unavailable)
    response, bg = retry(state)
    assert response.status == 502 and not bg.tasks
    assert state.bucket.objects == {FIRST: b'FIRST', SECOND: b'FIXED'}
    assert not state.mongo.documents
    assert failure_diagnostics(state, 'MONGO_WRITE_UNCONFIRMED')['write_attempted'] is False


@pytest.mark.parametrize('storage_committed', [False, True])
def test_failed_storage_write_only_rolls_back_acknowledged_creations(state, storage_committed):
    original_upload = state.bucket.upload
    def uncertain_upload(**kwargs):
        if kwargs['path'] == SECOND:
            if storage_committed:
                original_upload(**kwargs)
            raise TimeoutError('FAKE_STORAGE_WRITE_OUTCOME_UNKNOWN')
        return original_upload(**kwargs)
    state.bucket.upload = uncertain_upload
    response, bg = retry(state)
    assert response.status == 502 and not state.mongo.documents and not bg.tasks
    assert FIRST not in state.bucket.objects
    assert (SECOND in state.bucket.objects) == storage_committed
    assert not any(call['op'] == 'remove' and call['key'] == SECOND for call in state.bucket.calls)
    diagnostics = failure_diagnostics(state, 'BATCH_UPLOAD_FAILED')
    assert diagnostics['unconfirmed_upload_paths'] == [SECOND]
    assert diagnostics['recovery'] == 'RECONCILE_REQUIRED'
    state.bucket.upload = original_upload
    again, _ = retry(state)
    assert again.status == (409 if storage_committed else 201)


def test_metadata_construction_failure_still_tracks_created_object(state, monkeypatch):
    model = uploads.UploadedFileInfo
    def invalid_result(**kwargs):
        raise ValueError('FAKE_METADATA_BUILD_FAILED')
    monkeypatch.setattr(uploads, 'UploadedFileInfo', invalid_result)
    response, bg = invoke(state, [file('first.doc', b'FIRST')])
    assert response.status == 502 and not bg.tasks
    assert not state.bucket.objects and not state.mongo.documents
    assert failure_diagnostics(state, 'BATCH_UPLOAD_FAILED')['stage'] == 'metadata'
    monkeypatch.setattr(uploads, 'UploadedFileInfo', model)
    fixed, _ = retry(state)
    assert fixed.status == 201


def test_mongo_log_failure_does_not_hide_cleanup_diagnostics(state, caplog):
    def unavailable(entry):
        raise RuntimeError('FAKE_PROCESSING_LOG_UNAVAILABLE')
    state.mongo.insert_one = unavailable
    response, bg = invoke(state, [file('first.doc', b'FIRST'), file('second.doc', b'')])
    assert response.status == 400 and not state.bucket.objects and not bg.tasks
    assert 'BATCH_UPLOAD_FAILED' in response.detail
    assert 'BATCH_UPLOAD_FAILED' in caplog.text
    assert 'FAKE_PROCESSING_LOG_UNAVAILABLE' in caplog.text


def test_ambiguous_delete_is_not_retried_against_new_concurrent_owner(state):
    original_upload, original_remove = state.bucket.upload, state.bucket.remove
    winner = {'doc_id': LAW, 'law_id': LAW, 'status': 'READY',
              'files': [{'filename': 'first.doc', 'supabase_path': FIRST}], 'user_id': 'NEW_OWNER'}
    def storage_error(**kwargs):
        if kwargs['path'] == SECOND:
            raise StorageApiError('Storage unavailable', 'InternalError', '500')
        return original_upload(**kwargs)
    delete_calls = []
    def delete_then_timeout(paths):
        delete_calls.append(list(paths))
        if len(delete_calls) == 1:
            original_remove(paths)  # own object was deleted
            state.bucket.objects[FIRST] = b'NEW_WINNER'  # another request now owns this key
            state.mongo.documents[LAW] = copy.deepcopy(winner)
            raise TimeoutError('FAKE_DELETE_COMMITTED_RESPONSE_LOST')
        return original_remove(paths)
    state.bucket.upload, state.bucket.remove = storage_error, delete_then_timeout
    response, bg = retry(state)
    assert response.status == 502 and not bg.tasks
    assert state.bucket.objects[FIRST] == b'NEW_WINNER'
    assert state.mongo.documents[LAW] == winner
    assert delete_calls == [[FIRST]]
    diagnostics = failure_diagnostics(state, 'BATCH_UPLOAD_FAILED')
    assert diagnostics['cleanup']['status'] == 'incomplete'
    again, _ = retry(state)
    assert again.status == 409 and state.bucket.objects[FIRST] == b'NEW_WINNER'
    assert state.mongo.documents[LAW] == winner


def test_different_filenames_same_law_id_documents_existing_replacement_risk(state):
    """Audit only: retain the existing last-writer contract, do not fix it here."""
    original_update = state.mongo.update_one
    nested = []
    def interleave(query, update, upsert=False):
        if not nested:
            nested.append(True)
            other, _ = invoke(state, [file('other.doc', b'OTHER')])
            assert other.status == 201
        return original_update(query, update, upsert)
    state.mongo.update_one = interleave
    response, _ = invoke(state, [file('first.doc', b'FIRST')])
    assert response.status == 201
    assert state.bucket.objects == {FIRST: b'FIRST', LAW + '/original/other.doc': b'OTHER'}
    assert [item['filename'] for item in state.mongo.documents[LAW]['files']] == ['first.doc']
    state.snapshots.append({'finding': 'KNOWN_MONGO_REPLACEMENT_RISK',
        'unreferenced_storage_key': LAW + '/original/other.doc', 'changed_contract': False})
    again, _ = invoke(state, [file('other.doc', b'OTHER')])
    assert again.status == 409
