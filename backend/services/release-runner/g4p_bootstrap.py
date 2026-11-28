"""G4P trusted harness: wires the four read-only domains into one verifier.

`runner.py` refuses to run without a trusted `bootstrap(reader_file)` supplied by
this module - never by candidate input. This harness is the operator-owned piece
that turns an operator configuration file into a `ReleaseVerifier`:

    mongo_reader.py      -> the MongoDB revisions domain
    peer_access.py       -> the graph / vector / storage domains
    neo4j_reader.py      -> the graph peer adapter
    pinecone_reader.py   -> the vector peer adapter
    supabase_reader.py   -> the storage peer adapter
    reservation_store.py -> the operator-owned reservation pin source

The configuration file is JSON, holds no secrets (the secrets live in the
separate reader-credential file), and is written by the operator:

    {
      "mongo": {"host": "...", "port": 27017, "replica_set": "...",
                "auth_database": "admin", "database": "law_assistant",
                "authority": "mongo-staging", "username": "...",
                "credential_id": "...", "writer_principals": ["..."]},
      "neo4j": {"host": "...", "port": 7687, "database": "stage",
                "authority": "neo4j-staging", "username": "...",
                "credential_id": "...", "writer_principals": ["..."],
                "serving_database": "active", "enforcement": "ENFORCED"},
      "pinecone": {"host": "...", "index_name": "law-staging",
                   "authority": "pinecone-staging", "principal": "...",
                   "credential_id": "...", "writer_principals": ["..."],
                   "serving_index_name": "law-serving", "dimension": 384},
      "storage": {"project_url": "https://...", "bucket": "legal-documents",
                  "authority": "storage-staging", "principal": "...",
                  "credential_id": "...", "writer_principals": ["..."]},
      "reservation": {"writer_uri": "...", "reader_uri": "...",
                      "database_name": "law_assistant"}
    }

`runner.py` rejects the whole run if any shared credential is present in the
environment, and this harness reads only the operator configuration file.
"""
from __future__ import annotations

import json
from pathlib import Path

import mongo_reader
import neo4j_reader
import peer_access
import pinecone_reader
import reservation_store
import supabase_reader

CONFIG_FILE = "VERIFIER_OPERATOR_CONFIG_FILE"
MAX_CONFIG_BYTES = 65536


class HarnessError(Exception):
    """The operator configuration is missing or unusable."""


def _read_config(path):
    try:
        raw = Path(path).resolve(strict=True).read_bytes()
    except (OSError, RuntimeError, ValueError) as exc:
        raise HarnessError("OPERATOR_CONFIG_MISSING") from exc
    if len(raw) > MAX_CONFIG_BYTES:
        raise HarnessError("OPERATOR_CONFIG_MISSING")
    try:
        config = json.loads(raw)
    except ValueError as exc:
        raise HarnessError("OPERATOR_CONFIG_MISSING") from exc
    if not isinstance(config, dict):
        raise HarnessError("OPERATOR_CONFIG_MISSING")
    return config


def _section(config, name):
    section = config.get(name)
    if not isinstance(section, dict):
        raise HarnessError("OPERATOR_CONFIG_MISSING")
    return section


def _principals(section):
    values = section.get("writer_principals")
    if not isinstance(values, list) or not values:
        raise HarnessError("OPERATOR_CONFIG_MISSING")
    if not all(isinstance(v, str) and v.strip() for v in values):
        raise HarnessError("OPERATOR_CONFIG_MISSING")
    return frozenset(values)


