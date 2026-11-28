"""Exercise the G3V writer with immutable synthetic snapshots and in-memory stores."""
import copy
import hashlib
import math
from types import SimpleNamespace as NS

import pytest

from app.services import pinecone_import_service as pinecone
from app.services import revision_service as revisions
from app.services import revision_staging as staging
from app.services import revision_writers as writers
from app.services.release_contract import fingerprint
from app.services.revision_embedding import BOUND, UNVERIFIED, ModelIdentityUnverified, read_binding
from test_ingestion07b1 import env
from test_revision_writers07g3r import Index, world


class Transformer:
    do_lower_case = False


class Pooling:
    def __init__(self):
        self.mode = "mean"

    def get_config_dict(self):
        return {"pooling_mode": self.mode}


@pytest.fixture
def encoder_world(world, tmp_path, monkeypatch, request):
    s = world
    s.descriptor = {"dimension":384,"metric":"cosine"}
    sdk = writers.Pinecone
    def pc(**kwargs):
        client = sdk(**kwargs)
        describe = client.describe_index
        def descriptor(name):
            info = describe(name)
            vars(info).update(s.descriptor)
            return info
        client.describe_index = descriptor
        return client
    monkeypatch.setattr(writers, "Pinecone", pc)
    monkeypatch.setattr(Index, "list", lambda self, namespace: [list(self.store.indexes[self.host][namespace])], raising=False)
    s.tokenizer = "a"
    s.pooling = "mean"
    s.normalize = True
    s.drift = False
    s.load_count = 0
    s.loaded = []
    asset_files = {"model.safetensors": b"weights-a", "tokenizer.json": b"synthetic-tokenizer",
                   "modules.json":b"[]", "config.json":b"{}", "1_Pooling/config.json":b"{}"}
    def configure(char="a", weights=b"weights-a"):
        source = tmp_path / (char*40)
        files = dict(asset_files, **{"model.safetensors":weights})
        for key,value in files.items():
            path = source / key
            path.parent.mkdir(parents=True,exist_ok=True)
            path.write_bytes(value)
        monkeypatch.setenv("REVISION_EMBEDDING_SNAPSHOT", str(source))
        monkeypatch.setenv("REVISION_EMBEDDING_ARTIFACT_SHA256",
                           fingerprint({k:hashlib.sha256(v).hexdigest() for k,v in files.items()}))
    def load(path, *, local_files_only, trust_remote_code, model_kwargs):
        assert local_files_only and not trust_remote_code and model_kwargs == {"use_safetensors": True}
        from pathlib import Path
        assert Path(path).name.startswith("revision-encoder-")
        s.loaded.append(hashlib.sha256((Path(path)/"model.safetensors").read_bytes()).hexdigest())
        s.load_count += 1
        transformer, pooling = Transformer(), Pooling()
        pooling.mode=s.pooling
        tokenizer=NS(backend_tokenizer=NS(to_str=lambda:'{"tokenizer":"'+s.tokenizer+'"}'),padding_side="right",
                     truncation_side="right",special_tokens_map={},model_input_names=["input_ids"],
                     __call__=None)
        class Tokenizer:
            def __getattr__(self, name):
                return getattr(tokenizer,name)
            def __call__(self, texts, **kwargs):
                return {"input_ids":[[1,2] for _ in texts]}
        def encode(texts, *, normalize_embeddings, **kwargs):
            assert normalize_embeddings
            if s.drift:
                pooling.mode="changed"
            output=[1/math.sqrt(384)]*384 if s.normalize else [.125]*384
            return NS(tolist=lambda:[output for _ in texts])
        return NS(children=lambda:iter([transformer,pooling]),tokenizer=Tokenizer(),max_seq_length=128,prompts={},
                  default_prompt_name=None,device="cpu",dtype="float32",get_sentence_embedding_dimension=lambda:384,
                  encode=encode)
    monkeypatch.setattr(writers, "HFEmbedder", pinecone.HFEmbedder)
    monkeypatch.setattr(pinecone, "SentenceTransformer", load)
    s.configure = configure
    configure()
    evidence = []
    def snapshot(label):
        evidence.append(dict(label=label,
            rows=[dict(law_id=r["law_id"],revision_id=r["_id"],writer_state=r.get("writer_state"),
                       writer_plan=r.get("writer_plan"),embedding_binding=r.get("embedding_binding"),
                       embedding_binding_sha256=r.get("embedding_binding_sha256"),status=revisions.receipt(r).embedding_status)
                  for r in s.coll.rows.values()], vector_hashes={ns:fingerprint(list(vs.values()))
                  for ns,vs in s.indexes["stage.example"].items()},load_count=s.load_count))
    s.trace = snapshot
    yield s
    snapshot("after")
    request.node.user_properties.append(("embedding_trace", evidence))


def test_bound_snapshot_and_retry_checks_completed_inventory(encoder_world, monkeypatch):
    s=encoder_world
    row, worker=s.submit("good")
    worker.run()
    assert revisions.receipt(row).embedding_status==BOUND
    observation=read_binding(row)
    assert s.load_count == 1
    vectors=list(s.indexes["stage.example"]["revision-"+row["_id"]].values())
    assert {v["metadata"]["encoder_identity_sha256"] for v in vectors}=={observation.identity_sha256}
    assert row["embedding_binding"]["vector_sha256"]==fingerprint(vectors)
    saved=copy.deepcopy(row)
    def unexpected_write(*args,**kwargs):
        pytest.fail("completed retry must be read-only")
    monkeypatch.setattr(Index,"upsert",unexpected_write)
    _, retry=s.submit("good")
    retry.run()
    assert row==saved and s.load_count==2


