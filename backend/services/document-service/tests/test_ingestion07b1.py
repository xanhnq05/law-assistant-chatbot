"""TASK07B.1: offline real service round trips; only DOC decoding/import backends are stubbed.

The fake bucket implements create-only under a lock and SDK-style basename listings.
These are ingestion contracts, not verified legal answers or live storage checks.
"""
import copy
import hashlib
import json
import threading
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from tempfile import SpooledTemporaryFile
from types import SimpleNamespace

import pytest
from fastapi import HTTPException, UploadFile
from storage3.exceptions import StorageApiError

from app.schemas.document import DocumentMetadata, ProcessingStatus
from app.services import document_processing_service as processing
import legacy_upload07b as uploads
from app.services.cloud_storage import CloudStorage, DocumentRepository, OriginalFileRepository
from app.services.cloud_storage import client as storage_client
from app.services.cloud_storage.doc_id import slugify_from_metadata
from app.services.cloud_storage.exceptions import StorageConflictError, StorageValidationError
from app.services.docx_parser import Paragraph

LAW = 'D1-2020-ND-CP'


class MemoryBucket:
    def __init__(self):
        self.objects = {}
        self.calls = []
        self.lock = threading.Lock()
        self.list_error = False
        self.before_upload = None

    def upload(self, *, path, file, file_options):
        options = dict(file_options)
        if self.before_upload:
            hook, self.before_upload = self.before_upload, None
            hook(path)
        with self.lock:
            self.calls.append({'op': 'upload', 'key': path, 'options': options})
            if options.get('upsert') != 'true' and path in self.objects:
                raise StorageApiError('The resource already exists', 'Duplicate', '409')
            self.objects[path] = bytes(file)
        return SimpleNamespace(path=path)

    def download(self, path):
        self.calls.append({'op': 'download', 'key': path})
        if path not in self.objects:
            raise StorageApiError('Object not found', 'not_found', '404')
        return self.objects[path]

    def list(self, *, path, options=None):
        self.calls.append({'op': 'list', 'prefix': path})
        if self.list_error:
            raise RuntimeError('FAKE_LIST_UNAVAILABLE')
        prefix = path.rstrip('/') + '/'
        names = sorted({key[len(prefix):].split('/')[0]
                        for key in self.objects if key.startswith(prefix)})
        # Storage list returns names relative to the requested folder.
        return [{'name': name} for name in names][: (options or {}).get('limit', 1000)]

    def remove(self, paths):
        for path in paths:
            self.calls.append({'op': 'remove', 'key': path})
            self.objects.pop(path, None)
        return []

    def get_public_url(self, path):
        return 'https://fake.invalid/' + path


class MemoryMongo:
    def __init__(self):
        self.documents = {}
        self.history = []
        self.logs = []

    def find_one(self, query):
        return copy.deepcopy(next((v for v in self.documents.values()
                                  if all(v.get(k) == value for k, value in query.items())), None))

    def update_one(self, query, update, upsert=False):
        current = self.find_one(query)
        if current is None:
            if not upsert:
                return SimpleNamespace(matched_count=0)
            current = {**query, **copy.deepcopy(update.get('$setOnInsert', {}))}
        current.update(copy.deepcopy(update.get('$set', {})))
        self.documents[current['doc_id']] = current
        self.history.append(copy.deepcopy(current))
        return SimpleNamespace(matched_count=1)

    def delete_one(self, query):
        current = self.find_one(query)
        if current:
            self.documents.pop(current['doc_id'])

    def insert_one(self, entry):
        self.logs.append(copy.deepcopy(entry))


class Background:
    def __init__(self):
        self.tasks = []

    def add_task(self, function, **kwargs):
        self.tasks.append((function, kwargs))

    def run(self):
        for function, kwargs in self.tasks:
            function(**kwargs)
        self.tasks.clear()


def finish(coro):
    """In-memory UploadFile needs no event loop (nor its socketpair)."""
    try:
        coro.send(None)
    except StopIteration as done:
        return done.value
    finally:
        coro.close()
    raise AssertionError('unexpected async suspension')


def metadata(number=1):
    return DocumentMetadata(title='SYNTHETIC INGESTION CONTRACT', document_type='ORIGINAL',
        document_number=f'{number}/2020/NĐ-CP', document_year=2020,
        date_enacted='2020-01-01', date_effective='2020-01-02', issuing_authority='TEST')


