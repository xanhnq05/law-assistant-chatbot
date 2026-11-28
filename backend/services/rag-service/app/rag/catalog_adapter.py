"""Production-capable MongoDB publication catalog adapter and reader bootstrap.

Self-contained inside rag-service so Docker builds do not depend on files outside
backend/services/rag-service/. Enforces strict trust-domain separation:
PRODUCTION never accepts LOCAL_TEST or VERIFIED_CANDIDATE routes.
"""
from __future__ import annotations

import base64
from contextlib import contextmanager
from copy import deepcopy
import hashlib
import inspect
import json
import os
from pathlib import Path
from types import SimpleNamespace as NS

from pymongo import MongoClient, ReadPreference
from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


class CatalogError(ValueError):
    pass


def checksum(value) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")
    ).hexdigest()


def approval_fingerprint(route: dict) -> str:
    """Content + authorization fingerprint binding capabilities, policy, and proofs."""
    body = {k: v for k, v in route.items() if k != "approval_id"}
    return checksum(body)


def checked(condition: bool, message: str) -> None:
    if not condition:
        raise CatalogError(message)


def _validate_route_trust(route: dict, trust_domain: str) -> None:
    checked(isinstance(route, dict), "CATALOG_CORRUPT")
    if "approval_id" in route:
        checked(
            isinstance(route["approval_id"], str)
            and route["approval_id"] == approval_fingerprint(route),
            "APPROVAL_IDENTITY_MISMATCH",
        )
    if trust_domain == "PRODUCTION":
        checked(
            route.get("environment") == "PRODUCTION"
            and route.get("state") == "SEALED_VERIFIED",
            "PRODUCTION_TRUST_DOMAIN_REJECTED",
        )
    elif trust_domain == "LOCAL_TEST":
        checked(
            route.get("environment") == "LOCAL_TEST"
            and route.get("state") == "VERIFIED_CANDIDATE",
            "RELEASE_NOT_APPROVED",
        )
    else:
        raise CatalogError("UNSUPPORTED_TRUST_DOMAIN")


def _lookup_approved(resolver, release: str, approval_id: str | None):
    if approval_id is not None:
        try:
            sig = inspect.signature(resolver)
            params = [
                p for p in sig.parameters.values()
                if p.kind in (
                    inspect.Parameter.POSITIONAL_ONLY,
                    inspect.Parameter.POSITIONAL_OR_KEYWORD,
                )
            ]
            has_varargs = any(
                p.kind == inspect.Parameter.VAR_POSITIONAL
                for p in sig.parameters.values()
            )
            if has_varargs or len(params) >= 2:
                return resolver(release, approval_id)
        except (TypeError, ValueError):
            pass
    return resolver(release)


