"""Cross-service contract with actual G3R writer output and read-only fake SDK handles."""
import copy
import hashlib
import json
import subprocess
import sys
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace as NS

import pytest

from app.rag.revision_preview import preview_revision
from app.rag import revision_preview_identity as identity
from app.rag.revision_preview_store import GRAPH_QUERY, PARTITION_QUERY, PreviewError, config


@pytest.fixture(scope="session")
def produced(tmp_path_factory):
    out = tmp_path_factory.mktemp("pinned")/"inventory.json"
    here = Path(__file__).resolve()
    run = subprocess.run([sys.executable, str(here.with_name("_revision_preview_fixture07g3s.py")), str(out)],
                         cwd=here.parents[2]/"document-service", capture_output=True, timeout=120)
    assert run.returncode == 0, run.stdout.decode(errors="replace")[-3000:]
    return json.loads(out.read_text(encoding="utf8"))


@pytest.fixture
def probe(produced, monkeypatch, request, tmp_path):
    data = copy.deepcopy(produced)
    calls, results = [], []
    faults = set()
    monkeypatch.setattr(config, "NEO4J_DATABASE", "active")
    monkeypatch.setattr(config, "PINECONE_INDEX_NAME", "serving")
    monkeypatch.setattr(config, "PINECONE_NAMESPACE", "")
    def configure(char="a", weights=b"weights-a"):
        source = tmp_path / (char * 40)
        files = {"model.safetensors": weights, "tokenizer.json": b"synthetic-tokenizer", "modules.json": b"[]",
                 "config.json": b"{}", "1_Pooling/config.json": b"{}"}
        for relative, contents in files.items():
            path = source / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(contents)
        monkeypatch.setenv("REVISION_PREVIEW_EMBEDDING_SNAPSHOT", str(source))
        monkeypatch.setenv("REVISION_PREVIEW_EMBEDDING_ARTIFACT_SHA256",
                           identity.digest({k: hashlib.sha256(v).hexdigest() for k,v in files.items()}))
    configure()

    class Transformer:
        do_lower_case = False
    class Pooling:
        def get_config_dict(self):
            return {"pooling_mode": "max" if "pooling" in faults else "mean"}
    def load(path, *, local_files_only, trust_remote_code, model_kwargs):
        assert local_files_only and not trust_remote_code and model_kwargs == {"use_safetensors": True}
        assert Path(path).name.startswith("preview-encoder-")
        assert (Path(path) / "model.safetensors").read_bytes() in (b"weights-a", b"another artifact")
        state = NS(_version=0, data_ptr=lambda: 12)
        tokenizer = NS(backend_tokenizer=NS(to_str=lambda: '{"tokenizer":"b"}' if "tokenizer" in faults else '{"tokenizer":"a"}'),
                       padding_side="left" if "preprocessing" in faults else "right",
                       truncation_side="right", special_tokens_map={}, model_input_names=["input_ids"])
        def encode(texts, *, normalize_embeddings, **kwargs):
            assert normalize_embeddings
            calls.append(["encode", texts[0]])
            if "changed" in faults:
                state._version += 1
            import math
            return [NS(tolist=lambda: [.125 if "normalization" in faults else 1/math.sqrt(384)]*384)]
        return NS(children=lambda: iter([Transformer(),Pooling()]), tokenizer=tokenizer, max_seq_length=128,
                  prompts={}, default_prompt_name=None, device="cuda:0" if "device" in faults else "cpu",
                  dtype="float16" if "dtype" in faults else "float32",
                  get_sentence_embedding_dimension=lambda:384, parameters=lambda:iter([state]), encode=encode)
    monkeypatch.setattr(identity, "SentenceTransformer", load)
    class Manifest:
        def with_options(self, **options):
            return self
        def find_one(self, criteria):
            calls.append(["mongo", criteria["_id"]])
            if "race" in faults and "writer_plan" in criteria:
                return None
            return next((r for r in data["records"].values() if all(r.get(k)==v for k,v in criteria.items())), None)
    class Session:
        def __init__(self, database):
            self.database = database
        def execute_read(self, fn):
            return fn(self)
        def run(self, query, **params):
            if query.startswith("CALL db.info"):
                return NS(single=lambda strict: {"id":"db-active" if "alias" in faults else "db-"+self.database})
            assert self.database == "stage" and query in (GRAPH_QUERY, PARTITION_QUERY)
            calls.append(["graph", params["revision"]])
            if query == PARTITION_QUERY:
                return [{"row": r} for r in reversed(data["rows"].values())
                        if r["revision_id"] == params["revision"] or r["stage_id"].startswith(params["prefix"])][:params["limit"]]
            return [{"row":r} for r in reversed(data["rows"].values())
                    if r["revision_id"]==params["revision"] and r["law_id"]==params["owner"]][:params["limit"]]
    class Index:
        def list(self, namespace):
            calls.append(["list", namespace])
            return [list(data["namespaces"][namespace])]
        def fetch(self, ids, namespace):
            calls.append(["fetch", namespace])
            return NS(vectors={i:NS(**data["namespaces"][namespace][i]) for i in ids})
        def query(self, *, namespace, vector, top_k, filter, include_metadata):
            calls.append(["query", namespace])
            assert len(vector)==384 and include_metadata and filter["revision_id"]["$eq"] == namespace[9:]
            matches = [NS(id=v["id"],metadata=v["metadata"],score=1-i/100) for i,v in
                       enumerate(data["namespaces"][namespace].values()) if v["metadata"]["law_id"]==filter["law_id"]["$eq"]]
            if "rogue_hit" in faults:
                matches[0].id = "NOT_IN_RECEIPT"
            return NS(matches=matches[:top_k])
    def open_index(host):
        assert host == "stage.example"
        return nullcontext(Index())
    pc = NS(describe_index=lambda name:NS(host=name+".example" if name=="stage" else "serving.example",
                    dimension=768 if "index_dimension" in faults else 384,
                    metric=None if "missing_metric" in faults else "dotproduct" if "index_metric" in faults else "cosine"),
            Index=open_index)
    def session(database, default_access_mode):
        assert default_access_mode == "READ"
        return nullcontext(Session(database))
    def run(key="long", question="Trích nguyên văn bản gốc.", **overrides):
        r = data["records"][key]
        args = dict(question=question, law_id=r["law_id"], revision_id=r["_id"], principal=r["user_id"],
                    database="stage", index_name="stage", collection=Manifest(), driver=NS(session=session), pc=pc)
        try:
            out = preview_revision(**{**args, **overrides})
        except PreviewError as e:
            results.append({"key":key,"error":str(e)})
            raise
        results.append(out)
        return out
    yield NS(run=run, data=data, faults=faults, calls=calls, configure=configure,
             collection=Manifest(), driver=NS(session=session), pc=pc)
    request.node.user_properties.append(("preview_trace", {"calls":calls,"results":results}))


