"""Real DOC replay plus finite storage tests. No cloud calls or legal relabeling."""
import hashlib,unicodedata
from pathlib import Path
from unittest.mock import Mock,patch
import pytest
from app.services.legal_structure_parser import parse_document,LegalStructureParser
from app.services.docx_parser import Paragraph
from app.services.document_integrity import DocumentIntegrityError,validate_document_integrity
from app.services.document_metadata_extractor import extract_document_metadata
from app.services.cloud_storage.original_repository import OriginalFileRepository
from app.services.cloud_storage.paths import structured_law_path,structured_relationships_path
from document_replay_fixtures import load_replays

def real(number):
 captured=load_replays()['documents'][number]
 p=Path(__file__).resolve().parents[1] / 'doc_to_test' / captured['doc_filename']
 assert hashlib.sha256(p.read_bytes()).hexdigest()==captured['doc_sha256']
 return [Paragraph(text,p.name) for text in captured['07a_paragraphs']]
def pars(lines):return [Paragraph(x,'SYNTHETIC.doc') for x in lines]
def arts(doc):return [a for ch in doc['chapters'] for a in ch.get('articles',[])+[a for s in ch.get('sections',[]) for a in s.get('articles',[])]]

def test_real236_quote_and_annex_boundaries():
 doc=parse_document(real('236'),'D236-2026-ND-CP',mode='amendment')
 validate_document_integrity(doc);assert len(arts(doc))==19
 assert not arts(doc)[-1]['clauses']
 assert 'PHỤ LỤC I' in doc['document']['part_note']
 assert 'CỤC TRƯỞNG' not in doc['document']['issuing_authority']
 assert doc['document']['date_effective']=='2026-07-01'
 assert '2027' in doc['document']['effective_date_notes']
 a=arts(doc)[1];assert [c['number'] for c in a['clauses']]==['1','2']
 assert '2. Bộ Công an' in a['clauses'][0]['text']

def test_real168_reports_source_duplicates_without_section_collision():
 with pytest.raises(DocumentIntegrityError) as caught:parse_document(real('168'),'D168-2024-ND-CP')
 assert caught.value.duplicates
 assert all('-M-' not in d['id'] for d in caught.value.duplicates)
 review=caught.value.review_diagnostics
 assert review['source_lines'] and review['duplicate_labels']
 assert any('chuyển giấy phép' in l['text'] for l in review['source_lines'])

def test_section_repeats_preserve_article_clause_point_ids():
 doc=parse_document(pars(['Chương I','Mục 1','Điều 1. SYNTHETIC','1. BODY','a) POINT','Chương II','Mục 1','Điều 2. SYNTHETIC','1. BODY']),'D-SYN')
 sections=[s for ch in doc['chapters'] for s in ch['sections']]
 assert len({s['id'] for s in sections})==2
 assert sections[0]['id']=='D-SYN-M-1'
 assert arts(doc)[0]['clauses'][0]['points'][0]['id']=='D-SYN-A-1-K1-Pa'

def test_quote_continuation_does_not_create_clause_or_article():
 doc=parse_document(pars(['Điều 1. Sửa đổi khoản 1 Điều 9','1. Sửa đổi như sau:','“1. OLD_REPLACEMENT','2. QUOTED_TWO','Điều 9. QUOTED_ARTICLE','KẾT THÚC”.','2. Sửa đổi khác.','Điều 2. Trách nhiệm','BODY','PHỤ LỤC I','1. FORM']),'D-SYN',mode='amendment')
 assert [a['number'] for a in arts(doc)]==['1','2']
 assert [c['number'] for c in arts(doc)[0]['clauses']]==['1','2']
 assert 'Điều 9. QUOTED_ARTICLE' in arts(doc)[0]['text']
 assert '1. FORM' in doc['document']['part_note']

def test_source_duplicate_points_still_reject_and_keep_labels():
 with pytest.raises(DocumentIntegrityError) as caught:parse_document(pars(['Điều 1. TEST','1. BODY','đ) FIRST','đ) SECOND']),'D-SYN')
 assert caught.value.review_diagnostics['duplicate_labels'][0]['label']=='đ'