class MongoPublicationCatalog:
    """Majority-read, CAS-updated immutable catalog over MongoDB.

    Supports both PRODUCTION (requires environment='PRODUCTION', state='SEALED_VERIFIED')
    and LOCAL_TEST (requires environment='LOCAL_TEST', state='VERIFIED_CANDIDATE').
    Separates content identity (`release`) from authorization identity (`approval_id`).
    """

    def __init__(
        self,
        database,
        approved_release=None,
        *,
        collection_name: str = "publication_catalog",
        trust_domain: str = "PRODUCTION",
    ):
        checked(trust_domain in ("PRODUCTION", "LOCAL_TEST"), "UNSUPPORTED_TRUST_DOMAIN")
        checked(bool(collection_name) and isinstance(collection_name, str), "INVALID_COLLECTION")
        self.trust_domain = trust_domain
        self.collection_name = collection_name
        coll = getattr(database, collection_name, None)
        if coll is None:
            coll = database[collection_name]
        self.rows = coll.with_options(
            read_concern=ReadConcern("majority"),
            read_preference=ReadPreference.PRIMARY,
            write_concern=WriteConcern(w="majority", j=True),
        )
        self.approved_release = approved_release

    def _immutable(self, key: str, data: dict) -> None:
        row = {"_id": key, **data}
        try:
            self.rows.insert_one(row)
        except DuplicateKeyError:
            checked(self.rows.find_one({"_id": key}) == row, "IMMUTABLE_CONFLICT")

    def bootstrap(self) -> None:
        checked(self.approved_release is not None, "PUBLISHER_REQUIRED")
        node = dict(generation=0, parent=None, routes={}, high_water={}, operation=None)
        identity = checksum(node)
        self._immutable(identity, node)
        try:
            self.rows.insert_one({"_id": "head", "snapshot": identity, "generation": 0})
        except DuplicateKeyError:
            self.pin()

    def _node(self, key: str) -> dict:
        node = self.rows.find_one({"_id": key})
        checked(node and node.pop("_id") == key and checksum(node) == key, "CATALOG_CORRUPT")
        return node

    def pin(self) -> tuple[str, dict]:
        head = self.rows.find_one({"_id": "head"})
        checked(head, "CATALOG_UNAVAILABLE")
        node = self._node(head["snapshot"])
        checked(node["generation"] == head["generation"], "CATALOG_GENERATION")
        for route in (node.get("routes") or {}).values():
            _validate_route_trust(route, self.trust_domain)
        return head["snapshot"], node

    def change(
        self,
        *,
        action: str,
        law: str,
        release: str,
        expected_generation: int,
        operation: str,
        approval_id: str | None = None,
    ) -> str:
        checked(
            self.approved_release is not None and action in ("publish", "rollback"),
            "PUBLISHER_REQUIRED",
        )
        checked(
            isinstance(operation, str)
            and 0 < len(operation) <= 128
            and type(expected_generation) is int
            and expected_generation >= 0,
            "INVALID_INTENT",
        )
        intent = dict(
            action=action,
            law=law,
            release=release,
            expected_generation=expected_generation,
            operation=operation,
        )
        if approval_id is not None:
            intent["approval_id"] = approval_id
        self._immutable("op:" + operation, intent)
        head, parent = self.pin()
        already = self._committed(head, operation)
        if already:
            return already
        checked(parent["generation"] == expected_generation, "STALE_GENERATION")

        route = _lookup_approved(self.approved_release, release, approval_id)
        checked(
            isinstance(route, dict)
            and route.get("law") == law
            and route.get("release") == release,
            "RELEASE_NOT_APPROVED",
        )
        _validate_route_trust(route, self.trust_domain)
        if approval_id is not None:
            checked(
                route.get("approval_id") == approval_id
                and approval_fingerprint(route) == approval_id,
                "APPROVAL_IDENTITY_MISMATCH",
            )

        watermark = parent["high_water"].get(law, 0)
        if action == "publish":
            checked(type(route["sequence"]) is int and route["sequence"] > watermark, "STALE_IMPORT")
        else:
            previous = self._previous(parent, law)
            checked(previous is not None and route == previous, "ROLLBACK_NOT_PREVIOUS")

        node = deepcopy(parent)
        node.update(parent=head, generation=expected_generation + 1, operation=operation)
        node["routes"][law] = deepcopy(route)
        node["high_water"][law] = max(watermark, route["sequence"])
        key = checksum(node)
        self._immutable(key, node)
        result = self.rows.update_one(
            {"_id": "head", "snapshot": head, "generation": expected_generation},
            {"$set": {"snapshot": key, "generation": node["generation"]}},
        )
        if result.acknowledged and result.matched_count == 1:
            return key
        replay = self._committed(self.pin()[0], operation)
        checked(replay, "STALE_GENERATION")
        return replay

    def _previous(self, node: dict, law: str) -> dict | None:
        active = node["routes"].get(law)
        while node["parent"]:
            node = self._node(node["parent"])
            prior = node["routes"].get(law)
            if prior != active:
                return prior
        return None

    def _committed(self, head: str | None, operation: str) -> str | None:
        while head:
            node = self._node(head)
            if node["operation"] == operation:
                return head
            head = node["parent"]
        return None


