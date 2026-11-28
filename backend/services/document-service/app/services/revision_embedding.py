"""Attest the encoder and vector inventory of an isolated revision writer."""
import hashlib
import json
import re
from contextlib import contextmanager
from importlib.metadata import version
from pathlib import Path
from shutil import copyfile
from tempfile import TemporaryDirectory

from app.services.release_contract import EncoderIdentity, EncoderObservation, WRITER_RECIPE_V1, fingerprint


UNVERIFIED = "MODEL_IDENTITY_UNVERIFIED"
BOUND = "MODEL_IDENTITY_BOUND"


class ModelIdentityUnverified(ValueError):
    pass


@contextmanager
def pinned_snapshot(path, expected_sha256):
    """Load from a private copy of the exact bytes whose inventory was approved."""
    source = Path(path)
    if not re.fullmatch(r"[0-9a-f]{40}", source.name) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
        raise ModelIdentityUnverified("Snapshot requires a commit ID and artifact SHA-256")
    with TemporaryDirectory(prefix="revision-encoder-") as directory:
        files = {}
        target = Path(directory)
        for entry in sorted(source.rglob("*")):
            if not entry.is_file() or entry.name == "README.md":
                continue
            relative = entry.relative_to(source)
            copied = target / relative
            copied.parent.mkdir(parents=True, exist_ok=True)
            copyfile(entry, copied)
            with copied.open("rb") as stream:
                files[relative.as_posix()] = hashlib.file_digest(stream, "sha256").hexdigest()
        required = {"model.safetensors", "tokenizer.json", "modules.json", "config.json", "1_Pooling/config.json"}
        if not required.issubset(files) or fingerprint(files) != expected_sha256:
            raise ModelIdentityUnverified("Snapshot inventory mismatch")
        yield target, source.name


def observe(encoder, *, model_name, revision, artifact_sha256, dimension, metric):
    try:
        transformer, pooling = list(encoder.children())
        if type(transformer).__name__ != "Transformer" or type(pooling).__name__ != "Pooling":
            raise ValueError("Unsupported encoder pipeline")
        tokenizer = encoder.tokenizer
        backend = json.loads(tokenizer.backend_tokenizer.to_str())
        # The fast tokenizer rewrites batch padding/truncation on each call.
        backend.pop("padding", None)
        backend.pop("truncation", None)
        if encoder.get_sentence_embedding_dimension() != dimension:
            raise ValueError("Encoder dimension disagrees with index")
        preprocessing = dict(max_seq_length=encoder.max_seq_length, lowercase=transformer.do_lower_case,
                             padding_side=tokenizer.padding_side, truncation_side=tokenizer.truncation_side,
                             default_prompt=encoder.default_prompt_name, prompts=encoder.prompts,
                             special_tokens=tokenizer.special_tokens_map, model_input_names=tokenizer.model_input_names)
        runtime = dict(packages={name: version(name) for name in
                                 ("torch", "sentence-transformers", "transformers", "tokenizers")},
                       device=str(encoder.device), dtype=str(encoder.dtype))
        return EncoderIdentity(model_name=model_name, artifact_revision=revision, artifact_sha256=artifact_sha256,
                               tokenizer_sha256=fingerprint(backend), pooling_sha256=fingerprint(pooling.get_config_dict()),
                               preprocessing_sha256=fingerprint(preprocessing), runtime_sha256=fingerprint(runtime),
                               normalization="l2", dimension=dimension, metric=metric)
    except (AttributeError, ValueError, TypeError, ImportError) as exc:
        raise ModelIdentityUnverified("Cannot measure the loaded encoder") from exc


def binding(record, writer_plan, vectors, observation, index_identity):
    return dict(schema_version="1", law_id=record["law_id"], revision_id=record["_id"],
                writer_plan_sha256=writer_plan, writer=observation.model_dump(mode="json"),
                index=index_identity, vector_count=len(vectors), vector_sha256=fingerprint(vectors))


def read_binding(record):
    """Validate the persisted writer evidence before using it as a release input."""
    body = record.get("embedding_binding")
    if body is None and record.get("embedding_binding_sha256") is None:
        return None
    if (not isinstance(body, dict) or fingerprint(body) != record.get("embedding_binding_sha256")
            or body.get("schema_version") != "1" or body.get("revision_id") != record["_id"]
            or body.get("law_id") != record["law_id"] or body.get("writer_plan_sha256") != record.get("writer_plan")):
        raise ValueError("Invalid embedding binding")
    if record.get("writer_state") == "INDEX_STAGED" and body.get("vector_count") != record.get("vectors_verified"):
        raise ValueError("Embedding inventory count mismatch")
    return EncoderObservation.model_validate(body["writer"])


def embedding_status(record):
    try:
        writer = read_binding(record)
        if (record.get("writer_state") == "INDEX_STAGED" and record.get("writer_step") == "complete"
                and writer is not None and writer.role == "writer" and writer.input_recipe == WRITER_RECIPE_V1
                and writer.identity is not None):
            return BOUND
    except (KeyError, ValueError, TypeError):
        pass
    return UNVERIFIED
