"""Occurrence/transition fidelity regressions; real captured DOC and adversarial cases."""
import copy
import pytest
from app.services.docx_parser import Paragraph
from app.services.legal_structure_parser import LegalStructureParser
from app.services.document_integrity import DocumentIntegrityError

from document_replay_fixtures import load_replays

def parse(lines):
    p=LegalStructureParser('DTEST',source_filenames=['fixture.doc'])
    p.feed_paragraphs([Paragraph(s,'fixture.doc') for s in lines])
    return p,p.build_document_dict()

def real(number='168'):
    doc='D168-2024-ND-CP' if number=='168' else 'D236-2026-ND-CP'
    rows=load_replays()['documents'][number]['07c_paragraphs']
    p=LegalStructureParser(doc,mode='original' if number=='168' else 'amendment')
    p.feed_paragraphs([Paragraph(**r) for r in rows])
    try:tree=p.build_document_dict()
    except DocumentIntegrityError as exc:tree=exc.review_document
    return p,tree

def test_header_is_unmapped_even_when_article55_contains_same_words():
    p,tree=parse(['CHÍNH PHỦ','Chương I','Điều 55. Thi hành','1. CHÍNH PHỦ'])
    row=p.verify_source_ledger(tree)[0]
    assert row['diagnostic']=='UNMAPPED' and row['destinations']==[]

def test_chapter_heading_has_exact_owner_not_matching_clause():
    p,tree=parse(['Chương I','TÊN CHƯƠNG','Mục 1','TÊN MỤC','Điều 1. Tên','1. Chương I'])
    rows=p.verify_source_ledger(tree)
    assert [r['destinations'][0]['path'] for r in rows[:4]]==['chapters/0','chapters/0','chapters/0/sections/0','chapters/0/sections/0']
    assert all(r['diagnostic']=='PRESERVED' for r in rows)

@pytest.mark.parametrize('blank',['','  ','\x07','\v','\r\n'])
def test_blank_control_lines_are_not_preserved(blank):
    p,tree=parse(['Điều 1. Tên','1. Nội dung',blank])
    rows=[r for r in p.verify_source_ledger(tree) if r['paragraph_number']==3]
    assert rows and all(r['diagnostic']=='UNMAPPED' and not r['destinations'] for r in rows)

def test_identical_text_uses_distinct_transition_occurrences():
    p,tree=parse(['Điều 1. Tên','1. Nội dung trùng','2. Nội dung trùng'])
    rows=p.verify_source_ledger(tree)
    assert rows[1]['destinations'][0]['path']!=rows[2]['destinations'][0]['path']
    assert rows[1]['ownership_origin']==rows[2]['ownership_origin']=='parser_write'
    # Without a transition receipt, matching content does not establish ownership.
    p.review_diagnostics['line_ledger'][1]['ownership_origin']='substring_candidate'
    assert p.verify_source_ledger(tree)[1]['diagnostic']=='AMBIGUOUS'

def test_exact_destination_detects_wrong_owner_even_with_text_elsewhere():
    p,tree=parse(['Chương I','Điều 1. Tên','1. Chương I'])
    bad=copy.deepcopy(tree);bad['chapters'][0]['id']='WRONG'
    assert p.verify_source_ledger(bad)[0]['diagnostic']=='WRONG_OWNER'

def test_exact_destination_detects_content_loss_not_aggregate_match():
    p,tree=parse(['Điều 1. Tên','1. Nội dung','a) Bằng chứng'])
    bad=copy.deepcopy(tree)
    bad['chapters'][0]['articles'][0]['clauses'][0]['points'][0]['text']='LOST'
    assert p.verify_source_ledger(bad)[2]['diagnostic']=='CONTENT_MISMATCH'

@pytest.mark.parametrize('raw_index,owner',[(66,'A-3-K4-Pa'),(72,'A-4-K2'),(86,'A-5-K2')])
def test_real_lost_paragraph_exact_destination(raw_index,owner):
    p,tree=real()
    text=load_replays()['lost_paragraphs'][str(raw_index)]
    rows=[r for r in p.verify_source_ledger(tree) if r['raw_text'].strip()==text]
    assert len(rows)==1 and rows[0]['diagnostic']=='PRESERVED'
    assert rows[0]['destinations'][0]['id']=='D168-2024-ND-CP-'+owner
    assert rows[0]['destinations'][0]['ownership']=='direct'

def test_duplicate_legal_ids_have_distinct_occurrence_paths():
    p,tree=real();rows=p.verify_source_ledger(tree)
    points=[d for r in rows for d in r['destinations'] if d['id']=='D168-2024-ND-CP-A-16-K2-Pđ' and d['field']=='text']
    assert len(points)==2 and len({d['path'] for d in points})==2
    assert [d['id_occurrence'] for d in points]==[1,2]

def test_real236_fidelity_does_not_change_structure():
    p,tree=real('236')
    assert tree['chapters']==load_replays()['expected_amendment_chapters']
    assert not any(r['diagnostic'] in ('WRONG_OWNER','CONTENT_MISMATCH','AMBIGUOUS') for r in p.verify_source_ledger(tree))

def test_real168_signature_table_is_document_tail_not_article55():
    p,tree=real()
    a=next(a for ch in tree['chapters'] for a in ch.get('articles',[]) if a['number']=='55')
    assert 'TM. CHÍNH PHỦ' not in a['text']
    assert 'TM. CHÍNH PHỦ' in tree['document']['part_note']
    rows=[r for r in p.verify_source_ledger(tree) if 'TM. CHÍNH PHỦ' in r['raw_text']]
    assert len(rows)==1 and rows[0]['destinations'][0]['path']=='document'
    assert rows[0]['diagnostic']=='PRESERVED'

def test_real168_quoted_amendment_point_is_not_a_source_point():
    p,tree=real()
    clause=next(a for ch in tree['chapters'] for a in ch.get('articles',[]) if a['number']=='52')['clauses'][2]
    assert clause['number']=='3'
    assert clause['points']==[]
    assert 'b) Thực hiện hành vi vi phạm quy định tại điểm i, điểm k khoản 4' in clause['text']
    rows=[r for r in p.verify_source_ledger(tree) if r['raw_text'].startswith('b) Thực hiện hành vi vi phạm quy định tại điểm i, điểm k khoản 4')]
    assert len(rows)==1 and rows[0]['destinations'][0]['id']=='D168-2024-ND-CP-A-52-K3'

def test_receipts_survive_intermediate_build_before_next_source_file():
    p,tree=parse(['Điều 1. Tên','1. Nội dung'])
    p.feed_paragraphs([Paragraph('Chương II','second.doc'),Paragraph('Điều 2. Tên khác','second.doc'),Paragraph('1. Nội dung mới','second.doc')])
    tree=p.build_document_dict()
    rows=p.verify_source_ledger(tree)
    assert len(rows)==5 and all(r['diagnostic']=='PRESERVED' for r in rows)
    assert rows[0]['destinations'][0]['id']=='DTEST-A-1'
    assert rows[3]['destinations'][0]['id']=='DTEST-A-2'
