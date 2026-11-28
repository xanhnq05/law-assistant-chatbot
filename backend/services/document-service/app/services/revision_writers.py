"""Isolated adapters for revision staging. No schema creation, deletes or active writes."""
import math
import os
import struct
from contextlib import ExitStack, contextmanager
from uuid import UUID

from neo4j import GraphDatabase
from pinecone import Pinecone

from app.core import config
from app.services.pinecone_import_service import EMBEDDING_DIM, EMBEDDING_MODEL, HFEmbedder
from app.services.release_contract import EncoderObservation, WRITER_RECIPE_V1
from app.services.revision_embedding import ModelIdentityUnverified, observe, pinned_snapshot
from app.services.revision_staging import digest


def database_id(tx):
    result = tx.run("CALL db.info() YIELD id RETURN id").single(strict=True)
    value = result["id"]
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Database did not identify itself")
    return value


def batches(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def float32(values):
    return [struct.unpack("!f", struct.pack("!f", x))[0] for x in values]


CONSTRAINT = """
SHOW CONSTRAINTS YIELD type, entityType, labelsOrTypes, properties
WHERE type IN ['UNIQUENESS', 'NODE_PROPERTY_UNIQUENESS', 'NODE_KEY']
  AND entityType = 'NODE' AND labelsOrTypes = ['RevisionStagingUnit'] AND properties = ['stage_id']
RETURN count(*) AS count
"""
WRITE_GRAPH = """
UNWIND $rows AS row
MERGE (n:RevisionStagingUnit {stage_id: row.stage_id})
ON CREATE SET n = row
WITH n, row WHERE properties(n) = row
RETURN count(*) AS count
"""


class RevisionWriters:
    def __init__(self, driver, database, db_id, index, host, embedder, index_identity, observe_encoder):
        self.driver, self.database, self.index = driver, database, index
        self.destination = {"graph_id": db_id, "vector_host": host}
        self.embedder = embedder
        self.index_identity = index_identity
        self.observe_encoder = observe_encoder
        self.observation = observe_encoder()

    def vectors(self, record, units):
        vectors = []
        for group in batches(units, 32):
            self.check_encoder()
            embeddings = self.embedder.embed([unit["text"] for unit in group])
            self.check_encoder()
            for unit, values in zip(group, embeddings, strict=True):
                values = float32(values)
                if len(values) != EMBEDDING_DIM or not all(math.isfinite(x) for x in values):
                    raise ValueError("Invalid staging embedding")
                metadata = dict(revision_id=record["_id"], law_id=record["law_id"], legal_unit_id=unit["id"],
                                kind=unit["type"], content_sha256=digest(unit), embedding_sha256=digest(values))
                if self.observation.identity is not None:
                    if not math.isclose(math.fsum(v*v for v in values), 1.0, abs_tol=1e-5):
                        raise ModelIdentityUnverified("Encoder did not return L2-normalized vectors")
                    metadata["encoder_identity_sha256"] = self.observation.identity_sha256
                vectors.append(dict(id=record["_id"] + ":" + digest(unit["id"]), values=values, metadata=metadata))
        return vectors

    def check_encoder(self):
        if self.observe_encoder() != self.observation:
            raise ModelIdentityUnverified("Encoder changed during staging")

    def write_graph(self, rows):
        def persist(tx):
            if database_id(tx) != self.destination["graph_id"]:
                raise ValueError("Graph destination changed")
            if not tx.run(CONSTRAINT).single(strict=True)["count"]:
                raise ValueError("Staging needs a unique stage_id constraint")
            for group in batches(rows, 128):
                count = tx.run(WRITE_GRAPH, rows=group).single(strict=True)["count"]
                if count != len(group):
                    raise ValueError("Conflicting staged graph unit")
        with self.driver.session(database=self.database) as session:
            session.execute_write(persist)

    def write_vectors(self, revision, vectors):
        namespace = "revision-" + str(UUID(revision))
        for group in batches(vectors, 64):
            ack = self.index.upsert(vectors=group, namespace=namespace)
            if ack.upserted_count != len(group):
                raise ValueError("Incomplete staging upsert")
        self.readback_vectors(revision, vectors)

    def readback_vectors(self, revision, vectors):
        namespace = "revision-" + str(UUID(revision))
        if self.observation.identity is not None:
            expected_ids = {vector["id"] for vector in vectors}
            seen = set()
            for page in self.index.list(namespace=namespace):
                for physical_id in page:
                    if physical_id not in expected_ids or physical_id in seen:
                        raise ValueError("Unexpected staging vector inventory")
                    seen.add(physical_id)
            if seen != expected_ids:
                raise ValueError("Incomplete staging vector inventory")
        for group in batches(vectors, 64):
            ids = [v["id"] for v in group]
            read = self.index.fetch(ids=ids, namespace=namespace)
            if set(read.vectors) != set(ids):
                raise ValueError("Staged vector not yet verified")
            for expected in group:
                actual = read.vectors[expected["id"]]
                if (actual.id != expected["id"] or actual.metadata != expected["metadata"]
                        or float32(actual.values) != expected["values"]):
                    raise ValueError("Staged vector not yet verified")


def load_encoder(stack, index_identity):
    snapshot = os.getenv("REVISION_EMBEDDING_SNAPSHOT")
    approved_hash = os.getenv("REVISION_EMBEDDING_ARTIFACT_SHA256")
    if not snapshot and not approved_hash:
        missing = ["pinned_model_artifact"]
        if index_identity["dimension"] is None or index_identity["metric"] is None:
            missing.append("index_descriptor")
        observation = EncoderObservation(role="writer", input_recipe=WRITER_RECIPE_V1, identity=None,
                                         identity_sha256=None, missing=tuple(missing))
        return HFEmbedder(), lambda: observation
    try:
        local, revision = stack.enter_context(pinned_snapshot(snapshot or "", approved_hash or ""))
        embedder = HFEmbedder(local_snapshot=local)
    except (ValueError, OSError, ImportError, RuntimeError) as exc:
        raise ModelIdentityUnverified("Pinned encoder could not be loaded") from exc
    model = embedder.model
    if index_identity["dimension"] is None or index_identity["metric"] is None:
        raise ModelIdentityUnverified("Staging index descriptor does not attest dimension and metric")

    def measure():
        if embedder.model is not model:
            raise ModelIdentityUnverified("Loaded encoder instance changed")
        identity = observe(model, model_name=EMBEDDING_MODEL, revision=revision, artifact_sha256=approved_hash,
                           dimension=index_identity["dimension"], metric=index_identity["metric"])
        return EncoderObservation(role="writer", input_recipe=WRITER_RECIPE_V1, identity=identity,
                                  identity_sha256=identity.sha256)
    return embedder, measure


@contextmanager
def open_writers():
    database = os.environ["REVISION_STAGING_NEO4J_DATABASE"].strip()
    index_name = os.environ["REVISION_STAGING_PINECONE_INDEX"].strip()
    if not database or database == config.NEO4J_DATABASE or not index_name or index_name == config.PINECONE_INDEX_NAME:
        raise ValueError("Configure dedicated staging destinations")
    with ExitStack() as stack:
        driver = stack.enter_context(GraphDatabase.driver(config.NEO4J_URI,
                                     auth=(config.NEO4J_USERNAME, config.NEO4J_PASSWORD)))
        with driver.session(database=config.NEO4J_DATABASE) as active, driver.session(database=database) as stage:
            active_id, stage_id = active.execute_read(database_id), stage.execute_read(database_id)
            if active_id == stage_id:
                raise ValueError("Neo4j aliases resolve to the same database")
        pc = Pinecone(api_key=config.PINECONE_API_KEY)
        close = getattr(pc, "close", None)
        if close:
            stack.callback(close)
        active_host = pc.describe_index(config.PINECONE_INDEX_NAME).host
        descriptor = pc.describe_index(index_name)
        stage_host = descriptor.host
        if not active_host or not stage_host or active_host.rstrip(".").lower() == stage_host.rstrip(".").lower():
            raise ValueError("Pinecone indexes lack distinct hosts")
        index = stack.enter_context(pc.Index(host=stage_host))
        dimension = getattr(descriptor, "dimension", None)
        metric = getattr(descriptor, "metric", None)
        if dimension not in (None, EMBEDDING_DIM) or metric not in (None, "cosine"):
            raise ValueError("Staging index dimension or metric mismatch")
        index_identity = dict(name=index_name, host=stage_host, dimension=dimension, metric=metric)
        embedder, measure = load_encoder(stack, index_identity)
        yield RevisionWriters(driver, database, stage_id, index, stage_host, embedder, index_identity, measure)