def test_metadata_header_beats_annex_and_provision_dates_not_general():
 meta=extract_document_metadata(pars(['CHÍNH PHỦ','Số: 9/2020/NĐ-CP','Hà Nội, ngày 01 tháng 01 năm 2020','NGHỊ ĐỊNH','TEST','Điều 1. Hiệu lực','Quy định tại khoản 2 có hiệu lực thi hành từ ngày 01 tháng 01 năm 2022.','Nghị định này có hiệu lực thi hành từ ngày 01 tháng 01 năm 2021.','PHỤ LỤC I','CỤC TRƯỞNG']))
 assert meta['issuing_authority']=='CHÍNH PHỦ'
 assert meta['date_effective']=='2021-01-01'
 assert '2022' in meta['effective_date_notes']

@pytest.mark.parametrize('name',['168.2024.NĐ.CP.doc','Văn bản tiếng Việt.doc','Tên file @#.DOC'])
def test_unicode_key_is_deterministic_and_display_preserved(name):
 cs=Mock();repo=OriginalFileRepository(cs);result=repo.upload_original('D1-2020-ND-CP',name,b'DOC')
 assert result['original_filename']==name
 assert result['supabase_path'].isascii()
 assert repo._safe_filename(name)==repo._safe_filename(unicodedata.normalize('NFD',name))
 assert repo._safe_filename(name)!=repo._safe_filename(name.replace('Đ','D')+'x.doc')
 assert repo._safe_filename(name)==repo._safe_filename(name)

def test_filename_lossy_collisions_do_not_share_keys():
 names=['NĐ.doc','N_.doc','ND.doc','Né.doc','Nè.doc','a b.doc','a@b.doc']
 assert len({OriginalFileRepository._safe_filename(n) for n in names})==len(names)

def test_exact_metadata_key_and_legacy_source_name():
 cs=Mock();cs.download_bytes.return_value=b'DOC';repo=OriginalFileRepository(cs)
 records=[{'filename':'168.2024.NĐ.CP.doc','supabase_path':'admin-selected-folder/original/168.2024.N_.CP.doc'}]
 entries=repo.resolve_originals('D168-2024-ND-CP',records)
 assert entries==[{'original_filename':'168.2024.NĐ.CP.doc','storage_path':records[0]['supabase_path']}]
 assert repo.download_exact(entries[0]['storage_path'])==b'DOC'
 cs.download_bytes.assert_called_once_with(records[0]['supabase_path'])
 repo.list_originals=Mock(return_value=['168.2024.N_.CP.doc'])
 assert repo.resolve_originals('D168-2024-ND-CP',[])==[{'original_filename':'168.2024.N_.CP.doc','storage_path':'D168-2024-ND-CP/original/168.2024.N_.CP.doc'}]

def test_structured_json_names_reuse_per_folder_is_correct():
 assert structured_law_path('D1-2020-ND-CP')=='D1-2020-ND-CP/structured/law.json'
 assert structured_relationships_path('D2-2020-ND-CP')=='D2-2020-ND-CP/structured/relationships.json'
 assert structured_law_path('D1-2020-ND-CP')!=structured_law_path('D2-2020-ND-CP')

def test_duplicate_unicode_upload_rejected_before_write():
 import legacy_upload07b as svc
 from app.schemas.document import DocumentMetadata
 from fastapi import UploadFile,HTTPException
 from io import BytesIO
 metadata=DocumentMetadata(title='SYNTHETIC',document_type='ORIGINAL',document_number='1/2020/NĐ-CP',document_year=2020,date_enacted='2020-01-01',date_effective='2020-01-02',issuing_authority='TEST')
 files=[UploadFile(filename='NĐ Văn.doc',file=BytesIO(b'DOC')),UploadFile(filename=unicodedata.normalize('NFD','NĐ Văn.doc'),file=BytesIO(b'DOC'))]
 cs=Mock();repo=OriginalFileRepository(cs);repo.list_originals=Mock(return_value=[])
 with patch.object(svc,'CloudStorage',return_value=cs),patch.object(svc,'OriginalFileRepository',return_value=repo),patch.object(svc,'get_documents_collection',return_value=Mock()):
  with pytest.raises(HTTPException) as caught:
   coro=svc.handle_upload(files=files,metadata=metadata,user_id='SYNTHETIC',background_tasks=Mock())
   try:coro.send(None) # in-memory UploadFile: no event loop/self-pipe/network
   finally:coro.close()
 assert caught.value.status_code==409
 cs.upload_bytes.assert_not_called()