@pytest.mark.parametrize("change",["artifact","tokenizer","pooling","normalization"])
def test_partial_retry_cannot_mix_encoder_identities(encoder_world, change):
    s=encoder_world
    row, worker=s.submit("retry")
    s.fail="pinecone"
    with pytest.raises(TimeoutError):
        worker.run()
    s.trace("partial vector write")
    before=copy.deepcopy(s.indexes)
    prior=row["embedding_binding_sha256"]
    assert revisions.receipt(row).embedding_status==UNVERIFIED
    s.fail=None
    if change=="artifact":
        s.configure("b",b"another 384-dimensional model")
    elif change=="normalization":
        s.normalize=False
    else:
        setattr(s,change,"changed")
    with pytest.raises((ValueError,ModelIdentityUnverified)):
        staging.stage_revision(revisions.identity(row))
    assert row["embedding_binding_sha256"]==prior and s.indexes==before


def test_retry_same_model_finishes_partial_write(encoder_world):
    s=encoder_world
    row, worker=s.submit("partial")
    s.fail="pinecone"
    with pytest.raises(TimeoutError):
        worker.run()
    s.trace("partial vector write")
    before=row["embedding_binding_sha256"]
    s.fail=None
    staging.stage_revision(revisions.identity(row))
    assert row["embedding_binding_sha256"]==before and revisions.receipt(row).embedding_status==BOUND


def test_worker_model_changes_during_encode(encoder_world):
    s=encoder_world
    s.drift=True
    row, worker=s.submit("drift")
    with pytest.raises(ModelIdentityUnverified,match="changed"):
        worker.run()
    assert revisions.receipt(row).embedding_status==UNVERIFIED
    assert not s.nodes["stage"] and not s.indexes["stage.example"]


@pytest.mark.parametrize("dimension,metric",[(768,"cosine"),(384,"dotproduct"),(384,None),(None,"cosine")])
def test_index_mismatch_fails_before_write(encoder_world,dimension,metric):
    s=encoder_world
    s.descriptor.update(dimension=dimension,metric=metric)
    row, worker=s.submit("descriptor")
    with pytest.raises(ValueError):
        worker.run()
    assert revisions.receipt(row).embedding_status==UNVERIFIED and not s.nodes["stage"] and not s.indexes["stage.example"]


def test_hash_mismatch_never_loads_unpinned_model(encoder_world,monkeypatch):
    s=encoder_world
    monkeypatch.setenv("REVISION_EMBEDDING_ARTIFACT_SHA256","0"*64)
    row, worker=s.submit("hash")
    with pytest.raises(ModelIdentityUnverified):
        worker.run()
    assert not s.load_count and revisions.receipt(row).embedding_status==UNVERIFIED


def test_legacy_completed_manifest_stays_unverified(encoder_world):
    s=encoder_world
    row, worker=s.submit("legacy")
    revisions.verify_revision(revisions.identity(row))
    row.update(writer_state="INDEX_STAGED",writer_step="complete")
    original=copy.deepcopy(row)
    staging.stage_revision(revisions.identity(row))
    assert not s.load_count and row==original and revisions.receipt(row).embedding_status==UNVERIFIED


def test_unpinned_staging_cannot_claim_model_identity(world, monkeypatch):
    monkeypatch.delenv("REVISION_EMBEDDING_SNAPSHOT", raising=False)
    monkeypatch.delenv("REVISION_EMBEDDING_ARTIFACT_SHA256", raising=False)
    row, worker = world.submit("unpinned")
    worker.run()
    assert row["writer_state"] == "INDEX_STAGED"
    assert revisions.receipt(row).embedding_status == UNVERIFIED
    assert "pinned_model_artifact" in read_binding(row).missing


def test_pinned_loader_failure_has_no_fallback(encoder_world, monkeypatch):
    calls = []
    def fail(model, **kwargs):
        calls.append(kwargs)
        raise OSError("unreadable model")
    monkeypatch.setattr(pinecone, "SentenceTransformer", fail)
    row, worker = encoder_world.submit("loader")
    with pytest.raises(ModelIdentityUnverified):
        worker.run()
    assert len(calls) == 1 and calls[0]["local_files_only"]
    assert revisions.receipt(row).embedding_status == UNVERIFIED


@pytest.mark.parametrize("change",["body","inventory","missing_vector","foreign_vector","wrong_readback_id"])
def test_receipt_or_readback_mismatch(encoder_world,change):
    s=encoder_world
    row, worker=s.submit("mismatch")
    worker.run()
    v=s.indexes["stage.example"]["revision-"+row["_id"]]
    if change=="body":
        row["embedding_binding"]["vector_sha256"]="0"*64
    elif change=="inventory":
        row["embedding_binding"]["vector_sha256"]="0"*64
        row["embedding_binding_sha256"]=fingerprint(row["embedding_binding"])
    elif change=="missing_vector":
        v.pop(next(iter(v)))
    elif change=="foreign_vector":
        v["foreign"]=next(iter(v.values()))
    else:
        next(iter(v.values()))["id"]="wrong-id"
    with pytest.raises(ValueError):
        staging.stage_revision(revisions.identity(row))
    assert row["writer_state"]=="INDEX_STAGED"


def test_old_worker_cannot_change_new_revision_evidence(encoder_world):
    s=encoder_world
    a, old=s.submit("older")
    b, new=s.submit("newer")
    s.configure("b",b"new weights")
    new.run()
    before=copy.deepcopy(b)
    s.configure("a",b"original weights")
    old.run()
    assert b==before and a["embedding_binding_sha256"]!=b["embedding_binding_sha256"]