def upload(env, names, number=1):
    bg = Background()
    def contents(i):
        stream = SpooledTemporaryFile(max_size=1024 * 1024)
        stream.write(f'DOC_PAYLOAD_{i}'.encode())
        stream.seek(0)
        return stream
    result = finish(uploads.handle_upload(files=[UploadFile(filename=name,
        file=contents(i), headers={'content-type': 'application/msword'})
        for i, name in enumerate(names)], metadata=metadata(number), user_id='OFFLINE', background_tasks=bg))
    return result, bg


@pytest.fixture
def env(monkeypatch):
    import app.db as db
    bucket, mongo = MemoryBucket(), MemoryMongo()
    fake_supabase = SimpleNamespace(storage=SimpleNamespace(from_=lambda name: bucket))
    monkeypatch.setattr(storage_client, 'get_supabase_client',
                        lambda: SimpleNamespace(client=fake_supabase))
    monkeypatch.setattr(uploads, 'get_documents_collection', lambda: mongo)
    monkeypatch.setattr(processing, 'get_documents_collection', lambda: mongo)
    monkeypatch.setattr(db, 'get_processing_logs_collection', lambda: mongo)
    extracted, imports, parser_calls = [], [], []
    real_parser = processing.parse_document

    def capture_parser(**kwargs):
        parser_calls.append({'source_filenames': list(kwargs['source_filenames']),
            'paragraph_source_filenames': [p.source_filename for p in kwargs['paragraphs']]})
        return real_parser(**kwargs)

    def extractor(files):
        extracted.append([(data, name) for data, name in files])
        paragraphs = []
        for i, (data, name) in enumerate(files, 1):
            assert data
            paragraphs.extend(Paragraph(text, name) for text in [
                f'Điều {i}. SYNTHETIC CONTRACT', '1. SYNTHETIC_BODY_' + str(i), 'đ) SYNTHETIC_POINT_' + str(i)])
        return paragraphs

    def importer(kind):
        def accept(doc, law_id, doc_id):
            processing.validate_document_json(doc)
            imports.append({'kind': kind, 'law_id': law_id, 'document': copy.deepcopy(doc)})
            return {'enabled': True, 'imported': True}
        return accept

    monkeypatch.setattr(processing, 'extract_paragraphs_from_files', extractor)
    monkeypatch.setattr(processing, 'parse_document', capture_parser)
    monkeypatch.setattr(processing, '_import_neo4j_safe', importer('neo4j_stub'))
    monkeypatch.setattr(processing, '_import_pinecone_safe', importer('pinecone_stub'))
    return SimpleNamespace(bucket=bucket, mongo=mongo, extracted=extracted, imports=imports, parser_calls=parser_calls,
                           cs=CloudStorage('documents'))


def evidence(directory, name, data):
    (directory / (name + '.json')).write_text(json.dumps(data, ensure_ascii=False, indent=2,
                                                       default=str), encoding='utf-8')


def parsed(env, doc_id):
    doc = DocumentRepository(env.cs).load_law(doc_id)
    processing.validate_document_json(doc)
    return doc