def test_complete_hierarchy_citations_and_revision_isolation(probe):
    long = probe.run()
    short = probe.run("short")
    assert long["revision_id"] != short["revision_id"] and long["law_id"] == short["law_id"]
    assert "OLD_ONLY" in str(long["messages"]) and "EXACT_POINT" in str(long["messages"])
    assert "OLD_ONLY" not in str(short) and "SHORT_ONLY" in str(short["messages"])
    chapter, = long["reconstructed"]["chapters"]
    assert chapter["sections"][0]["articles"][0]["clauses"][0]["points"][0]["text"] == "EXACT_POINT"
    for out in (long, short):
        sent = [i for i in out["receipt"]["items"] if i["sent"]]
        assert out["sources"] and len(sent) == len(out["sources"])
        for n, (item, source) in enumerate(zip(sent,out["sources"]), 1):
            assert item["citation_index"]==n and f"[{n}] {item['text']}" in out["messages"][-1]["content"]
            assert source["context_block"]==item["text"] and source["source_provenance"]["source_version"]==out["revision_id"]
        assert all(e["metadata"]["applicability"]["conclusion_allowed"] is False for e in out["legal_context"]["evidence"])
    assert {v for op,v in probe.calls if op in ("list","fetch","query")} == {long["namespace"],short["namespace"]}


@pytest.mark.parametrize("key,question", [("unknown","Trích nguyên văn bản gốc."),
    ("long","Quy định này hiện nay còn áp dụng không?"), ("heading","Trích nguyên văn bản gốc.")])
def test_status_and_structural_admission(probe,key,question):
    out = probe.run(key,question=question)
    assert not out["sources"] and not out["messages"] and not out["receipt"]["invoked"]
    assert ("STRUCTURAL_CONTEXT_ONLY" if key=="heading" else "STATUS_UNKNOWN" if key=="unknown" else "STATUS_PARTIAL") in out["receipt"]["no_context_reasons"]


@pytest.mark.parametrize("key,valid", [("verified",True),("unverified",False)])
def test_only_pinned_verified_proof_projects_relation(probe,key,valid):
    result=probe.run(key)
    proof, = result["proofs"]
    assert (proof["status"]=="valid")==valid
    assert result["sources"]
    relations=[rel for src in result["sources"] for rel in src["related_amendments"]]
    if valid:
        edge, = relations
        assert edge["source_id"]==proof["source"] and edge["target_id"]==proof["target"] and edge["type"]=="AMENDS"
        assert edge["source_document_id"]==result["law_id"] and proof["target_revision"]!=result["revision_id"]
        assert edge["target_revision"]==proof["target_revision"] and edge["target_document_sha256"]==proof["target_document_sha256"]
    else:
        assert not relations and "UNVERIFIED_TARGET" in proof["codes"]
    assert {v for op,v in probe.calls if op in ("list","fetch","query")} == {result["namespace"]}


