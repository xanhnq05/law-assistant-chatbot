"""Mongo portion of the trusted release-verifier bootstrap."""
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
import json
import re
from uuid import UUID, uuid4

from pymongo import MongoClient, ReadPreference
from pymongo.collation import Collation
from pymongo.errors import OperationFailure, PyMongoError
from pymongo.read_concern import ReadConcern

from app.rag.revision_preview_identity import PreviewError, digest, require
from release_verifier import ReleaseVerifier
from release_verifier_access import AccessFactory, Binding, GrantEvidence, ReadHandles, ReaderIdentity, Resource

COLLECTION = "document_revisions"
RECEIPT_FIELDS = frozenset({"writer_plan", "writer_attempt", "embedding_binding_sha256",
                            "embedding_binding", "graph_units_verified", "vectors_verified"})
MAJORITY = ReadConcern("majority")
PRIMARY = ReadPreference.PRIMARY
TIMEOUT_MS = 5000


@dataclass(frozen=True)
class MongoTarget:
    """Approved route and principal from operator config, separate from the secret and candidate."""
    host: str
    port: int
    replica_set: str
    auth_database: str
    database: str
    authority: str
    username: str
    credential_id: str
    writer_principals: frozenset[str]

    @property
    def resource(self):
        return Resource("mongo", self.authority, f"{self.database}/{COLLECTION}")

    @property
    def principal(self):
        return f"{self.auth_database}:{self.username}"


def _credentials(secret_file, target):
    try:
        with secret_file.open("rb") as stream:
            data = stream.read(8193)
        require(len(data) <= 8192, "MONGO_READER_CREDENTIALS_UNAVAILABLE")
        payload = json.loads(data)
        entry = payload["mongo_reader"]
        username, password = entry["username"], entry["password"]
        require(set(entry) == {"username", "password"} and username == target.username
                and isinstance(password, str) and bool(password), "MONGO_READER_CREDENTIALS_UNAVAILABLE")
        return username, password
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        raise PreviewError("MONGO_READER_CREDENTIALS_UNAVAILABLE") from None


@contextmanager
def _operation():
    try:
        yield
    except (PyMongoError, TimeoutError) as exc:
        code = "MONGO_READ_TIMEOUT" if isinstance(exc, TimeoutError) or exc.timeout else "MONGO_READ_UNAVAILABLE"
        raise PreviewError(code) from None


class _RevisionReader:
    """Only the two exact selectors used by G3X/preview are exposed."""

    def __init__(self, client, pin, target):
        self._client = client
        self._target = target
        self._selector = dict(_id=pin.revision_id, law_id=pin.law_id, doc_id=pin.law_id, user_id=pin.owner_id,
                              state="STAGED", writer_state="INDEX_STAGED", writer_step="complete")
        self._collection = client.get_database(target.database).get_collection(
            COLLECTION, read_preference=PRIMARY, read_concern=MAJORITY)
        require(self._collection.full_name == f"{target.database}.{COLLECTION}", "READ_RESOURCE_MISMATCH")
        self._session = uuid4().hex
        self._server = None

    def _primary(self):
        hello = self._client.admin.command({"hello": 1}, read_preference=PRIMARY)
        topology = hello.get("topologyVersion") if isinstance(hello, dict) else None
        process = topology.get("processId") if isinstance(topology, dict) else None
        require(process and hello.get("isWritablePrimary") is True
                and hello.get("setName") == self._target.replica_set, "MONGO_PRIMARY_UNVERIFIED")
        require(self._server is None or process == self._server, "READ_SESSION_CHANGED")
        self._server = process

    def attest(self):
        target = self._target
        with _operation():
            self._primary()
            try:
                response = self._client.admin.command({"connectionStatus": 1, "showPrivileges": True},
                                                      read_preference=PRIMARY)
            except OperationFailure as exc:
                if exc.timeout:
                    raise
                raise PreviewError("MONGO_ACCESS_UNVERIFIED") from None
        auth = response.get("authInfo") if isinstance(response, dict) else None
        require(isinstance(auth, dict)
                and auth.get("authenticatedUsers") == [{"user": target.username, "db": target.auth_database}],
                "MONGO_ACCESS_UNVERIFIED")
        require(target.principal not in target.writer_principals
                and auth.get("authenticatedUserPrivileges") == [
                    {"resource": {"db": target.database, "collection": COLLECTION}, "actions": ["find"]}
                ], "MONGO_ACCESS_UNVERIFIED")
        identity = ReaderIdentity("mongo", target.authority, target.principal, target.credential_id, self._session)
        grant = (target.resource, "find", "")
        writers = frozenset(("mongo", target.authority, subject) for subject in target.writer_principals)
        reference = digest([str(self._server), self._session, target.resource.name, "find"])
        return identity, grant, writers, reference

    def with_options(self, *, read_concern, read_preference):
        require(read_concern == MAJORITY and read_preference == PRIMARY, "READ_RESOURCE_MISMATCH")
        return self

    def find_one(self, selector):
        keys = self._selector.keys()
        require(isinstance(selector, dict) and selector.keys() in (keys, keys | RECEIPT_FIELDS)
                and all(selector.get(k) == v for k, v in self._selector.items()), "MONGO_SELECTOR_MISMATCH")
        # Make every comparison literal, including the writer's embedded receipt.
        query = {key: {"$eq": value} for key, value in selector.items()}
        self.attest()
        with _operation():
            row = self._collection.find_one(query, max_time_ms=TIMEOUT_MS, collation=Collation("simple"))
        self.attest()
        require(row is None or (isinstance(row, dict) and all(row.get(k) == v for k, v in selector.items())),
                "MONGO_RECORD_MISMATCH")
        return row


