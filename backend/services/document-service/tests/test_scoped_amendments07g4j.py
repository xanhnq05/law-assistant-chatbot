from copy import deepcopy

import pytest

from app.services.scoped_amendments import checksum, extract, resolve_scoped, temporal_order


def article(owner, number, title, directives):
    aid = f"{owner}/a{number}"
    clauses = [dict(id=f"{aid}/k{i}", number=str(i), text=text,
                    points=[dict(id=f"{aid}/k{i}/{label}", number=label, text=value) for label,value in pts])
               for i,(text,pts) in enumerate(directives,1)]
    return dict(id=aid, number=str(number), title=title, text="\n".join(c["text"] for c in clauses), clauses=clauses)


def document(owner, number, *articles):
    return dict(document=dict(id=owner, number=number), chapters=[dict(articles=list(articles))])


def example(instruction, *, points=(), target_text="Cơ quan cũ tiếp nhận hồ sơ.", date="03 tháng 5 năm 2030"):
    src = document("am","87/2030/NĐ-CP",
        article("am",5,"Sửa đổi, bổ sung một số điều của Nghị định số 64/2028/NĐ-CP",
                [(instruction,points)]),
        article("am",6,"Hiệu lực thi hành",[(f"Nghị định này có hiệu lực từ ngày {date}.",[])]))
    target = document("base","64/2028/NĐ-CP",article("base",13,"Tên ban đầu",[
        (target_text,[("a","Điểm cũ thứ nhất."),("b","Điểm cũ thứ hai.")])]))
    rec = {"_id":"rev-A","law_id":"am","metadata":{"amends_document_id":"base","amends_revision_id":"rev-T"}}
    return rec, src, target


def resolved(args):
    rec,src,target = args
    return resolve_scoped(rec,src,target,checksum(target) if target else None,[])


def test_title_excludes_body_and_does_not_mutate_original():
    args=example('Sửa đổi tên Điều 13 như sau: “Điều 13. Tên mới”.')
    prior=deepcopy(args)
    p,=resolved(args)
    assert (p["kind"],p["before"],p["after"],p["status"])==("RENAME_ARTICLE","Tên ban đầu","Tên mới","valid")
    assert args==prior and resolved(args)==[p]


def test_multiple_points_paired_to_distinct_quoted_text():
    a,b=resolved(example('Sửa đổi điểm a và điểm b khoản 1 Điều 13 như sau:\n“a) Mới A;\nb) Mới B.”.'))
    assert [(x["target"],x["after"]) for x in (a,b)]==[("base/a13/k1/a","Mới A;"),("base/a13/k1/b","Mới B.")]
    assert all(x["status"]=="valid" for x in (a,b))


def test_mismatched_replacement_label_creates_no_valid_proof():
    p,=resolved(example('Sửa đổi điểm a và điểm b khoản 1 Điều 13 như sau: “a) Chỉ có một điểm.”.'))
    assert p["status"]=="unresolved" and p["target"] is None


def test_inherited_parent_scope():
    p,=resolved(example("Sửa đổi các điểm tại khoản 1 Điều 13 như sau:",points=[
        ("a",'Sửa đổi điểm b như sau: “b) Dữ liệu mới.”.')]))
    assert p["status"]=="valid" and p["target"]=="base/a13/k1/b"


def test_parent_scope_conflict():
    p,=resolved(example("Sửa đổi các điểm tại khoản 1 Điều 13 như sau:",points=[
        ("a",'Sửa đổi điểm b khoản 2 Điều 14 như sau: “b) Dữ liệu mới.”.')]))
    assert p["codes"]==["CONFLICTING_PARENT_SCOPE"]


def test_phrase_multiple_targets_with_missing_phrase():
    a,b=resolved(example('Thay thế cụm từ “thứ nhất” bằng cụm từ “mới” tại điểm a, điểm b khoản 1 Điều 13;'))
    assert a["status"]=="valid" and a["after"]=="Điểm cũ mới." and a["after_origin"]=="DERIVED"
    assert b["target"].endswith("/b") and b["codes"]==["PHRASE_NOT_FOUND"] and b["after"] is None


def test_phrase_ambiguous_in_scope():
    p,=resolved(example('Bãi bỏ cụm từ “cũ” tại khoản 1 Điều 13;'))
    assert p["codes"]==["AMBIGUOUS_PHRASE"] and p["after"] is None


