"""Independent encoder observation for G3S preview. The G3V wire format is the service boundary."""
import hashlib
import json
import math
import os
import re
from importlib.metadata import version
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory
from types import SimpleNamespace

from sentence_transformers import SentenceTransformer

from app.core import config
from app.rag.steps.embedding import step_embed_question


class PreviewError(ValueError):
    pass


def require(condition, code):
    if not condition:
        raise PreviewError(code)


def digest(obj):
    data = json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


HEX = re.compile(r"[0-9a-f]{64}")
IDENTITY_DIGESTS = {"artifact_sha256", "tokenizer_sha256", "pooling_sha256", "preprocessing_sha256", "runtime_sha256"}


def writer_binding(record):
    body = record.get("embedding_binding")
    pin = record.get("embedding_binding_sha256")
    if body is None and pin is None:
        raise PreviewError("MODEL_IDENTITY_UNVERIFIED")
    try:
        require(digest(body) == pin and body["schema_version"] == "1"
                and body["law_id"] == record["law_id"] and body["revision_id"] == record["_id"]
                and body["writer_plan_sha256"] == record["writer_plan"]
                and type(body["vector_count"]) is int and body["vector_count"] == record["vectors_verified"]
                and HEX.fullmatch(body["vector_sha256"]), "EMBEDDING_RECEIPT_MISMATCH")
        writer = body["writer"]
        require(writer["role"] == "writer" and writer["input_recipe"] == "g3r-article-clause-v1",
                "EMBEDDING_RECEIPT_MISMATCH")
        identity = writer["identity"]
        require(identity is not None, "MODEL_IDENTITY_UNVERIFIED")
        require(not writer["missing"] and digest(identity) == writer["identity_sha256"]
                and all(HEX.fullmatch(identity[name]) for name in IDENTITY_DIGESTS), "EMBEDDING_RECEIPT_MISMATCH")
    except PreviewError:
        raise
    except (KeyError, TypeError, ValueError) as exc:
        raise PreviewError("EMBEDDING_RECEIPT_MISMATCH") from exc
    return body


def copy_snapshot(source, target, approved_hash):
    # Same asset manifest as the G3V writer, independently rooted in reader configuration.
    files = {}
    for path in sorted(source.rglob("*")):
        if not path.is_file() or path.name == "README.md":
            continue
        relative = path.relative_to(source)
        copied = target / relative
        copied.parent.mkdir(parents=True, exist_ok=True)
        copyfile(path, copied)
        with copied.open("rb") as stream:
            files[relative.as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
    required = {"model.safetensors", "tokenizer.json", "modules.json", "config.json", "1_Pooling/config.json"}
    require(required.issubset(files) and digest(files) == approved_hash, "MODEL_IDENTITY_UNVERIFIED")


def observe(encoder, revision, artifact_hash, descriptor):
    transformer, pooling = list(encoder.children())
    require(type(transformer).__name__ == "Transformer" and type(pooling).__name__ == "Pooling",
            "MODEL_IDENTITY_UNVERIFIED")
    tokenizer = encoder.tokenizer
    backend = json.loads(tokenizer.backend_tokenizer.to_str())
    backend.pop("padding", None)
    backend.pop("truncation", None)
    dimension = encoder.get_sentence_embedding_dimension()
    require(dimension == descriptor["dimension"], "EMBEDDING_MISMATCH")
    preprocessing = dict(max_seq_length=encoder.max_seq_length, lowercase=transformer.do_lower_case,
                         padding_side=tokenizer.padding_side, truncation_side=tokenizer.truncation_side,
                         default_prompt=encoder.default_prompt_name, prompts=encoder.prompts,
                         special_tokens=tokenizer.special_tokens_map, model_input_names=tokenizer.model_input_names)
    runtime = dict(packages={name: version(name) for name in
                             ("torch", "sentence-transformers", "transformers", "tokenizers")},
                   device=str(encoder.device), dtype=str(encoder.dtype))
    return dict(model_name=config.EMBEDDING_MODEL, artifact_revision=revision, artifact_sha256=artifact_hash,
                tokenizer_sha256=digest(backend), pooling_sha256=digest(pooling.get_config_dict()),
                preprocessing_sha256=digest(preprocessing), runtime_sha256=digest(runtime),
                normalization="l2", dimension=dimension, metric=descriptor["metric"])


def encode_verified(text, descriptor, writer):
    source = Path(os.getenv("REVISION_PREVIEW_EMBEDDING_SNAPSHOT", ""))
    expected_hash = os.getenv("REVISION_PREVIEW_EMBEDDING_ARTIFACT_SHA256", "")
    require(re.fullmatch(r"[0-9a-f]{40}", source.name) and HEX.fullmatch(expected_hash), "MODEL_IDENTITY_UNVERIFIED")
    try:
        with TemporaryDirectory(prefix="preview-encoder-") as directory:
            local = Path(directory)
            copy_snapshot(source, local, expected_hash)
            encoder = SentenceTransformer(str(local), local_files_only=True, trust_remote_code=False,
                                          model_kwargs={"use_safetensors": True})
            identity = observe(encoder, source.name, expected_hash, descriptor)
            require({k: v for k, v in identity.items() if k != "runtime_sha256"}
                    == {k: v for k, v in writer["identity"].items() if k != "runtime_sha256"}, "EMBEDDING_MISMATCH")
            # G3V records device/dtype but no GPU hardware or kernel attestation.
            require(str(encoder.device) == "cpu" and str(encoder.dtype) in ("float32", "torch.float32")
                    and identity["runtime_sha256"] == writer["identity"]["runtime_sha256"],
                    "ENCODER_RUNTIME_UNVERIFIED")
            # Observe the very instance giving B3 its vector. This instance is private to this preview.
            parameters = [(p.data_ptr(), p._version) for p in encoder.parameters()]
            vector = step_embed_question(SimpleNamespace(get_embedder=lambda: encoder), text)
            require(observe(encoder, source.name, expected_hash, descriptor) == identity
                    and parameters == [(p.data_ptr(), p._version) for p in encoder.parameters()], "ENCODER_CHANGED")
    except PreviewError:
        raise
    except (AttributeError, OSError, ValueError, TypeError, ImportError, RuntimeError) as exc:
        raise PreviewError("MODEL_IDENTITY_UNVERIFIED") from exc
    require(len(vector) == descriptor["dimension"] and all(math.isfinite(v) for v in vector)
            and math.isclose(math.fsum(v*v for v in vector), 1.0, abs_tol=1e-5), "INVALID_VECTOR_QUERY")
    return vector, dict(role="reader", input_recipe="b3-resolved-query-terms-v1", identity=identity,
                        identity_sha256=digest(identity), runtime_status="MATCHED")