@pytest.mark.parametrize("fault,reason", [
    ("missing","REVISION_NOT_READY_OR_NOT_OWNED"), ("owner","REVISION_NOT_READY_OR_NOT_OWNED"),
    ("principal","REVISION_NOT_READY_OR_NOT_OWNED"), ("pending","REVISION_NOT_READY_OR_NOT_OWNED"),
    ("failed","REVISION_NOT_READY_OR_NOT_OWNED"), ("retrying","REVISION_NOT_READY_OR_NOT_OWNED"),
    ("vector_revision","VECTOR_IDENTITY"), ("unit","VECTOR_IDENTITY"), ("missing_vector","VECTOR_INVENTORY"),
    ("graph_revision","GRAPH_COUNT"), ("graph_text","WRITER_PLAN_MISMATCH"), ("extra","VECTOR_INVENTORY"),
    ("receipt","WRITER_PLAN_MISMATCH"), ("race","RECEIPT_CHANGED"), ("rogue_hit","QUERY_IDENTITY"),
    ("alias","DATABASE_ALIAS"), ("wrong_question","QUESTION_OUTSIDE_PIN")])
def test_preview_fails_closed(probe,fault,reason):
    data=probe.data
    row=data["records"]["long"]
    ns=data["namespaces"]["revision-"+row["_id"]]
    v=next(iter(ns.values()))
    node=next(r for r in data["rows"].values() if r["kind"]=="point" and r["revision_id"]==row["_id"])
    args = {}
    if fault=="missing": args["revision_id"]="00000000-0000-0000-0000-000000000000"
    elif fault=="owner": args["law_id"]="OTHER"
    elif fault=="principal": args["principal"]="other"
    elif fault in ("pending","failed","retrying"): row["writer_state"]={"pending":"PENDING","failed":"STAGING_FAILED","retrying":"STAGING"}[fault]
    elif fault=="vector_revision": v["metadata"]["revision_id"]=data["records"]["short"]["_id"]
    elif fault=="unit": v["metadata"]["legal_unit_id"]="WRONG_UNIT"
    elif fault=="missing_vector": ns.pop(v["id"])
    elif fault=="graph_revision": node["revision_id"]=data["records"]["short"]["_id"]
    elif fault=="graph_text": node["payload"]=node["payload"].replace("EXACT_POINT","WRONG_POINT")
    elif fault=="extra": ns["extra"]=v
    elif fault=="receipt":
        row["writer_plan"]="0"*64
        row["embedding_binding"]["writer_plan_sha256"]=row["writer_plan"]
        row["embedding_binding_sha256"]=identity.digest(row["embedding_binding"])
    elif fault=="wrong_question": args["question"]="Trích nguyên văn Nghị định số 99/2020/NĐ-CP."
    else: probe.faults.add(fault)
    with pytest.raises(PreviewError, match=reason):
        probe.run(**args)
    if reason=="REVISION_NOT_READY_OR_NOT_OWNED":
        assert [op for op,_ in probe.calls]==["mongo"]


def test_missing_requested_clause_cannot_fall_back_to_other_revision(probe):
    out = probe.run("short", question="Trích nguyên văn khoản 2 Điều 1 trong bản gốc.")
    assert not out["sources"] and not out["messages"]
    assert "OUTSIDE_REQUESTED_PROVISION" in out["receipt"]["no_context_reasons"]


def test_mixed_parentage_and_writer_target_document_digest(probe):
    from app.rag.revision_preview_store import digest
    stage = probe.run("mixed")
    chapter, = stage["reconstructed"]["chapters"]
    assert "DIRECT_BODY" in chapter["articles"][0]["text"]
    assert "SECTION_BODY" in chapter["sections"][0]["articles"][0]["text"]
    assert "DIRECT_BODY" in str(stage["messages"]) and "SECTION_BODY" in str(stage["messages"])
    original = probe.run("long")
    amendment = probe.run("verified")
    proof, = amendment["proofs"]
    assert digest(original["reconstructed"]) == proof["target_document_sha256"]
    assert original["revision_id"] == proof["target_revision"]


def test_serving_b4_uses_its_own_namespace_before_and_after_preview(probe,monkeypatch):
    from tests.b2_b5_test._support import cleaned_query, make_engine, make_match, make_row
    from app.rag.steps import retrieval
    row = make_row(document="LEGACY")
    engine = make_engine(rows=[row])
    index = engine.get_pinecone_index()
    def query(namespace, **params):
        # Simulate both namespace inventories on the same read surface.
        if namespace == "":
            return NS(matches=[make_match(row)])
        return NS(matches=[NS(**v,score=1) for v in probe.data["namespaces"][namespace].values()])
    index.query.side_effect = query
    monkeypatch.setattr(retrieval, "PINECONE_NAMESPACE", "")
    before = retrieval.step_retrieve_hybrid(engine, cleaned_query(), [.1,.2])
    inventory = copy.deepcopy(probe.data)
    probe.run("short")
    after = retrieval.step_retrieve_hybrid(engine, cleaned_query(), [.1,.2])
    assert probe.data == inventory and before == after and len(after) == 1
    assert after[0]["law_document_id"] == "LEGACY"
    assert [call.kwargs["namespace"] for call in index.query.call_args_list] == ["",""]
