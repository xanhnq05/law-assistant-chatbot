"""Neo4j portion of the trusted release-verifier peer access.

Mirrors `mongo_reader.py`: the adapter is read-only by construction, it self-attests
through PROVIDER introspection, and it REFUSES a credential that is not provably
read-only.

Two independent facts are required before this adapter can attest:

1. **The grant set.** `SHOW USERS YIELD user, roles, privileges` is the provider's own
   answer about the effective grants of a principal. The reader must hold exactly the
   read-only privilege set and no write privilege.

2. **Enforcement.** Effective grants are worthless if the server does not enforce
   them. Measured on Neo4j 5.26 **Community**: the fine-grained `GRANT`/`DENY`
   statements are rejected outright (`Unsupported administration command`), and a
   principal holding NO write privilege can still write. A Community container
   therefore CANNOT enforce a read-only identity, and this adapter refuses to attest
   unless the deployment declares `enforcement="ENFORCED"`.

One target == one `(provider, authority)` domain == one reader identity. A target may
cover the serving database as well, when the same deployment hosts both and the
reader may read the serving database's identity.

The adapter never returns a writer credential in a receipt.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
import json
from uuid import uuid4

from app.rag.revision_preview_identity import PreviewError, digest, require
from release_verifier_access import ReaderIdentity, Resource

READ_PRIVILEGES = frozenset({"MATCH", "READ", "TRAVERSE", "SHOW"})
WRITE_PRIVILEGES = frozenset({
    "CREATE", "DELETE", "MERGE", "SET", "REMOVE", "ALTER", "RENAME", "WRITE",
    "CREATE INDEX", "CREATE CONSTRAINT", "DROP INDEX", "DROP CONSTRAINT",
    "COMMANDS ALL", "ALL",
})


@dataclass(frozen=True)
class Neo4jTarget:
    """Operator-approved route and principal, separate from the secret and candidate."""

    host: str
    port: int
    database: str
    authority: str
    username: str
    credential_id: str
    writer_principals: frozenset[str]
    # The serving database of the same deployment, when the reader may read its
    # identity. `None` means the serving database lives in another deployment and
    # therefore needs its own reader.
    serving_database: str | None = None
    # Declared by the operator for the deployment this reader talks to. "ENFORCED"
    # means the server rejects writes from a principal without write privileges.
    enforcement: str = "ENFORCED"

    @property
    def resource(self) -> Resource:
        return Resource("neo4j", self.authority, self.database)

    @property
    def serving_resource(self) -> Resource | None:
        if not self.serving_database:
            return None
        return Resource("neo4j", self.authority, self.serving_database)

    @property
    def principal(self) -> str:
        return self.username


def _privilege_names(entries) -> frozenset[str]:
    names = set()
    for entry in entries or []:
        name = entry.get("grantedPrivilege") if isinstance(entry, dict) else None
        if name:
            names.add(str(name).upper())
    return frozenset(names)


def _secret(secret_file, target) -> str:
    try:
        with secret_file.open("rb") as stream:
            data = stream.read(8193)
        require(len(data) <= 8192, "NEO4J_READER_CREDENTIALS_UNAVAILABLE")
        payload = json.loads(data)
        entry = payload["neo4j_reader"]
        username, password = entry["username"], entry["password"]
        require(set(entry) == {"username", "password"} and username == target.username
                and isinstance(password, str) and bool(password),
                "NEO4J_READER_CREDENTIALS_UNAVAILABLE")
        return password
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        raise PreviewError("NEO4J_READER_CREDENTIALS_UNAVAILABLE") from None


@contextmanager
def _operation():
    try:
        yield
    except PreviewError:
        raise
    except Exception as exc:
        code = str(getattr(exc, "code", "") or "")
        if "Forbidden" in code or "Unauthorized" in type(exc).__name__:
            raise PreviewError("NEO4J_ACCESS_UNVERIFIED") from None
        raise PreviewError("NEO4J_READ_UNAVAILABLE") from None


class GraphHandle:
    """Read-only handle on one Neo4j deployment.

    The handle doubles as the `driver` the release contract consumes: it exposes
    `session(database=..., default_access_mode="READ")`.
    """

    def __init__(self, driver, target):
        self._driver = driver
        self._target = target
        self._session = uuid4().hex
        self._database_id = None

    # -- provider introspection -------------------------------------------
    def _show_users(self):
        with _operation():
            with self._driver.session(database="system", default_access_mode="READ") as session:
                return session.run("SHOW USERS YIELD user, roles, privileges "
                                   "RETURN user, roles, privileges").data()

    def _show_roles(self):
        with _operation():
            with self._driver.session(database="system", default_access_mode="READ") as session:
                return session.run("SHOW ROLES YIELD role, privileges "
                                   "RETURN role, privileges").data()

    def _read_database_id(self, database):
        with _operation():
            with self._driver.session(database=database, default_access_mode="READ") as session:
                value = session.run("CALL db.info() YIELD id RETURN id").single(strict=True)["id"]
        require(isinstance(value, str) and value.strip(), "NEO4J_DATABASE_ID_UNKNOWN")
        return value

    # -- attestation -------------------------------------------------------
    def attest(self):
        target = self._target
        require(target.principal not in target.writer_principals, "NEO4J_ACCESS_UNVERIFIED")
        require(target.enforcement == "ENFORCED", "NEO4J_ACCESS_UNVERIFIED")

        users = self._show_users()
        mine = [row for row in users if row.get("user") == target.username]
        require(len(mine) == 1, "NEO4J_ACCESS_UNVERIFIED")
        row = mine[0]
        roles = frozenset(row.get("roles") or [])
        require(not roles, "NEO4J_ACCESS_UNVERIFIED")

        effective = _privilege_names(row.get("privileges"))
        if roles:
            effective = effective | _privilege_names(
                [p for r in self._show_roles() if r.get("role") in roles
                 for p in (r.get("privileges") or [])])
        require(bool(effective), "NEO4J_ACCESS_UNVERIFIED")
        require(not (effective & WRITE_PRIVILEGES), "NEO4J_ACCESS_UNVERIFIED")
        require(effective <= READ_PRIVILEGES, "NEO4J_ACCESS_UNVERIFIED")

        database_id = self._read_database_id(target.database)
        if self._database_id is not None:
            require(self._database_id == database_id, "READ_SESSION_CHANGED")
        self._database_id = database_id

        grants = {
            (target.resource, "read", ""),
            (target.resource, "database_id", ""),
        }
        references = [database_id]
        if target.serving_database:
            serving_id = self._read_database_id(target.serving_database)
            references.append(serving_id)
            grants.add((target.serving_resource, "database_id", ""))

        identity = ReaderIdentity("neo4j", target.authority, target.principal,
                                  target.credential_id, self._session)
        writers = frozenset(("neo4j", target.authority, subject)
                            for subject in target.writer_principals)
        reference = digest(references + [self._session, target.resource.name, "read"])
        return identity, frozenset(grants), writers, reference

    # -- reads -------------------------------------------------------------
    def session(self, **kwargs):
        """A READ-mode session. The release contract pins the database itself."""
        return self._driver.session(default_access_mode="READ", **kwargs)

    def database_id(self):
        return self._database_id


@contextmanager
def open_graph(secret_file, pin, target, allow_network, driver_factory):
    """Open the Neo4j reader handle, pinned to the reservation scope."""
    require(target.database and target.authority and target.username
            and target.credential_id, "READ_RESOURCE_MISMATCH")
    require(pin.scope.graph == target.resource, "READ_RESOURCE_MISMATCH")
    if target.serving_resource is not None:
        require(pin.scope.serving_graph == target.serving_resource, "READ_RESOURCE_MISMATCH")
    require(isinstance(target.host, str) and target.host and type(target.port) is int
            and 1 <= target.port <= 65535 and target.writer_principals
            and all(target.writer_principals), "NEO4J_ACCESS_UNVERIFIED")
    require(allow_network is True, "NEO4J_NETWORK_DISABLED")
    require(target.principal not in target.writer_principals, "NEO4J_ACCESS_UNVERIFIED")

    password = _secret(secret_file, target)
    driver = driver_factory(target, password)
    try:
        handle = GraphHandle(driver, target)
        handle.attest()
        yield handle
    finally:
        try:
            driver.close()
        except Exception:
            pass