def test_existing_legacy_key_rejects_repeat_before_upload():
 import legacy_upload07b as svc
 from app.schemas.document import DocumentMetadata
 from fastapi import UploadFile,HTTPException
 from io import BytesIO
 metadata=DocumentMetadata(title='ADMIN DISPLAY',document_type='ORIGINAL',document_number='1/2020/NĐ-CP',document_year=2020,date_enacted='2020-01-01',date_effective='2020-01-02',issuing_authority='TEST')
 cs=Mock();repo=OriginalFileRepository(cs);repo.list_originals=Mock(return_value=['168.2024.N_.CP.doc'])
 with patch.object(svc,'CloudStorage',return_value=cs),patch.object(svc,'OriginalFileRepository',return_value=repo):
  coro=svc.handle_upload(files=[UploadFile(filename='168.2024.NĐ.CP.doc',file=BytesIO(b'DOC'))],metadata=metadata,user_id='TEST',background_tasks=Mock())
  with pytest.raises(HTTPException) as caught:
   try:coro.send(None)
   finally:coro.close()
 assert caught.value.status_code==409;cs.upload_bytes.assert_not_called()

def test_folder_scope_separate_from_filename_scope_and_display_title():
 from app.services.cloud_storage.doc_id import slugify_from_metadata
 from types import SimpleNamespace
 a=SimpleNamespace(document_number='1/2020/NĐ-CP',document_year=2020,issuing_authority='TEST',title='Admin folder text')
 b=SimpleNamespace(document_number='2/2020/NĐ-CP',document_year=2020,issuing_authority='TEST',title='Admin folder text')
 assert slugify_from_metadata(a)!=slugify_from_metadata(b)
 cs=Mock();repo=OriginalFileRepository(cs)
 first=repo.upload_original(slugify_from_metadata(a),'NĐ.doc',b'DOC')
 second=repo.upload_original(slugify_from_metadata(b),'NĐ.doc',b'DOC')
 assert first['safe_filename']==second['safe_filename']
 assert first['supabase_path']!=second['supabase_path']

def test_target_metadata_mismatch_remains_unresolved_without151_catalog():
 from app.services.amendment_detection_service import detect_relationships
 from app.services.relationship_contracts import build_relationship_contracts
 source=parse_document(real('236'),'D236-2026-ND-CP',mode='amendment')
 # Minimal different-number catalog cannot certify the stated151 target.
 target={'document':{'id':'D168-2024-ND-CP','number':'168/2024/NĐ-CP'},'chapters':[]}
 candidates=detect_relationships(parsed_doc=source,target_doc_id='D168-2024-ND-CP',source_doc_id='D236-2026-ND-CP',target_documents={'D168-2024-ND-CP':target})
 report=build_relationship_contracts(candidates,source_document=source,target_documents={'D168-2024-ND-CP':target},metadata_target_id='D168-2024-ND-CP')
 assert not report['canonical'] and not report['outgoing']

def test_processing_download_uses_saved_unicode_name_and_exact_object_path():
 from app.services import document_processing_service as svc
 from app.schemas.document import DocumentMetadata
 cs=Mock();cs.download_bytes.return_value=b'DOC';repo=OriginalFileRepository(cs)
 coll=Mock();coll.find_one.return_value={'files':[{'filename':'NĐ.doc','supabase_path':'admin-folder/original/N_.doc'}]}
 meta=DocumentMetadata(title='TEST',document_type='ORIGINAL',document_number='1/2020/NĐ-CP',document_year=2020,date_enacted='2020-01-01',date_effective='2020-01-02',issuing_authority='TEST')
 class StopAudit(Exception):pass
 with patch.object(svc,'get_documents_collection',return_value=coll),patch.object(svc,'_log_processing'),patch.object(svc,'extract_paragraphs_from_files',side_effect=StopAudit) as extract:
  result=svc.process_document_from_cloud(doc_id='D1-2020-ND-CP',law_id='D1-2020-ND-CP',metadata=meta,cs=cs,file_repo=repo,doc_repo=Mock())
 cs.download_bytes.assert_called_once_with('admin-folder/original/N_.doc')
 assert extract.call_args.args[0]==[(b'DOC','NĐ.doc')]

