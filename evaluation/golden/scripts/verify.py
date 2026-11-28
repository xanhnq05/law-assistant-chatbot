"""Offline integrity check for the official frozen Golden Dataset v1.

Standard library only. Runs from project root, any arbitrary working directory,
or a clean checkout without codex_reports/ and without hardcoded absolute paths.
"""
import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import Path
from zipfile import ZipFile

ART = "codex_reports/artifacts/"
DATASET = ART + "07K3_60_CASES_v2.json"
REVIEWER_PACK = "codex_reports/07K3_REVIEW_13_CASES_v2.md"
SOURCE_EVIDENCE = ART + "07K3_SOURCE_EVIDENCE.json"
CHANGELOG = ART + "07K3_LABEL_CHANGELOG.json"
LEDGER = ART + "07K4_HUMAN_REVIEW_LEDGER.json"
FREEZE = ART + "07K4_GOLDEN_13_FREEZE.json"
REPORT = "codex_reports/07K4_REVIEW_STATUS.md"
DECISION_REFS = [CHANGELOG, REVIEWER_PACK]
POLICY_REFS = [ART + "06_EVAL_USAGE.md", "codex_reports/07H1_GOLDEN_REVIEW_PACK.md"]
PINS = {
    DATASET: "1c17767dfa267911c69c22cb82866da8e7d0b7ffb5773498d585d83ea900b7ce",
    REVIEWER_PACK: "73206086d7cee92b0d9ce080f250a8e64d07b9d74bea8577ced099e42b51358b",
    SOURCE_EVIDENCE: "6b9c9f8b95e6f13f00361f61f3d1e52769a9a5608cc45e3c9490b244fe7901a3",
    CHANGELOG: "f3096b31b7d0192256fdc0ec081a94f0349760576a5918e8b9ee9b32e41bf110",
    POLICY_REFS[0]: "f14b80077f124f9259d29788936a3225727e4741191cb728d5e3285bb907f248",
    POLICY_REFS[1]: "a886a828bfb7e279946443e2fc908637fa2ecd6218586cb34ef587f7cf89dfa7",
}
EXPECTED_CASE_IDS = [
    "07A-23",
    "07A-24",
    "07A-25",
    "07H-L1-02",
    "07H-L1-06",
    "07H-L2-02",
    "07H-L3-02",
    "07H-L3-04",
    "07H-L4-01",
    "07H-L4-02",
    "07H-L5-02",
    "07H-L6-01",
    "07H-L6-02",
]
GOLDEN_V1_DIR = Path(__file__).resolve().parents[1] / "v1"
ROOT = Path(__file__).resolve().parents[3]
REVISED_CASE = "07H-L1-06"
TEXT_ONLY = {"07A-23", "07A-24", "07A-25"}
OPEN_ADJUDICATION = {"07H-L3-04", "07H-L5-02"}
BLOCKED_BY_APPROVAL = "HUMAN_APPROVAL_PENDING"


def digest(data: bytes) -> str:
    return sha256(data).hexdigest()


