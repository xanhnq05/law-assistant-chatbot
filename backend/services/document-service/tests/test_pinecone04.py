"""Offline synthetic TASK04 regressions; no model downloads or cloud."""
import copy
import json
from types import SimpleNamespace
from unittest.mock import Mock
import pytest
from app.services import pinecone_import_service as pc
from app.services import document_processing_service as processing
from test_neo4j_sync03 import schema_law

def fake(outcomes=None, dimension=384):
    svc = pc.PineconeImportService.__new__(pc.PineconeImportService)
    svc._index_name = "law-rag-v1"
    svc._pc = Mock()
    svc._pc.describe_index.return_value = {"dimension": dimension, "status": {"ready": True}}
    svc._pc.list_indexes.return_value = [SimpleNamespace(name=svc._index_name)]
    svc._embedder = Mock()
    svc._embedder.embed.side_effect = lambda texts: [[1.0] + [0.0]*383 for t in texts]
    svc._index = Mock()
    state = {}
    responses = iter(outcomes or [])
    def upsert(*, vectors, namespace):
        value = next(responses, len(vectors))
        if isinstance(value, Exception): raise value
        for vector in vectors[:value]: state[(namespace, vector[0])] = vector
        return {"upserted_count": value}
    svc._index.upsert.side_effect = upsert
    return svc, state

def doc20():
    d = schema_law()
    ch = d["chapters"][0]
    template = ch["articles"][0]
    ch["articles"] = []
    for n in range(20):
        a = copy.deepcopy(template)
        a.update(id=d["document"]["id"]+"-A-"+str(n+1), number=str(n+1), clauses=[])
        ch["articles"].append(a)
    return d

def test_points_only_clause_gets_vector_with_context():
    d=schema_law(); c=d["chapters"][0]["articles"][0]["clauses"][0]; c["text"]=""
    units=pc.build_units([d]); u=next(u for u in units if u["id"]==c["id"])
    assert len(units)==6 and "SYNTHETIC" in u["points_text"]
    assert "Điều 3" in u["text"] and "Khoản 1" in u["text"] and "đ)" in u["text"]

@pytest.mark.parametrize("kind", ["normal", "no_clause", "section", "amendment", "long_article"])
def test_units_keep_strategy_and_text(kind):
    d=schema_law(); ch=d["chapters"][0]; a=ch["articles"][0]
    if kind in ("no_clause", "amendment"): a["clauses"]=[]
    if kind=="long_article": a["text"]="X"*12000+"TAIL"
    if kind=="section":
        ch["articles"].remove(a); a["section_id"]=ch["id"]+"-S1"
        ch["sections"]=[{"id":a["section_id"],"document_id":ch["document_id"],"chapter_id":ch["id"],"number":"1","title":"SYNTHETIC","articles":[a]}]
    units=pc.build_units([d])
    assert len(units)==(5 if kind in ("no_clause","amendment") else 6)
    u=next(u for u in units if u["id"]==a["id"])
    assert u["chapter_id"]==ch["id"] and a["text"] in u["text"]

def test_long_metadata_has_full_source_provenance_with_bounded_bytes():
    d=schema_law(); c=d["chapters"][0]["articles"][0]["clauses"][0]
    c["text"]="ộ"*10000+"TAIL"; c["points"][0]["text"]="đ"*10000+"POINT_TAIL"
    s,state=fake(); r=s.import_document_detailed(d)
    m=next(v[2] for v in state.values() if v[2]["clause_id"]==c["id"])
    assert r["indexing_complete"] and r["metadata_truncated"]>=1
    assert len(json.dumps(m,ensure_ascii=False).encode())<=40000
    assert m["raw_node_id"]==c["id"] and len(m["embedding_text_sha256"])==64
    assert m["source_artifact"].endswith("/structured/law.json") and m["metadata_truncated"]
    assert any("POINT_TAIL" in t for call in s._embedder.embed.call_args_list for t in call.args[0])

