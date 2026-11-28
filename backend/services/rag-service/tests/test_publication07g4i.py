"""Publication invariants that do not require a running staging stack."""
from copy import deepcopy
from importlib.util import spec_from_file_location, module_from_spec
from pathlib import Path
from types import SimpleNamespace as NS

import pytest
from pymongo.errors import DuplicateKeyError

from app.rag.provenance import revision_artifact, attest_citations
from app.rag.publication_reader import PublicationReader
from app.rag.revision_preview_identity import digest

spec = spec_from_file_location("local_catalog",Path(__file__).resolve().parents[2]/"release-runner"/"local_catalog.py")
module = module_from_spec(spec)
spec.loader.exec_module(module)


class Rows:
    def __init__(self):
        self.data = {}

    def with_options(self, **options):
        return self

    def insert_one(self, row):
        if row["_id"] in self.data:
            raise DuplicateKeyError("exists")
        self.data[row["_id"]] = deepcopy(row)

    def find_one(self, predicate):
        return deepcopy(self.data.get(predicate["_id"]))

    def update_one(self, predicate, change):
        row = self.data[predicate["_id"]]
        expected = all(row[k] == v for k,v in predicate.items())
        if expected:
            row.update(change["$set"])
        return NS(acknowledged=True,matched_count=int(expected))


@pytest.fixture
def catalog():
    def approval(release):
        if release not in ("first","second"):
            return None
        return dict(law="example",release=release,sequence=1 if release=="first" else 2,
                    state="VERIFIED_CANDIDATE",environment="LOCAL_TEST",number="375/2020/NĐ-CP",type="Nghị định")
    db = NS(name="g4i_isolated",client=NS(address=("127.0.0.1",27017)),catalog=Rows())
    store = module.LocalCatalog(db, approval)
    store.bootstrap()
    return store


def change(store,release,generation,operation,action="publish"):
    return store.change(action=action,law="example",release=release,expected_generation=generation,operation=operation)


def test_failed_release_preserves_head(catalog):
    before = catalog.pin()
    with pytest.raises(module.CatalogError,match="RELEASE_NOT_APPROVED"):
        change(catalog,"pending",0,"failed")
    assert catalog.pin()==before


def test_idempotency_and_input_conflict(catalog):
    original=change(catalog,"first",0,"p1")
    change(catalog,"second",1,"p2")
    assert change(catalog,"first",0,"p1")==original
    with pytest.raises(module.CatalogError,match="IMMUTABLE_CONFLICT"):
        change(catalog,"second",0,"p1")


def test_stale_cas_and_rollback_high_water(catalog):
    change(catalog,"first",0,"p1")
    with pytest.raises(module.CatalogError,match="STALE_GENERATION"):
        change(catalog,"second",0,"loser")
    change(catalog,"second",1,"p2")
    change(catalog,"first",2,"undo","rollback")
    assert catalog.pin()[1]["high_water"]=={"example":2}
    with pytest.raises(module.CatalogError,match="STALE_IMPORT"):
        change(catalog,"second",3,"stale-import")


def test_request_pin_survives_publish(catalog):
    reader=PublicationReader(catalog,None)
    change(catalog,"first",0,"p1")
    request=reader.pin()
    change(catalog,"second",1,"p2")
    assert request.routes["example"]["release"]=="first"
    assert reader.pin().routes["example"]["release"]=="second"


def test_corrupt_snapshot_refused(catalog):
    key=change(catalog,"first",0,"p1")
    catalog.rows.data[key]["routes"]["example"]["sequence"]=99
    with pytest.raises(module.CatalogError,match="CATALOG_CORRUPT"):
        catalog.pin()


def test_local_database_only():
    with pytest.raises(module.CatalogError,match="LOCAL_TARGET_REQUIRED"):
        module.LocalCatalog(NS(name="serving"))


def test_reconstructed_hash_required():
    doc={"document":{"id":"example"},"chapters":[]}
    with pytest.raises(ValueError,match="MISMATCH"):
        revision_artifact(doc,{"law":"example","document_sha256":"0"*64})


def test_unbound_source_fails_closed():
    doc={"document":{"id":"example"},"chapters":[]}
    route={"law":"example","revision":"authorized","document_sha256":digest(doc),"structured":{"key":"pinned"}}
    index=revision_artifact(doc,route)
    ev=NS(metadata={},stable_id=NS(document_id="example",chapter_id=None,article_id=None,clause_id=None,point_id=None))
    attest_citations([ev],None,revisions={"example":index})
    assert ev.metadata["artifact_verification"]["status"]=="MISMATCH"
