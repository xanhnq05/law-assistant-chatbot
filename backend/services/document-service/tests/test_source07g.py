"""Real captured DOC paragraphs; collision rejection remains mandatory."""
import json,hashlib
import pytest
from app.services.docx_parser import Paragraph
from app.services.legal_structure_parser import LegalStructureParser
from app.services.document_integrity import DocumentIntegrityError
from document_replay_fixtures import load_replays
def parser(number='168'):
 doc='D168-2024-ND-CP' if number=='168' else 'D236-2026-ND-CP'
 rows=load_replays()['documents'][number]['07c_paragraphs']
 p=LegalStructureParser(doc,mode='original' if number=='168' else 'amendment',source_filenames=[rows[0]['source_filename']]);p.feed_paragraphs([Paragraph(**r) for r in rows]);return p,rows
def test_rejected_real168_retains_review_tree_without_renumbering():
 p,_=parser()
 with pytest.raises(DocumentIntegrityError) as error:p.build_document_dict()
 tree=error.value.review_document
 assert error.value.review_only is True
 assert len(error.value.duplicates)==3
 assert tree['document']['id']=='D168-2024-ND-CP'

def test_real168_paragraph_ledger_has_exact_hashes_and_destinations():
 p,rows=parser();ledger=p.review_diagnostics['paragraph_ledger']
 assert len(ledger)==len(rows)
 for index,(r,l) in enumerate(zip(rows,ledger),1):
  assert l['paragraph_number']==index and l['raw_sha256']==hashlib.sha256(r['text'].encode()).hexdigest()
  assert l['destinations'] or l['disposition']=='DOCUMENT_HEADER_UNMAPPED'

def test_real168_preserves_chapter_and_section_titles():
 p,rows=parser();tree=p._build_chapters_list()
 # Real title lines must survive as heading text, without new legal nodes.
 for i,r in enumerate(rows[:-1]):
  if p._classify(r['text'])[0] in ('chapter','section'):
   title=rows[i+1]['text'].strip()
   if p._classify(title)[0]=='body':assert title in json.dumps(tree,ensure_ascii=False)

@pytest.mark.parametrize('index',[66,72,86])
def test_real168_previously_lost_body_stays_in_review_tree(index):
 p,_=parser()
 text=load_replays()['lost_paragraphs'][str(index)]
 assert text in json.dumps(p._build_chapters_list(),ensure_ascii=False)

def test_real236_identity_and_body_unchanged():
 p,_=parser('236');doc=p.build_document_dict()
 assert doc['chapters']==load_replays()['expected_amendment_chapters']
