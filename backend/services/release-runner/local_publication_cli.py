"""Isolated G4I operator CLI. Mount verifier output read-only at /approved and a local secret at /run/catalog_operator."""
import argparse
import json
from pathlib import Path
import re
from uuid import UUID

from pymongo import MongoClient

from local_catalog import CatalogError, LocalCatalog, approval_fingerprint, checksum


def read_approval(release, approval_id=None):
    """Resolve a release + optional approval identifier in the operator-mounted verifier output."""
    if not re.fullmatch("[0-9a-f]{64}", release):
        return None
    folder = Path("/approved")
    if approval_id is not None:
        if not re.fullmatch("[0-9a-f]{64}", approval_id):
            return None
        path = folder / f"{release}.{approval_id}.approved"
        if not path.is_file():
            fallback = folder / (release + ".approved")
            path = fallback if fallback.is_file() else path
    else:
        path = folder / (release + ".approved")
    if not path.is_file():
        return None
    route = json.loads(path.read_bytes())
    if "approval_id" in route and route["approval_id"] != approval_fingerprint(route):
        raise CatalogError("APPROVAL_IDENTITY_MISMATCH")
    if approval_id is not None and route.get("approval_id") != approval_id:
        raise CatalogError("APPROVAL_IDENTITY_MISMATCH")
    revision = str(UUID(route["revision"]))
    verdict = json.loads((folder / (revision + ".result")).read_bytes())
    signature = verdict.pop("checksum_sha256")
    if (checksum(verdict) != signature or signature != route["verification_sha256"]
            or verdict["status"] != "PASS" or verdict["candidate_state"] != "VERIFIED_CANDIDATE"
            or verdict["release_id"] != release or route["release"] != release
            or verdict["evidence"]["final_revision"] != route["revision_sha256"]
            or verdict["evidence"]["staging_readback"]["document_sha256"] != route["document_sha256"]):
        raise CatalogError("LOCAL_VERIFIER_OUTPUT_MISMATCH")
    return route


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["bootstrap","publish","rollback"])
    parser.add_argument("--law")
    parser.add_argument("--release")
    parser.add_argument("--approval-id")
    parser.add_argument("--generation", type=int)
    parser.add_argument("--operation")
    args = parser.parse_args()
    if args.action != "bootstrap" and not (args.law and args.release and args.operation and args.generation is not None):
        parser.error("law, release, generation and operation are required")
    with MongoClient("codex-g4i-mongo",27017,username="catalog_operator",
                     password=Path("/run/catalog_operator").read_text(),authSource="g4i_isolated",
                     directConnection=True,serverSelectionTimeoutMS=4000) as client:
        catalog = LocalCatalog(client.g4i_isolated,read_approval)
        if args.action == "bootstrap":
            catalog.bootstrap()
            result = catalog.pin()[0]
        else:
            result = catalog.change(action=args.action,law=args.law,release=args.release,
                                    expected_generation=args.generation,operation=args.operation,
                                    approval_id=args.approval_id)
        print(json.dumps({"snapshot":result,"trust_domain":"LOCAL_TEST"}))


if __name__ == "__main__":
    main()