def value_hash(value) -> str:
    return digest(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8"))


def pointer(value, path: str):
    for part in path.strip("/").split("/"):
        value = value[int(part)] if isinstance(value, list) else value[part]
    return value


def scope_for(case):
    cid = case["case_id"]
    if cid in TEXT_ONLY:
        return "SOURCE_TEXT_ONLY", []
    if cid == REVISED_CASE:
        return "CONDITIONAL_CLARIFICATION", ["APPLICATION_FACTS_MISSING"]
    if cid in OPEN_ADJUDICATION:
        return "ADJUDICATION_REQUIRED", ["OPEN_LEGAL_OR_CORPUS_DEPENDENCY"]
    return "APPLICATION_UNVERIFIED", ["AS_OF_AND_DEPENDENCIES_UNVERIFIED"]


def validate(read):
    for path, sha in PINS.items():
        assert digest(read(path)) == sha, path

    def load(path):
        return json.loads(read(path))

    dataset = load(DATASET)
    ledger = load(LEDGER)
    freeze = load(FREEZE)
    evidence = load(SOURCE_EVIDENCE)
    assert dataset["benchmark_version"] == ledger["frozen_label_version"] == freeze["label_version"] == "07K3-v2.1"
    assert ledger["ledger_version"] == "07K4-human-review-v1"
    assert freeze["freeze_version"] == ledger["freeze_version"] == "07K4-golden-13-v1"
    assert ledger["inputs_sha256"] == PINS and freeze["upstream_dataset"] == {"file": DATASET, "sha256": PINS[DATASET]}
    assert freeze["review_ledger"] == {"file": LEDGER, "sha256": digest(read(LEDGER))}
    assert ledger["approval_policy"]["references"] == POLICY_REFS

    case_map = {c["case_id"]: c for c in dataset["cases"]}
    order = dataset["review_case_ids"]
    assert order == EXPECTED_CASE_IDS, f"Case IDs mismatch: {order}"
    assert len(case_map) == len(dataset["cases"]) == 60 and len(set(order)) == len(order) == 13
    remaining = [cid for cid in case_map if cid not in order]
    assert len(remaining) == 47
    assert ledger["unreviewed"] == {"case_ids": remaining, "status": "NOT_REVIEWED"}
    assert all(c["label_status"] == c["human_review_status"] == "pending_human_review" for c in case_map.values())
    assert [x["case_id"] for x in ledger["reviews"]] == order
    assert freeze["case_ids"] == order and freeze["cases"] == [case_map[cid] for cid in order]
    assert freeze["cases_sha256"] == value_hash(freeze["cases"])
    assert freeze["case_sha256"] == {cid: value_hash(case_map[cid]) for cid in order}
    assert freeze["corpus"] == evidence["corpus"] == dataset["corpus"]
    assert freeze["runtime_input_fields"] == ["query", "history"] and freeze["fixture_date_injected"] is False
    assert freeze["intended_use"] == "FIXED_DIAGNOSTIC_COMPARISON"
    assert freeze["official_legal_accuracy_case_ids"] == []
    assert freeze["official_gold_case_ids"] == []
    assert dataset["verified_human_labels"] == ledger["counts"]["human_verified"] == 0

    historic = load(CHANGELOG)["final_l1_06_07K3_2"]
    feedback = historic["review_feedback"]
    assert historic["after_dataset_sha256"] == PINS[DATASET]
    assert feedback["accepted_content_case_ids"] == [cid for cid in order if cid != REVISED_CASE]
    assert feedback["revision_requested_case_id"] == REVISED_CASE
    assert feedback["reviewer_identity"] is None and feedback["signed_at"] is None
    sources = {}
    for doc in evidence["corpus"].values():
        raw = read(doc["reference_file"])
        obj = json.loads(raw)
        assert digest(raw) == doc["raw_json_sha256"]
        assert value_hash(obj) == doc["source_json_sha256"]
        assert obj["document"]["id"] == doc["document_id"]
        sources[doc["document_id"]] = obj
    verified_refs = set()
    for entry in ledger["reviews"]:
        cid = entry["case_id"]
        case = case_map[cid]
        assert entry["formal_approval"] == {
            "status": "pending_human_review", "reviewer_identity": None, "signed_at": None, "signature": None,
        }
        expected_decision = "REVISE" if cid == REVISED_CASE else "ACCEPT"
        assert entry["content_feedback"]["decision"] == expected_decision
        assert entry["content_feedback"]["applies_to_version"] == historic["before_version"]
        assert entry["content_feedback"]["source_refs"] == DECISION_REFS
        assert entry["content_feedback"]["human_field_level_signoff"] is False
        if cid == REVISED_CASE:
            assert entry["revision"] == {
                "version": historic["after_version"], "technical_verification": "VERIFIED_OFFLINE",
                "chatgpt_acceptance_reported_by_user": True, "human_acceptance_of_revision": None,
                "source_refs": DECISION_REFS,
            }
        else:
            assert entry["revision"] is None
        assert entry["frozen_case_sha256"] == freeze["case_sha256"][cid]
        passages = case["exact_required_passages"] + case["optional_supporting_passages"]
        assert entry["source_evidence"]["status"] == "SNAPSHOT_TEXT_VERIFIED"
        assert entry["source_evidence"]["refs"] == [p["evidence_ref"] for p in passages]
        assert entry["source_evidence"]["document_ids"] == case["expected_source_documents"]
        for p in passages:
            ref = p["evidence_ref"]
            assert evidence["evidence"][ref] == p
            prov = p["citation_provenance"]
            doc = next(d for d in freeze["corpus"].values() if d["document_id"] == prov["document_id"])
            assert all(prov[k] == doc[k] for k in ("raw_json_sha256", "source_json_sha256", "source_version", "reference_file"))
            src = sources[prov["document_id"]]
            assert pointer(src, prov["json_pointer"]) == p["text"] and digest(p["text"].encode("utf-8")) == p["content_sha256"]
            assert pointer(src, prov["json_pointer"].rsplit("/", 1)[0])["id"] == p["provision_id"]
            verified_refs.add(ref)
        scope, extra = scope_for(case)
        assert entry["legal_accuracy_gate"] == {
            "eligible": False, "scope": scope, "blockers": [BLOCKED_BY_APPROVAL, *extra],
        }
        assert entry["legal_limitations"] == {k: case[k] for k in (
            "missing_facts", "corpus_dependencies", "corpus_limitations", "review_notes", "temporal_applicability", "adjudication_status")}
    scope_counts = dict(Counter(e["legal_accuracy_gate"]["scope"] for e in ledger["reviews"]))
    assert ledger["counts"] == {
        "total_candidates": 60, "frozen": 13, "content_accepted": 12, "revision_requested": 1,
        "unreviewed": 47, "human_verified": 0, "official_legal_accuracy_eligible": 0,
        "frozen_with_verified_snapshot_text": 13, "evaluation_scope": scope_counts,
    }
    return len(verified_refs)


def verify_zip_archive(zip_path: Path) -> tuple[int, dict[str, bytes]]:
    with ZipFile(zip_path) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        pinned = json.loads(archive.read("SHA256.json"))
        assert len(names) == len(set(names)) and set(names) == {"SHA256.json", *pinned}
        for name, expected in pinned.items():
            assert digest(archive.read(name)) == expected, name
        verified_refs = validate(archive.read)
        canonical_blobs = {
            "07K4_GOLDEN_13_FREEZE.json": archive.read(FREEZE),
            "07K4_HUMAN_REVIEW_LEDGER.json": archive.read(LEDGER),
            "07K4_REVIEW_STATUS.md": archive.read(REPORT),
        }
        return verified_refs, canonical_blobs


def verify_v1_directory(v1_dir: Path) -> int:
    zip_path = v1_dir / "07K4_REVIEW_EVIDENCE.zip"
    assert zip_path.is_file(), f"Missing evidence archive: {zip_path}"
    verified_refs, canonical_blobs = verify_zip_archive(zip_path)

    # Confirm every standalone frozen file in v1/ matches the archive byte-for-byte
    for filename, expected_bytes in canonical_blobs.items():
        local_file = v1_dir / filename
        assert local_file.is_file(), f"Missing frozen file: {local_file}"
        actual_bytes = local_file.read_bytes()
        assert actual_bytes == expected_bytes, f"Byte mismatch for {filename}"

    # Verify manifest.json and SHA256SUMS.txt
    manifest_path = v1_dir / "manifest.json"
    assert manifest_path.is_file(), f"Missing manifest: {manifest_path}"
    manifest = json.loads(manifest_path.read_bytes())
    assert manifest["dataset_id"] == "07K4-golden-13-v1"
    assert manifest["label_version"] == "07K3-v2.1"
    assert manifest["case_ids"] == EXPECTED_CASE_IDS
    assert manifest["case_count"] == 13
    assert manifest["human_verified_count"] == 0
    for entry in manifest["files"]:
        fp = v1_dir / entry["filename"]
        assert fp.is_file(), f"Manifest file missing: {fp}"
        data = fp.read_bytes()
        assert len(data) == entry["size_bytes"], f"Size mismatch: {entry['filename']}"
        assert digest(data) == entry["sha256"], f"SHA-256 mismatch: {entry['filename']}"

    sums_path = v1_dir / "SHA256SUMS.txt"
    assert sums_path.is_file(), f"Missing SHA256SUMS.txt: {sums_path}"
    parsed_sums = {}
    for line in sums_path.read_text("utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        expected_sha, fname = line.split(None, 1)
        fname = fname.lstrip("*")
        fp = v1_dir / fname
        assert fp.is_file(), f"Checksummed file missing: {fp}"
        assert digest(fp.read_bytes()) == expected_sha, f"SHA256SUMS mismatch: {fname}"
        parsed_sums[fname] = expected_sha
    for required_file in (
        "07K4_GOLDEN_13_FREEZE.json",
        "07K4_HUMAN_REVIEW_LEDGER.json",
        "07K4_REVIEW_EVIDENCE.zip",
        "07K4_REVIEW_STATUS.md",
        "manifest.json",
    ):
        assert required_file in parsed_sums, f"Required file missing from SHA256SUMS.txt: {required_file}"
    return verified_refs


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--zip", type=Path, help="Verify a standalone 07K4_REVIEW_EVIDENCE.zip archive directly.")
    parser.add_argument("--dir", type=Path, default=GOLDEN_V1_DIR, help="Verify an evaluation/golden/v1 directory.")
    parser.add_argument("--legacy-root", action="store_true", help="Verify against legacy codex_reports/ paths.")
    options = parser.parse_args()
    if options.zip:
        verified_refs, _ = verify_zip_archive(options.zip)
    elif options.legacy_root:
        verified_refs = validate(lambda path: (ROOT / path).read_bytes())
    else:
        verified_refs = verify_v1_directory(options.dir)
    print(f"PASS: 13 unchanged frozen cases, 47 unreviewed, {verified_refs} pinned source fields, 0 human-verified labels.")


if __name__ == "__main__":
    main()