@pytest.mark.parametrize("outcomes", [[8,0,0],[8,RuntimeError("SYNTHETIC"),RuntimeError("SYNTHETIC")]])
def test_twenty_expected_eight_successful_not_completed(outcomes):
    s,state=fake(outcomes);r=s.import_document_detailed(doc20(),batch_size=8)
    assert r["expected_units"]==r["generated_units"]==20
    assert r["successful_vectors"]==8 and r["failed_vectors"]==12
    assert not r["indexing_complete"] and len(state)==8

def test_embedding_cardinality_mismatch_not_silently_zipped():
    s,state=fake();s._embedder.embed.side_effect=lambda texts:[[1.0]*384]
    r=s.import_document_detailed(schema_law())
    assert not r["indexing_complete"] and r["successful_vectors"]==0 and not state

def test_dimension_mismatch_rejects_before_upsert():
    s,state=fake(dimension=768);r=s.import_document_detailed(schema_law())
    assert not r["indexing_complete"] and not state
    assert "DIMENSION" in str(r["errors"])
    s._embedder.embed.assert_not_called()

def test_repeat_and_shrinking_import_never_deletes_stale():
    s,state=fake();d=doc20()
    assert s.import_document(d)==20 and s.import_document(d)==20 and len(state)==20
    d["chapters"][0]["articles"]=d["chapters"][0]["articles"][:8]
    r=s.import_document_detailed(d)
    assert r["successful_vectors"]==8 and len(state)==20
    assert r["stale_vectors_checked"] is False
    s._index.delete.assert_not_called()

def test_duplicate_ids_fail_before_upsert():
    s,state=fake();d=schema_law();d["chapters"][0]["articles"].append(copy.deepcopy(d["chapters"][0]["articles"][0]))
    r=s.import_document_detailed(d)
    assert not r["indexing_complete"] and r["duplicate_ids"] and not state

def test_unicode_lossy_ids_are_blocked_pending_approved_id_migration():
    s,state=fake();d=doc20();d["chapters"][0]["articles"][0]["id"]+="-đ"
    r=s.import_document_detailed(d)
    assert not r["indexing_complete"] and "ID_MIGRATION_REQUIRED" in str(r["errors"])
    assert not state

def test_namespace_is_explicit_and_recorded():
    s,state=fake();r=s.import_document_detailed(schema_law(),namespace="configured")
    assert r["namespace"]=="configured" and all(k[0]=="configured" for k in state)

def test_timeout_retry_is_bounded_and_idempotent(monkeypatch):
    monkeypatch.setattr(pc.time,"sleep",Mock())
    s,state=fake([TimeoutError("SYNTHETIC"),6]);r=s.import_document_detailed(schema_law())
    assert r["successful_vectors"]==6 and r["indexing_complete"] and len(state)==6
    assert r["retry_attempts"]==1

def test_processing_uses_detailed_completeness_not_positive_count(monkeypatch):
    from app.core import config
    monkeypatch.setattr(config,"PINECONE_IMPORT_ENABLED",True)
    s=Mock();s.import_document.return_value=8
    s.import_document_detailed.return_value={"expected_units":20,"successful_vectors":8,"indexing_complete":False}
    monkeypatch.setattr(pc,"PineconeImportService",lambda:s)
    monkeypatch.setattr(processing,"_log_processing",Mock())
    r=processing._import_pinecone_safe(doc20(),"SYNTHETIC","SYNTHETIC")
    assert not r["imported"] and r["vectors"]==8 and r["report"]["expected_units"]==20