def test_inline_opening_quote_preserves_replacement_clause_labels():
 doc=parse_document(pars(['Điều 1. Sửa đổi Điều 9','1. Sửa đổi như sau: “1. QUOTED_ONE','2. QUOTED_TWO”.','2. INSTRUCTION_TWO']),'D-SYN',mode='amendment')
 assert [c['number'] for c in arts(doc)[0]['clauses']]==['1','2']
 assert '2. QUOTED_TWO' in arts(doc)[0]['clauses'][0]['text']

def test_scoped_effective_date_alone_does_not_set_whole_document_date():
 meta=extract_document_metadata(pars(['Số: 1/2020/NĐ-CP','Điều 1. Hiệu lực','Quy định tại khoản 2 Điều 3 có hiệu lực thi hành từ ngày 01 tháng 01 năm 2022.']))
 assert 'date_effective' not in meta
 assert '2022' in meta['effective_date_notes']

def test_ingestion_rejects_declared_target_mismatch_even_if_catalog_node_exists():
 from app.services import document_processing_service as svc
 from types import SimpleNamespace
 import copy
 source=parse_document(real('236'),'D236-2026-ND-CP',mode='amendment')
 target=copy.deepcopy(source);target['document'].update(id='D168-2024-ND-CP',number='168/2024/NĐ-CP')
 ch=target['chapters'][0];ch.update(id='D168-2024-ND-CP-CH-I',document_id='D168-2024-ND-CP',sections=[])
 a=copy.deepcopy(ch['articles'][0]);a.update(id='D168-2024-ND-CP-A-9',document_id='D168-2024-ND-CP',chapter_id=ch['id'],number='9',section_id=None)
 k={'id':a['id']+'-K1','document_id':'D168-2024-ND-CP','article_id':a['id'],'number':'1','text':'SYNTHETIC_CATALOG_ONLY','points':[]};a['clauses']=[k];ch['articles']=[a]
 repo=Mock();meta=SimpleNamespace(amends_document_id='D168-2024-ND-CP')
 with patch.object(svc,'_log_processing'),patch.object(svc,'_import_neo4j_relationships_safe',return_value={'imported':True}) as importer:
  report=svc._synchronize_relationships(doc_dict=source,law_id='D236-2026-ND-CP',doc_id='D236-2026-ND-CP',metadata=meta,doc_repo=repo,node_status={'imported':True},target_documents={'D168-2024-ND-CP':target})
 assert not report['canonical'] and report['requires_review']
 importer.assert_not_called();repo.merge_relationships_for_law.assert_not_called()

def test_storage_list_error_is_not_reported_as_empty_folder():
 cs=Mock();cs.list_prefix.side_effect=RuntimeError('SYNTHETIC_LIST_FAILURE')
 with pytest.raises(RuntimeError,match='LIST_FAILURE'):OriginalFileRepository(cs).list_originals('D1-2020-ND-CP')

def test_upload_does_not_skip_collision_check_when_listing_fails():
 import legacy_upload07b as svc
 from app.schemas.document import DocumentMetadata
 from fastapi import UploadFile,HTTPException
 from io import BytesIO
 meta=DocumentMetadata(title='TEST',document_type='ORIGINAL',document_number='1/2020/NĐ-CP',document_year=2020,date_enacted='2020-01-01',date_effective='2020-01-02',issuing_authority='TEST')
 repo=Mock();repo.list_originals.side_effect=RuntimeError('SYNTHETIC_LIST_FAILURE')
 with patch.object(svc,'CloudStorage'),patch.object(svc,'OriginalFileRepository',return_value=repo),patch.object(svc,'get_documents_collection',return_value=Mock()):
  coro=svc.handle_upload(files=[UploadFile(filename='NĐ.doc',file=BytesIO(b'DOC'))],metadata=meta,user_id='TEST',background_tasks=Mock())
  with pytest.raises(HTTPException) as caught:
   try:coro.send(None)
   finally:coro.close()
 assert caught.value.status_code==502;repo.upload_original.assert_not_called()