@pytest.mark.parametrize('names', [
    ['168.2024.NĐ.CP.doc'],
    [unicodedata.normalize('NFD', 'NĐ Văn bản.doc')],
    ['Bản thứ nhất.doc', 'Bản thứ hai.doc'],
])
def test_full_unicode_upload_parse_and_reimport(env, names, tmp_path):
    (doc_id, infos), bg = upload(env, names)
    before = env.mongo.find_one({'doc_id': doc_id})
    assert before['status'] == 'PROCESSING'
    assert [f['filename'] for f in before['files']] == names
    original_objects = {f.supabase_path: env.bucket.objects[f.supabase_path] for f in infos}
    assert len(original_objects) == len(names)
    bg.run()
    first = parsed(env, doc_id)
    assert first['document']['source_file'] == ', '.join(names)
    assert [name for _, name in env.extracted[0]] == names
    assert [data for data, _ in env.extracted[0]] == list(original_objects.values())
    assert len(first['chapters'][0]['articles']) == len(names)
    assert first['chapters'][0]['articles'][0]['clauses'][0]['points'][0]['number'] == 'đ'
    assert env.mongo.find_one({'doc_id': doc_id})['status'] == 'READY'
    status, messages = uploads.trigger_reparse(doc_id)
    final = parsed(env, doc_id)
    assert status == ProcessingStatus.READY
    assert final == first
    assert [name for _, name in env.extracted[1]] == names
    assert [call['source_filenames'] for call in env.parser_calls] == [names, names]
    assert all(set(call['paragraph_source_filenames']) == set(names) for call in env.parser_calls)
    assert [x['status'] for x in env.mongo.history] == ['PROCESSING', 'READY', 'PROCESSING', 'READY']
    assert len(env.imports) == 4
    assert all(i['document']['document']['source_file'] == ', '.join(names) for i in env.imports)
    assert all(env.bucket.objects[key] == data for key, data in original_objects.items())
    assert not any(c['op'] == 'remove' for c in env.bucket.calls)
    assert all(c['options']['upsert'] == 'false' for c in env.bucket.calls
               if c['op'] == 'upload' and '/original/' in c['key'])
    summary = [json.loads(x['message']) for x in env.mongo.logs if x['stage'] == 'indexing_summary']
    assert len(summary) == 2 and all(x['search_ready'] for x in summary)
    evidence(tmp_path, 'roundtrip_' + str(len(names)) + '_' + hashlib.sha256(names[0].encode()).hexdigest()[:8], {
        'dependencies': 'in-memory Supabase/Mongo; DOC extractor and graph/vector imports stubbed',
        'original_filenames': names, 'uploaded_metadata': before['files'],
        'original_keys': list(original_objects), 'download_events': [c for c in env.bucket.calls if c['op'] == 'download'],
        'extractor_source_filenames': [[name for _, name in batch] for batch in env.extracted],
        'parser_actual_calls': env.parser_calls, 'law_source_file': final['document']['source_file'],
        'validation': 'schema_and_integrity_PASS', 'lifecycle': [x['status'] for x in env.mongo.history],
        'indexing_summary': summary, 'import_calls': len(env.imports), 'reparse_messages': messages})


@pytest.mark.parametrize('saved_name', ['168.2024.NĐ.CP.doc', None])
def test_legacy_exact_key_roundtrip(env, saved_name, tmp_path):
    path = 'admin-chosen-folder/original/168.2024.N_.CP.doc'
    record = {'supabase_path': path}
    if saved_name:
        record['filename'] = saved_name
    env.bucket.objects[path] = b'LEGACY_DOC'
    env.mongo.documents[LAW] = {'doc_id': LAW, 'law_id': LAW, 'files': [record],
        'metadata': metadata().model_dump(mode='json'), 'status': 'READY'}
    status, _ = uploads.trigger_reparse(LAW)
    assert status == ProcessingStatus.READY
    expected = saved_name or '168.2024.N_.CP.doc'
    assert parsed(env, LAW)['document']['source_file'] == expected
    assert env.extracted == [[(b'LEGACY_DOC', expected)]]
    assert env.bucket.objects[path] == b'LEGACY_DOC'
    assert not any(c['op'] == 'list' and LAW + '/original/' in c['prefix'] for c in env.bucket.calls)
    evidence(tmp_path, 'legacy_' + ('mapped' if saved_name else 'unmapped_name'), {
        'original_filename': saved_name, 'key': path, 'metadata': record,
        'download': [(c['key']) for c in env.bucket.calls if c['op'] == 'download'],
        'parser_actual_calls': env.parser_calls, 'parser_source_filename': expected,
        'final_validation_status': 'schema_and_integrity_PASS', 'final_lifecycle_status': status.value,
        'legal_source_verified': False})