def _build_targets(config):
    mongo = _section(config, "mongo")
    graph = _section(config, "neo4j")
    index = _section(config, "pinecone")
    storage = _section(config, "storage")

    mongo_target = mongo_reader.MongoTarget(
        host=mongo["host"], port=int(mongo["port"]),
        replica_set=mongo["replica_set"], auth_database=mongo["auth_database"],
        database=mongo["database"], authority=mongo["authority"],
        username=mongo["username"], credential_id=mongo["credential_id"],
        writer_principals=_principals(mongo))

    graph_target = neo4j_reader.Neo4jTarget(
        host=graph["host"], port=int(graph["port"]), database=graph["database"],
        authority=graph["authority"], username=graph["username"],
        credential_id=graph["credential_id"], writer_principals=_principals(graph),
        serving_database=graph.get("serving_database"),
        enforcement=graph.get("enforcement", ""))

    index_target = pinecone_reader.PineconeTarget(
        host=index["host"], index_name=index["index_name"], authority=index["authority"],
        principal=index["principal"], credential_id=index["credential_id"],
        writer_principals=_principals(index),
        serving_index_name=index.get("serving_index_name"),
        dimension=int(index.get("dimension", 384)))

    storage_target = supabase_reader.SupabaseTarget(
        project_url=storage["project_url"], bucket=storage["bucket"],
        authority=storage["authority"], principal=storage["principal"],
        credential_id=storage["credential_id"], writer_principals=_principals(storage),
        allowed_prefix=storage.get("allowed_prefix", ""))

    return mongo_target, graph_target, index_target, storage_target


def _neo4j_driver_factory(target, password):
    from neo4j import GraphDatabase
    return GraphDatabase.driver(target.host, auth=(target.username, password),
                                connection_timeout=10)


def _pinecone_client_factory(target, api_key):
    from pinecone import Pinecone
    return Pinecone(api_key=api_key)


def _supabase_client_factory(target, api_key):
    from supabase import create_client
    return create_client(target.project_url, api_key)


def build_bootstrap(config_path):
    """Return a `bootstrap(reader_file)` callable for `runner.run_candidate`."""
    config = _read_config(config_path)
    mongo_target, graph_target, index_target, storage_target = _build_targets(config)

    reservation = _section(config, "reservation")
    writer_uri = reservation.get("writer_uri")
    reader_uri = reservation.get("reader_uri")
    database_name = reservation.get("database_name")
    if not all(isinstance(v, str) and v for v in (writer_uri, reader_uri, database_name)):
        raise HarnessError("OPERATOR_CONFIG_MISSING")

    def bootstrap(secret_file):
        peers = peer_access.peer_access_factory(
            graph_target=graph_target, index_target=index_target,
            storage_target=storage_target,
            graph_opener=lambda s, p, t, n: neo4j_reader.open_graph(
                s, p, t, n, _neo4j_driver_factory),
            index_opener=lambda s, p, t, n: pinecone_reader.open_index(
                s, p, t, n, _pinecone_client_factory),
            storage_opener=lambda s, p, t, n: supabase_reader.open_storage(
                s, p, t, n, _supabase_client_factory),
            allow_network=True)

        def reservation_source(_ref):
            _, reader = reservation_store.open_stores(
                writer_uri=writer_uri, reader_uri=reader_uri, database_name=database_name)
            return reader.lookup(_ref)

        return mongo_reader.mongo_bootstrap(target=mongo_target,
                                            reservation_source=reservation_source,
                                            peer_access=peers(secret_file),
                                            allow_network=True)(secret_file)

    return bootstrap


def main():
    import os
    import runner

    path = os.environ.get(CONFIG_FILE)
    if not path or not Path(path).is_absolute():
        print(json.dumps({"status": "BLOCKED", "reason_codes": ["OPERATOR_CONFIG_MISSING"]},
                         ensure_ascii=False, sort_keys=True))
        return 2
    try:
        bootstrap = build_bootstrap(path)
    except HarnessError:
        print(json.dumps({"status": "BLOCKED", "reason_codes": ["OPERATOR_CONFIG_MISSING"]},
                         ensure_ascii=False, sort_keys=True))
        return 2
    result = runner.run_candidate(bootstrap=bootstrap)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return {"PASS": 0, "FAIL": 1, "BLOCKED": 2}[result["status"]]


if __name__ == "__main__":
    raise SystemExit(main())