def test_reader_namespace_mismatch_and_default_model_parity(monkeypatch, record_property):
    import os
    import runpy
    import subprocess
    import sys
    from pathlib import Path

    from app.core import config

    here = Path(__file__).resolve().parent
    reader = here.parents[1] / "rag-service"
    monkeypatch.setattr("dotenv.load_dotenv", Mock())
    monkeypatch.delenv("PINECONE_INDEX_NAME", raising=False)
    monkeypatch.setattr(config, "PINECONE_IMPORT_ENABLED", True)
    monkeypatch.setattr(processing, "_log_processing", Mock())
    scenarios = (
        ("unset", None, None, None),
        ("matching_named", "contract-corpus", "contract-corpus", None),
        ("different_namespaces", "contract-corpus", "other-corpus", None),
        ("different_model_same_dimension", None, None, "synthetic/other-encoder"),
    )
    inputs, writer_evidence = [], []
    for name, writer_ns, reader_ns, reader_model in scenarios:
        if writer_ns is None:
            monkeypatch.delenv("PINECONE_NAMESPACE", raising=False)
        else:
            monkeypatch.setenv("PINECONE_NAMESPACE", writer_ns)
        writer_config = runpy.run_path(config.__file__)
        namespace = writer_config["PINECONE_NAMESPACE"]
        monkeypatch.setattr(config, "PINECONE_NAMESPACE", namespace)
        monkeypatch.setattr(pc, "PINECONE_INDEX_NAME", writer_config["PINECONE_INDEX_NAME"])
        monkeypatch.setattr(pc, "PINECONE_API_KEY", "synthetic")
        service, state = fake(dimension=pc.EMBEDDING_DIM)
        sdk = service._pc
        sdk.Index.return_value = service._index
        monkeypatch.setattr(pc, "Pinecone", Mock(return_value=sdk))
        model = Mock(max_seq_length=32)
        model.tokenizer.side_effect = lambda texts, **kwargs: {"input_ids": [[1] for _ in texts]}
        model.encode.side_effect = lambda texts, **kwargs: SimpleNamespace(
            tolist=lambda: [[0.0] * pc.EMBEDDING_DIM for _ in texts])
        load_encoder = Mock(return_value=model)
        monkeypatch.setattr(pc, "SentenceTransformer", load_encoder)

        doc = schema_law()
        result = processing._import_pinecone_safe(doc, doc["document"]["id"], "synthetic")
        assert result["imported"] and state
        assert {item[0] for item in state} == {namespace}
        writer_evidence.append({
            "scenario": name, "namespace": namespace, "count": len(state),
            "index": sdk.Index.call_args.args[0], "model": load_encoder.call_args.args[0],
            "dimension": result["report"]["dimension"],
            "normalized": model.encode.call_args.kwargs["normalize_embeddings"],
        })
        inputs.append({
            "writer_dimension": pc.EMBEDDING_DIM,
            "environment": {"PINECONE_NAMESPACE": reader_ns, "EMBEDDING_MODEL": reader_model,
                            "EMBEDDING_DIM": str(pc.EMBEDDING_DIM) if reader_model else None},
            "vectors": [{"namespace": ns, "id": vid, "metadata": entry[2]}
                        for (ns, vid), entry in state.items()],
        })

    env = {name: value for name, value in os.environ.items()
           if not any(word in name.upper() for word in ("KEY", "PASSWORD", "TOKEN", "URI", "SECRET"))}
    child = subprocess.run(
        [sys.executable, "-I", str(here / "pinecone_reader_probe.py"), str(reader)],
        input=json.dumps(inputs), capture_output=True, encoding="utf-8", env=env, timeout=45,
    )
    assert child.returncode == 0, child.stderr
    observations = json.loads(child.stdout)
    assert len(observations) == len(scenarios)
    for (name, writer_ns, reader_ns, reader_model), writer, actual in zip(scenarios, writer_evidence, observations):
        assert writer["namespace"] == (writer_ns or "")
        assert writer["normalized"] is True
        assert actual["dimension"] == writer["dimension"]
        if reader_model:
            assert actual["configured_model"] != writer["model"]
            assert actual["rejected"] == "WRITER_READER_EMBEDDING_CONFIG_MISMATCH"
            continue
        assert actual["loaded_model"] == writer["model"]
        assert actual["normalize_embeddings"] is True
        assert actual["index"] == writer["index"]
        assert actual["namespace"] == (reader_ns or "")
        assert actual["matches"] == (writer["count"] if reader_ns == writer_ns else 0)
    record_property("namespace_parity", [
        {"writer": writer, "reader": actual}
        for writer, actual in zip(writer_evidence, observations)
    ])