def test_phrase_removal_differs_from_unit_repeal():
    p,q=resolved(example("Bãi bỏ các quy định sau:",points=[
        ("a",'Bãi bỏ cụm từ “ thứ nhất” tại điểm a khoản 1 Điều 13;'),("b","điểm b khoản 1 Điều 13.")]))
    assert (p["kind"],p["after"],q["kind"],q["after"])==("REMOVE_PHRASE","Điểm cũ.","REPEAL_UNIT","")
    assert p["status"]==q["status"]=="valid"


def test_full_article_replacement_requires_matching_number():
    p,=resolved(example('Sửa đổi Điều 13 như sau: “Điều 13. Quy định mới”.'))
    assert p["status"]=="valid" and p["before"].startswith("Tên ban đầu\n") and p["after"]=="Quy định mới"
    bad,=resolved(example('Sửa đổi Điều 13 như sau: “Điều 18. Sai nhãn”.'))
    assert bad["status"]=="unresolved"


def test_address_list_uses_enclosing_references_only():
    rows=extract('Bãi bỏ điểm a khoản 1, điểm b khoản 2 Điều 4 và Điều 7.')
    assert [p for _,p,_,_ in rows]==[{"article":"4","clause":"1","point":"a"},
                                    {"article":"4","clause":"2","point":"b"},{"article":"7"}]


def test_reconcile_only_with_explicit_target_revision_and_invalidate_old_review():
    rec,src,target=example('Bãi bỏ khoản 1 Điều 13.')
    no_pin=deepcopy(rec)
    no_pin["metadata"]["amends_revision_id"]=None
    missing,=resolved((no_pin,src,None))
    assert missing["scope"]=={"article":"13","clause":"1"} and missing["codes"]==["TARGET_REVISION_REQUIRED"]
    p,=resolved((rec,src,target))
    rec2=deepcopy(rec)
    rec2["metadata"]["amends_revision_id"]="rev-T2"
    q,=resolved((rec2,src,target))
    assert p["status"]==q["status"]=="valid" and checksum(p)!=checksum(q)
    wrong=deepcopy(target)
    wrong["document"]["number"]="91/2028/NĐ-CP"
    assert not resolved((rec,src,wrong))


def test_chronology_is_not_upload_order_or_current_effect():
    args=example('Bãi bỏ khoản 1 Điều 13.')
    later,=resolved(args)
    earlier_args=example('Sửa đổi tên Điều 13 như sau: “Điều 13. Khác”.',date="09 tháng 4 năm 2029")
    earlier_args[1]["chapters"][0]["articles"][0]["clauses"][0]["text"]='Sửa đổi khoản 1 Điều 13 như sau: “1. Quy định cũ.”.'
    earlier_args[0]["_id"]="other-rev"
    earlier,=resolved(earlier_args)
    timeline=temporal_order([later,earlier])
    assert timeline==temporal_order([earlier,later])
    assert timeline["status"]=="CHRONOLOGY_ONLY" and timeline["events"][0][0]=="2029-04-09"
    assert temporal_order([later,later])["status"]=="UNKNOWN"
    earlier["temporal"]=[]
    assert temporal_order([earlier,later])["status"]=="UNKNOWN"


def test_conflicting_target_occurrences_do_not_pick_first():
    rec,src,target=example("Bãi bỏ khoản 1 Điều 13.")
    target["chapters"][0]["articles"]*=2
    proof,=resolved((rec,src,target))
    assert proof["status"]=="unresolved" and proof["target"] is None



@pytest.mark.parametrize("suffix", [" và số 83/2019/NĐ-CP", " và các nghị định liên quan"])
def test_ambiguous_instrument_heading_never_uses_form_owner(suffix):
    rec,src,target=example("Bãi bỏ khoản 1 Điều 13.")
    src["chapters"][0]["articles"][0]["title"]+=suffix
    legacy={"source":"am/a5/k1","target":"base/a13/k1","status":"valid","codes":[]}
    result,=resolve_scoped(rec,src,target,checksum(target),[legacy])
    assert result["status"]=="unresolved" and result["codes"]==["AMBIGUOUS_TARGET_DOCUMENT"]
    assert legacy["status"]=="valid"