@pytest.mark.parametrize('missing_index', [0, 1, 2])
def test_mixed_mapping_fails_before_download_parse_save_or_import(env, missing_index, tmp_path):
    files = [{'filename': f'Nguồn {i}.doc', 'supabase_path': f'admin-folder/original/{i}.doc'} for i in range(3)]
    files[missing_index].pop('supabase_path')
    for i in range(3):
        env.bucket.objects[f'admin-folder/original/{i}.doc'] = b'DOC'
    env.mongo.documents[LAW] = {'doc_id': LAW, 'law_id': LAW, 'files': files,
                              'metadata': metadata().model_dump(mode='json'), 'status': 'READY'}
    original = copy.deepcopy(env.bucket.objects)
    status, messages = uploads.trigger_reparse(LAW)
    assert status == ProcessingStatus.FAILED
    assert 'ORIGINAL_MAPPING_INCOMPLETE' in messages[0]
    assert f'index={missing_index}' in messages[0]
    assert files[missing_index]['filename'] in messages[0]
    assert not env.extracted and not env.parser_calls and not env.imports
    assert env.bucket.objects == original
    assert not any(c['op'] in {'download', 'upload', 'remove', 'list'} for c in env.bucket.calls)
    assert env.mongo.find_one({'doc_id': LAW})['files'] == files
    assert any(x['stage'] == 'list_originals' and x['status'] == 'error' for x in env.mongo.logs)
    evidence(tmp_path, 'mixed_' + str(missing_index), {'files': files, 'status': status.value,
        'diagnostics': messages, 'storage_calls': env.bucket.calls, 'imports': env.imports})


@pytest.mark.parametrize('records', [[{'filename': 'N_.doc'}], [None],
    [{'filename': 'NĐ.doc', 'supabase_path': ''}], [{'filename': 'NĐ.doc', 'supabase_path': 7}]])
def test_missing_path_never_falls_back_to_guessed_law_folder(env, records):
    env.bucket.objects[LAW + '/original/N_.doc'] = b'UNRELATED'
    with pytest.raises(StorageValidationError, match='ORIGINAL_MAPPING_INCOMPLETE') as caught:
        OriginalFileRepository(env.cs).resolve_originals(LAW, records)
    assert caught.value.context['code'] == 'ORIGINAL_MAPPING_INCOMPLETE'
    assert caught.value.context['records'][0]['index'] == 0
    assert env.bucket.calls == []


def test_explicit_paths_order_and_provenance_preserved(env):
    records = [{'filename': 'NĐ2.doc', 'supabase_path': 'admin-b/original/N_2.doc'},
               {'filename': 'NĐ1.doc', 'supabase_path': 'admin-a/original/N_1.doc'}]
    entries = OriginalFileRepository(env.cs).resolve_originals(LAW, records)
    assert [e['storage_path'] for e in entries] == [r['supabase_path'] for r in records]
    assert [e['original_filename'] for e in entries] == [r['filename'] for r in records]
    assert not env.bucket.calls


@pytest.mark.parametrize('name', ['NĐ Văn.doc', unicodedata.normalize('NFD', 'NĐ Văn.doc')])
def test_canonical_equivalent_repeat_rejected_without_writes(env, name):
    upload(env, ['NĐ Văn.doc'])
    state = copy.deepcopy(env.bucket.objects), copy.deepcopy(env.mongo.documents)
    with pytest.raises(HTTPException) as caught:
        upload(env, [name])
    assert caught.value.status_code == 409
    assert (env.bucket.objects, env.mongo.documents) == state
    assert len([c for c in env.bucket.calls if c['op'] == 'upload']) == 1


def test_canonical_equivalent_batch_rejected_before_any_write(env):
    with pytest.raises(HTTPException) as caught:
        upload(env, ['NĐ Văn.doc', unicodedata.normalize('NFD', 'NĐ Văn.doc')])
    assert caught.value.status_code == 409
    assert not env.bucket.objects and not env.mongo.documents


def test_two_document_folders_roundtrip_same_json_basenames(env):
    for number in (1, 2):
        (doc_id, _), bg = upload(env, ['Văn bản.doc'], number)
        bg.run()
        repo = DocumentRepository(env.cs)
        repo.save_relationships(doc_id, {'incoming': [], 'outgoing': []}, snapshot=False)
    first = parsed(env, LAW)
    second_id = slugify_from_metadata(metadata(2))
    second = parsed(env, second_id)
    assert first['document']['id'] == LAW and second['document']['id'] == second_id
    assert LAW + '/structured/law.json' in env.bucket.objects
    assert second_id + '/structured/law.json' in env.bucket.objects
    assert LAW + '/structured/relationships.json' in env.bucket.objects
    assert second_id + '/structured/relationships.json' in env.bucket.objects
    assert first['chapters'][0]['articles'][0]['id'] != second['chapters'][0]['articles'][0]['id']
    assert len(env.imports) == 4 and all(x['status'] == 'READY' for x in env.mongo.documents.values())