def _open_broker_reads(broker_url: str, caps_file: str, mongo_uri: str, mongo_db: str):
    """Build a read-only revision handle opener backed by a capability broker + read-only Mongo."""
    import httpx
    from app.rag.revision_preview_store import GRAPH_QUERY, PARTITION_QUERY

    class _BrokerWire:
        def __init__(self, route: dict):
            self.rev = route["revision"]
            caps = json.loads(Path(caps_file).read_bytes())
            token = caps.get(self.rev)
            if not token:
                raise CatalogError("REVISION_CAPABILITY_MISSING")
            self.http = httpx.Client(
                base_url=broker_url,
                trust_env=False,
                timeout=40,
                headers={"X-Revision": self.rev, "Authorization": token},
            )

        def call(self, op: str, **args):
            resp = self.http.post("/" + op, json=args)
            resp.raise_for_status()
            return resp.json()

        def read_original(self, bucket: str, key: str) -> bytes:
            op = "structured" if key.endswith("/structured/law.json") else "original"
            return base64.b64decode(self.call(op, key=key), validate=True)

        def session(self, *, database: str, default_access_mode: str):
            if default_access_mode != "READ":
                raise CatalogError("READ_ONLY_REQUIRED")
            serving_db_override = os.getenv("REVISION_BROKER_SERVING_DB_ALIAS", "").strip()
            call_idx = getattr(self, "_session_calls", 0)
            self._session_calls = call_idx + 1

            def run(query: str, **args):
                if query == "CALL db.info() YIELD id RETURN id":
                    target_db = serving_db_override if (call_idx == 0 and serving_db_override) else database
                    return NS(single=lambda strict=True: {"id": self.call("dbid", database=target_db)})
                if query not in (GRAPH_QUERY, PARTITION_QUERY) or args.get("revision") != self.rev:
                    raise CatalogError("DISALLOWED_GRAPH_QUERY")
                return self.call("partition", database=database, limit=args["limit"])

            from contextlib import nullcontext
            return nullcontext(NS(execute_read=lambda fn: fn(NS(run=run))))

        def describe_index(self, name: str):
            return NS(**self.call("describe", index=name))

        def Index(self, *, host: str):
            from contextlib import nullcontext

            def fetch(**args):
                return NS(vectors={k: NS(**v) for k, v in self.call("fetch", **args).items()})

            def query(**args):
                return NS(matches=[NS(**v) for v in self.call("query", **args)])

            return nullcontext(NS(list=lambda **args: [self.call("list", **args)], fetch=fetch, query=query))

        def close(self) -> None:
            self.http.close()

    @contextmanager
    def _open(route: dict):
        client = MongoClient(mongo_uri, serverSelectionTimeoutMS=5000)
        wire = _BrokerWire(route)
        try:
            db = client[mongo_db]
            yield NS(
                collection=db.document_revisions,
                driver=wire,
                pc=wire,
                read_original=wire.read_original,
            )
        finally:
            wire.close()
            client.close()

    return _open


def build_publication_reader_from_env():
    """Bootstrap a PublicationReader from deployment environment variables.

    Returns None when PUBLICATION_CATALOG_ENABLED is not 'true'.
    Fails closed when enabled with incomplete or untrusted configuration.
    """
    if os.getenv("PUBLICATION_CATALOG_ENABLED", "false").strip().lower() != "true":
        return None

    trust_domain = os.getenv("PUBLICATION_TRUST_DOMAIN", "PRODUCTION").strip().upper()
    if trust_domain not in ("PRODUCTION", "LOCAL_TEST"):
        raise CatalogError("UNSUPPORTED_TRUST_DOMAIN")

    catalog_uri = os.getenv("PUBLICATION_CATALOG_MONGO_URI", "").strip()
    catalog_db = os.getenv("PUBLICATION_CATALOG_DB", "").strip()
    catalog_coll = os.getenv("PUBLICATION_CATALOG_COLLECTION", "publication_catalog").strip() or "publication_catalog"
    rev_mongo_uri = os.getenv("REVISION_MONGO_READER_URI", "").strip()
    rev_mongo_db = os.getenv("REVISION_MONGO_READER_DB", catalog_db).strip()
    broker_url = os.getenv("REVISION_READ_BROKER_URL", "").strip()
    caps_file = os.getenv("REVISION_READ_CAPS_FILE", "").strip()

    if not catalog_uri or not catalog_db:
        raise CatalogError("PUBLICATION_CATALOG_CONFIG_MISSING")

    if trust_domain == "PRODUCTION":
        # Production requires dedicated read-only reader credentials and never reuses writer MONGODB_URI.
        writer_uri = os.getenv("MONGODB_URI", "").strip()
        if writer_uri and (catalog_uri == writer_uri or rev_mongo_uri == writer_uri):
            raise CatalogError("PRODUCTION_SHARED_WRITER_CREDENTIAL_REJECTED")
        if not rev_mongo_uri or not broker_url or not caps_file:
            raise CatalogError("PRODUCTION_REVISION_READER_CONFIG_MISSING")

    if not rev_mongo_uri or not broker_url or not caps_file:
        raise CatalogError("REVISION_READER_CONFIG_MISSING")

    from app.rag.publication_reader import PublicationReader

    client = MongoClient(catalog_uri, serverSelectionTimeoutMS=5000)
    catalog = MongoPublicationCatalog(
        client[catalog_db],
        collection_name=catalog_coll,
        trust_domain=trust_domain,
    )
    open_reads = _open_broker_reads(broker_url, caps_file, rev_mongo_uri, rev_mongo_db)
    reader = PublicationReader(catalog, open_reads, trust_domain=trust_domain)
    reader._catalog_client = client
    return reader