def test_mapping_matches_neo4j_and_metadata_fallback():
    from fake_graph03 import Graph
    from app.services.neo4j_import_service import Neo4jImportService
    d=schema_law();g=Graph();Neo4jImportService(driver=g).import_document(d)
    s,state=fake();r=s.import_document_detailed(d)
    assert r["indexing_complete"]
    for v in state.values():
        m=v[2]
        assert m["raw_node_id"] in g.nodes and m["article_id"] in g.nodes
        assert m["text"] and g.nodes[m["raw_node_id"]]["text"]

def test_persistent_upsert_exception_not_completed():
    s,state=fake([RuntimeError("SYNTHETIC")]);r=s.import_document_detailed(schema_law())
    assert r["attempted_vectors"]==6 and r["failed_vectors"]==6 and not r["indexing_complete"]

def test_embedder_reports_token_truncation_without_changing_model_or_input():
    e=pc.HFEmbedder.__new__(pc.HFEmbedder);e.batch_size=32;e.model=Mock()
    e.model.max_seq_length=4
    e.model.tokenizer.return_value={"input_ids":[list(range(9))]}
    e.model.encode.return_value.tolist.return_value=[[1.0]+[0.0]*383]
    texts=["SYNTHETIC_LONG_TEXT"]
    assert len(e.embed(texts)[0])==384
    assert e.last_text_diagnostics==[{"tokens":9,"model_max_tokens":4,"truncated":True}]
    assert e.model.encode.call_args.args[0]==texts
    assert e.model.encode.call_args.kwargs["normalize_embeddings"] is True

def test_measure_vector_evidence(tmp_path):
    out={"execution":"offline fake index/embedder; no real vectors or model inference","scenarios":{}}
    for kind in ("normal","points_only","long","partial20","unicode","shrinking"):
        d=doc20() if kind in ("partial20","shrinking") else schema_law()
        c=d["chapters"][0]["articles"][0].get("clauses",[])
        if kind=="points_only":c[0]["text"]=""
        if kind=="long":c[0]["text"]="ộ"*10000+"TAIL"
        if kind=="unicode":d["chapters"][0]["articles"][0]["id"]+="-đ"
        s,state=fake([8,0,0] if kind=="partial20" else None)
        units=pc.build_units([d]);item={"nodes":{"articles":sum(1 for a,ch in pc._iter_articles(d["chapters"])),
            "clauses":sum(len(a["clauses"]) for a,ch in pc._iter_articles(d["chapters"])),
            "points":sum(len(c["points"]) for a,ch in pc._iter_articles(d["chapters"]) for c in a["clauses"])},
            "generated_units":len(units),"embedding_texts":[u["text"] for u in units]}
        try:
            item["result"]=s.import_document_detailed(d,batch_size=8) if hasattr(s,"import_document_detailed") else s.import_document(d,batch_size=8)
            if kind=="shrinking":
                d["chapters"][0]["articles"]=d["chapters"][0]["articles"][:8]
                item["second_result"]=s.import_document(d,batch_size=8)
        except Exception as exc:item["error"]=str(exc)
        item["stored_vectors"]=[{"id":v[0],"metadata":v[2]} for v in state.values()]
        out["scenarios"][kind]=item
    dest = tmp_path / "04_vectors.json"
    dest.write_text(json.dumps(out,ensure_ascii=False,indent=2),encoding="utf-8")
