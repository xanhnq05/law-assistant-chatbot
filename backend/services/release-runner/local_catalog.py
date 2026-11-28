"""Isolated publication catalog. No production bootstrap, endpoint or production seal."""
import hashlib
import inspect
import json
from copy import deepcopy

from pymongo import ReadPreference
from pymongo.errors import DuplicateKeyError
from pymongo.read_concern import ReadConcern
from pymongo.write_concern import WriteConcern


class CatalogError(ValueError):
    pass


def checksum(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def approval_fingerprint(route):
    return checksum({k: v for k, v in route.items() if k != "approval_id"})


def checked(condition, message):
    if not condition:
        raise CatalogError(message)


def _lookup_approval(approved_release, release, approval_id):
    if approval_id is not None:
        try:
            sig = inspect.signature(approved_release)
            params = [p for p in sig.parameters.values()
                      if p.kind in (inspect.Parameter.POSITIONAL_ONLY, inspect.Parameter.POSITIONAL_OR_KEYWORD)]
            has_varargs = any(p.kind == inspect.Parameter.VAR_POSITIONAL for p in sig.parameters.values())
            if has_varargs or len(params) >= 2:
                return approved_release(release, approval_id)
        except (TypeError, ValueError):
            pass
    return approved_release(release)


class LocalCatalog:
    """One majority-read head; immutable proposals and committed history in an isolated DB."""

    def __init__(self, database, approved_release=None):
        checked(database.name == "g4i_isolated" and database.client.address[0] in
                ("127.0.0.1", "codex-g4i-mongo"), "LOCAL_TARGET_REQUIRED")
        self.rows = database.catalog.with_options(read_concern=ReadConcern("majority"),
                read_preference=ReadPreference.PRIMARY, write_concern=WriteConcern(w="majority", j=True))
        # Operator-installed lookup of attestations in a verifier-owned read-only location.
        self.approved_release = approved_release

    def _immutable(self, key, data):
        row = {"_id": key, **data}
        try:
            self.rows.insert_one(row)
        except DuplicateKeyError:
            checked(self.rows.find_one({"_id": key}) == row, "IMMUTABLE_CONFLICT")

    def bootstrap(self):
        checked(self.approved_release is not None, "PUBLISHER_REQUIRED")
        node = dict(generation=0, parent=None, routes={}, high_water={}, operation=None)
        identity = checksum(node)
        self._immutable(identity, node)
        try:
            self.rows.insert_one({"_id": "head", "snapshot": identity, "generation": 0})
        except DuplicateKeyError:
            self.pin()

    def _node(self, key):
        node = self.rows.find_one({"_id": key})
        checked(node and node.pop("_id") == key and checksum(node) == key, "CATALOG_CORRUPT")
        return node

    def pin(self):
        head = self.rows.find_one({"_id": "head"})
        checked(head, "CATALOG_UNAVAILABLE")
        node = self._node(head["snapshot"])
        checked(node["generation"] == head["generation"], "CATALOG_GENERATION")
        for route in (node.get("routes") or {}).values():
            if isinstance(route, dict) and "approval_id" in route:
                checked(route["approval_id"] == approval_fingerprint(route), "APPROVAL_IDENTITY_MISMATCH")
        return head["snapshot"], node

    def change(self, *, action, law, release, expected_generation, operation, approval_id=None):
        checked(self.approved_release is not None and action in ("publish","rollback"), "PUBLISHER_REQUIRED")
        checked(isinstance(operation,str) and 0 < len(operation) <= 128
                and type(expected_generation) is int and expected_generation >= 0, "INVALID_INTENT")
        intent = dict(action=action, law=law, release=release, expected_generation=expected_generation,
                      operation=operation)
        if approval_id is not None:
            intent["approval_id"] = approval_id
        self._immutable("op:"+operation, intent)
        head, parent = self.pin()
        already = self._committed(head, operation)
        if already:
            return already
        checked(parent["generation"] == expected_generation, "STALE_GENERATION")
        # Verified release identity and sequence come from the verifier/operator, never the request.
        route = _lookup_approval(self.approved_release, release, approval_id)
        checked(route and route["law"] == law and route["release"] == release
                and route["environment"] == "LOCAL_TEST" and route["state"] == "VERIFIED_CANDIDATE",
                "RELEASE_NOT_APPROVED")
        if "approval_id" in route:
            checked(route["approval_id"] == approval_fingerprint(route), "APPROVAL_IDENTITY_MISMATCH")
        if approval_id is not None:
            checked(route.get("approval_id") == approval_id, "APPROVAL_IDENTITY_MISMATCH")
        watermark = parent["high_water"].get(law, 0)
        if action == "publish":
            checked(type(route["sequence"]) is int and route["sequence"] > watermark, "STALE_IMPORT")
        else:
            previous = self._previous(parent, law)
            checked(previous is not None and route == previous, "ROLLBACK_NOT_PREVIOUS")
        node = deepcopy(parent)
        node.update(parent=head, generation=expected_generation+1, operation=operation)
        node["routes"][law] = route
        node["high_water"][law] = max(watermark, route["sequence"])
        key = checksum(node)
        self._immutable(key, node)
        result = self.rows.update_one({"_id":"head","snapshot":head,"generation":expected_generation},
                                      {"$set":{"snapshot":key,"generation":node["generation"]}})
        if result.acknowledged and result.matched_count == 1:
            return key
        replay = self._committed(self.pin()[0], operation)
        checked(replay, "STALE_GENERATION")
        return replay

    def _previous(self, node, law):
        active = node["routes"].get(law)
        while node["parent"]:
            node = self._node(node["parent"])
            prior = node["routes"].get(law)
            if prior != active:
                return prior
        return None

    def _committed(self, head, operation):
        while head:
            node = self._node(head)
            if node["operation"] == operation:
                return head
            head = node["parent"]
        return None