def test_listing_error_has_no_upload_or_mongo_change(env):
    env.bucket.list_error = True
    with pytest.raises(HTTPException) as caught:
        upload(env, ['Nguồn.doc'])
    assert caught.value.status_code == 502
    assert not env.bucket.objects and not env.mongo.documents and not env.imports
    assert [c['op'] for c in env.bucket.calls] == ['list']


def test_race_after_preflight_cannot_overwrite_or_delete_winner(env):
    winning_record = {'doc_id': LAW, 'law_id': LAW, 'status': 'READY', 'owner': 'CONCURRENT_WINNER'}
    def concurrent_upload(key):
        env.bucket.objects[key] = b'WINNER_BYTES'
        env.mongo.documents[LAW] = copy.deepcopy(winning_record)
    env.bucket.before_upload = concurrent_upload
    with pytest.raises(HTTPException) as caught:
        upload(env, ['NĐ.doc'])
    assert caught.value.status_code == 409
    key = LAW + '/original/' + OriginalFileRepository._safe_filename('NĐ.doc')
    assert env.bucket.objects[key] == b'WINNER_BYTES'
    assert env.mongo.documents[LAW] == winning_record
    assert not any(c['op'] == 'remove' for c in env.bucket.calls)


def test_batch_conflict_only_rolls_back_objects_created_by_this_request(env):
    winner_key = LAW + '/original/second.doc'
    env.mongo.documents[LAW] = {'doc_id': LAW, 'law_id': LAW, 'status': 'READY', 'owner': 'WINNER'}
    prior = copy.deepcopy(env.mongo.documents)
    original_upload = env.bucket.upload
    def race(**kwargs):
        if kwargs['path'] == winner_key:
            env.bucket.objects[winner_key] = b'WINNER'
        return original_upload(**kwargs)
    env.bucket.upload = race
    with pytest.raises(HTTPException) as caught:
        upload(env, ['first.doc', 'second.doc'])
    assert caught.value.status_code == 409
    assert env.bucket.objects == {winner_key: b'WINNER'}
    assert env.mongo.documents == prior
    assert [c['key'] for c in env.bucket.calls if c['op'] == 'remove'] == [LAW + '/original/first.doc']


def test_simultaneous_create_only_uploads_have_one_winner(env):
    barrier = threading.Barrier(2)
    def attempt(data):
        barrier.wait(timeout=10)
        try:
            OriginalFileRepository(env.cs).upload_original(LAW, 'NĐ.doc', data)
            return 'created', data
        except StorageConflictError:
            return 'conflict', data
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(attempt, [b'FIRST', b'SECOND']))
    assert sorted(state for state, _ in results) == ['conflict', 'created']
    winner = next(data for state, data in results if state == 'created')
    assert list(env.bucket.objects.values()) == [winner]


def test_global_structured_upsert_retained(env):
    # Mutable relationship JSON retains the generic upsert contract.
    key = LAW + '/structured/relationships.json'
    env.cs.upload_json(key, {'revision': 1})
    env.cs.upload_json(key, {'revision': 2})
    assert env.cs.download_json(key) == {'revision': 2}
    assert all(c['options']['upsert'] == 'true' for c in env.bucket.calls if c['op'] == 'upload')


def test_installed_sdk_serializes_create_only_to_post_x_upsert_false(env, monkeypatch, tmp_path):
    """Exercise installed SDK HTTP serialization without any network/socket."""
    import httpx
    from yarl import URL
    from storage3._sync.file_api import SyncBucketProxy
    requests = []
    def respond(request):
        requests.append({'method': request.method, 'url': str(request.url),
                         'x-upsert': request.headers.get('x-upsert')})
        return httpx.Response(200, json={'Key': 'documents/' + LAW + '/original/test.doc'})
    with httpx.Client(transport=httpx.MockTransport(respond)) as http:
        bucket = SyncBucketProxy('documents', URL('https://fake.invalid/storage/v1/'),
                                httpx.Headers(), http)
        monkeypatch.setattr(env.cs, '_bucket_handle', lambda: bucket)
        OriginalFileRepository(env.cs).upload_original(LAW, 'test.doc', b'DOC')
    assert len(requests) == 1
    assert requests[0]['method'] == 'POST'
    assert requests[0]['x-upsert'] == 'false'
    evidence(tmp_path, 'sdk_contract', {'dependency': 'installed storage3', 'requests': requests,
                              'transport': 'httpx.MockTransport, no live IO'})