@contextmanager
def _open_mongo(secret_file, pin, target, allow_network):
    require(pin.scope.revisions == target.resource and target.database and target.auth_database
            and target.authority and target.username and target.credential_id, "READ_RESOURCE_MISMATCH")
    require(str(UUID(pin.revision_id)) == pin.revision_id and all(
        isinstance(v, str) and v for v in (pin.owner_id, pin.law_id)), "MONGO_SELECTOR_MISMATCH")
    # Only operator-approved single TLS replica-set endpoints are supported.
    require(re.fullmatch(r"[A-Za-z0-9.-]+", target.host) and type(target.port) is int and 1 <= target.port <= 65535
            and target.replica_set and target.writer_principals and all(target.writer_principals),
            "MONGO_ACCESS_UNVERIFIED")
    require(allow_network is True, "MONGO_NETWORK_DISABLED")
    require(target.principal not in target.writer_principals, "MONGO_ACCESS_UNVERIFIED")
    username, password = _credentials(secret_file, target)
    with _operation():
        client = MongoClient(host=target.host, port=target.port, username=username, password=password,
                             authSource=target.auth_database, authMechanism="SCRAM-SHA-256", tls=True,
                             replicaSet=target.replica_set, directConnection=True, connect=False, maxPoolSize=1,
                             readPreference="primary", retryReads=False, retryWrites=False,
                             connectTimeoutMS=TIMEOUT_MS, socketTimeoutMS=TIMEOUT_MS,
                             serverSelectionTimeoutMS=TIMEOUT_MS, timeoutMS=TIMEOUT_MS)
    try:
        reader = _RevisionReader(client, pin, target)
        reader.attest()
        yield reader
    finally:
        with _operation():
            client.close()


@dataclass(frozen=True)
class _CombinedHandles(ReadHandles):
    peer_handles: ReadHandles


def mongo_bootstrap(*, target, reservation_source, peer_access, allow_network=False):
    """Operator-only composition. Peer adapters supply graph, vector, and original reads."""
    def bootstrap(secret_file):
        require(isinstance(peer_access, AccessFactory), "READ_ONLY_ACCESS_UNVERIFIED")

        @contextmanager
        def open_pinned(pin):
            with ExitStack() as stack:
                mongo = stack.enter_context(_open_mongo(secret_file, pin, target, allow_network))
                peers = stack.enter_context(peer_access.open_for(pin))
                require(isinstance(peers, ReadHandles) and peers.collection is None, "READ_ONLY_ACCESS_UNVERIFIED")
                yield _CombinedHandles(mongo, peers.driver, peers.pc, peers.read_original, peers)

        def observe(handles):
            peer = peer_access.observe(handles.peer_handles)
            require(isinstance(peer, Binding) and all(r.provider != "mongo" for r in peer.readers),
                    "READ_ONLY_ACCESS_UNVERIFIED")
            identity, _, _, _ = handles.collection.attest()
            return Binding(peer.scope, (*peer.readers, identity))

        def review(handles):
            peer = peer_access.review(handles.peer_handles)
            require(isinstance(peer, GrantEvidence) and peer.binding == peer_access.observe(handles.peer_handles)
                    and all(r.provider != "mongo" for r in peer.binding.readers)
                    and all(resource.provider != "mongo" for resource, _, _ in peer.grants)
                    and all(provider != "mongo" for provider, _, _ in peer.writers), "READ_ONLY_ACCESS_UNVERIFIED")
            identity, grant, writers, reference = handles.collection.attest()
            # `grant` is the collection's own (resource, method, namespace) triple.
            # Add it to the peer grants so the composed evidence covers the whole
            # scope: the peers cover graph/vector/storage, Mongo covers revisions.
            return GrantEvidence(Binding(peer.binding.scope, (*peer.binding.readers, identity)),
                                 peer.grants | {grant}, peer.writers | writers, peer.method,
                                 digest([peer.reference, reference]))

        return ReleaseVerifier(reservation_source, AccessFactory(None, observe, review, open_pinned_handles=open_pinned))
    return bootstrap
