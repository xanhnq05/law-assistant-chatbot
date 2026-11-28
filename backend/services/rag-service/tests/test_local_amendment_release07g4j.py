from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app.rag.revision_preview import proof_edges
from app.rag.revision_preview_identity import digest


def test_local_quotation_requires_separate_instrument_review(monkeypatch):
    services=Path(__file__).resolve().parents[2]
    monkeypatch.syspath_prepend(str(services))
    monkeypatch.syspath_prepend(str(services/"release-runner"))
    from local_release import ReviewRequired, local_read_policy
    pin=NS(owner_id="owner",law_id="am",revision_id="r",release_id="release",reviewed_proofs=set())
    row={"metadata":{"document_type":"AMENDMENT"}}
    m=NS(document_sha256="structured-hash")
    legal={"proofs_sha256":"proof-set-hash","all_scoped_verified":True}
    with pytest.raises(ReviewRequired,match="WHOLE_INSTRUMENT"):
        local_read_policy(row,pin,m,legal)
    pin.reviewed_proofs.add(digest(["LOCAL_TEST_QUOTATION_ONLY_V1","owner","am","r","release",
                                    m.document_sha256,legal["proofs_sha256"]]))
    assert local_read_policy(row,pin,m,legal)["amendment_use"]=="QUOTATION_ONLY"
    with pytest.raises(ReviewRequired):
        local_read_policy(row,pin,m,{**legal,"all_scoped_verified":False})
    with pytest.raises(ReviewRequired):
        local_read_policy(row,pin,m,{**legal,"proofs_sha256":"changed"})


@pytest.mark.parametrize("kind",["RENAME_ARTICLE","REPLACE_PHRASE","REMOVE_PHRASE"])
def test_scoped_changes_never_become_whole_unit_edges(kind):
    rev="09a51230-631f-4480-960b-85ad284df046"
    proof=dict(profile="scoped-v1",kind=kind,source="s",target="t",status="valid",operation="AMENDS",
               target_revision=rev,target_document_sha256="f"*64,codes=[],instruction="change",
               target_endpoint=dict(document_id="target"),source_endpoint=dict(document_id="source"))
    root=dict(id="source",manifest_metadata=dict(document_type="AMENDMENT",amends_document_id="target",
              amends_revision_id=rev),amendment_proofs=[proof])
    assert proof_edges(root,"source-revision")=={}
    proof.update(kind="REPLACE_UNIT",status="unresolved")
    assert proof_edges(root,"source-revision")=={}

@pytest.mark.parametrize(("query","expected"),[
    ("Trích nguyên văn khoản 1 Điều 5 Nghị định số 87/2023/NĐ-CP.", True),
    ("Hiện nay khoản 1 Điều 5 Nghị định số 87/2023/NĐ-CP còn áp dụng không?", False),
    ("Trích nguyên văn khoản 1 Điều 5 Nghị định số 87/2023/NĐ-CP và cho biết tôi bị phạt bao nhiêu?", False),
    ("Trích nguyên văn khoản 1 Điều 5 Nghị định số 88/2023/NĐ-CP.", False),
])
def test_quote_only_route_checks_complete_original_query(query, expected):
    from app.rag.publication_reader import explicit_quote
    cleaned = {"original":query, "query_understanding":{"source_provisions":[{"article_number":"5","clause_number":"1"}]}}
    assert explicit_quote(cleaned, {"type":"Nghị định","number":"87/2023/NĐ-CP"}) is expected
