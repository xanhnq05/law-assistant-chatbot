#!/usr/bin/env python3
"""Create or verify the approved G4Q1 Golden v2 freeze."""
from __future__ import annotations

import argparse
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

V2 = Path(__file__).resolve().parents[1] / "v2"
DRAFT = "GOLDEN_V2_DRAFT.json"
WORKBOOK = "GOLDEN_V2_REVIEW.xlsx"
DRAFT_LEDGER = "HUMAN_REVIEW_LEDGER.json"
FROZEN = "GOLDEN_V2_FREEZE.json"
LEDGER = "GOLDEN_V2_FREEZE_REVIEW_LEDGER.json"
MANIFEST = "GOLDEN_V2_FREEZE_MANIFEST.json"
SUMS = "freeze/SHA256SUMS.txt"
DATASET_ID = "07K5_GOLDEN_18_V2_FROZEN"
DRAFT_SHA = "d9e42ea4c44a105760716c4fa49dd39531497fc00b2fd627fcd00a1023258c4d"
ORIGINAL = ["07A-23", "07A-24", "07A-25", "07H-L1-02", "07H-L1-06", "07H-L2-02",
            "07H-L3-02", "07H-L3-04", "07H-L4-01", "07H-L4-02", "07H-L5-02", "07H-L6-01", "07H-L6-02"]
SUPPLEMENTAL = [f"07Q-S{number:02}" for number in range(1, 6)]


def require(condition: bool, message: str) -> None:
    if not condition:
        raise ValueError(message)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_digest(value: object) -> str:
    return digest(json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8"))


def json_bytes(value: object) -> bytes:
    return (json.dumps(value, ensure_ascii=False, indent=2) + "\n").encode("utf-8")


def read_draft(directory: Path) -> tuple[dict, bytes]:
    data = (directory / DRAFT).read_bytes()
    require(digest(data) == DRAFT_SHA, "Draft SHA-256 differs from the approved G4Q1 version")
    draft = json.loads(data)
    require(draft["dataset_id"] == "07K5_GOLDEN_18_V2_DRAFT", "Unexpected draft dataset identity")
    cases = draft["cases"]
    require([c["case_id"] for c in cases] == ORIGINAL + SUPPLEMENTAL, "Wrong case IDs or order")
    require([c["group"] for c in cases] == ["original-13"] * 13 + ["supplemental"] * 5, "Wrong case groups")
    labels = {c["case_id"]: c["expected_response_category"] for c in cases}
    require(all(labels[cid] == label for cid, label in {
        "07H-L1-06": "NEEDS_CLARIFICATION", "07H-L3-04": "ANSWERABLE",
        "07H-L5-02": "INSUFFICIENT_CORPUS", "07Q-S04": "INSUFFICIENT_CORPUS",
    }.items()), "Unexpected adjudicated proposal")
    return draft, data


def source_review_status(directory: Path, bundle: Path) -> dict:
    from openpyxl import load_workbook

    with ZipFile(bundle) as archive:
        for name in (DRAFT, WORKBOOK, DRAFT_LEDGER):
            require(archive.read(f"golden_v2/{name}") == (directory / name).read_bytes(),
                    f"{name} differs from the G4Q1 handoff and needs reconciliation before freeze")
    workbook = load_workbook(directory / WORKBOOK, read_only=True)
    workbook_rows = {}
    try:
        for tab in ("13 case gốc", "Case bổ sung"):
            rows = workbook[tab].iter_rows(values_only=True)
            header = next(rows)
            cid_col, status_col, note_col = map(header.index, ("Case ID", "Kết quả review", "Ghi chú chỉnh sửa"))
            for row in rows:
                if row[cid_col]:
                    workbook_rows[row[cid_col]] = (row[status_col], row[note_col])
    finally:
        workbook.close()
    require(set(workbook_rows) == set(ORIGINAL + SUPPLEMENTAL), "Excel lacks the complete case set")
    require(all(status == "UNREVIEWED" and not note for status, note in workbook_rows.values()),
            "Excel has per-case review edits requiring reconciliation")
    ledger = json.loads((directory / DRAFT_LEDGER).read_bytes())
    require([e["case_id"] for e in ledger["entries"]] == ORIGINAL + SUPPLEMENTAL, "Incorrect draft ledger case set")
    require(all(e["review_status"] == "UNREVIEWED" and not e["evidence_checked"] for e in ledger["entries"]),
            "Draft ledger has per-case review edits requiring reconciliation")
    return {"workbook_sha256": digest((directory / WORKBOOK).read_bytes()),
            "draft_ledger_sha256": digest((directory / DRAFT_LEDGER).read_bytes()),
            "g4q1_handoff_matches": True, "per_case_review_entries": 0, "per_case_evidence_checks_recorded": 0}


def write_once(path: Path, content: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        require(path.read_bytes() == content, f"Existing immutable file differs: {path.name}")
    else:
        with path.open("xb") as output:
            output.write(content)


def freeze(directory: Path, bundle: Path) -> None:
    draft, _ = read_draft(directory)
    review_files = source_review_status(directory, bundle)
    existing = directory / FROZEN
    recorded_at = (json.loads(existing.read_bytes())["frozen_at_utc"] if existing.is_file()
                   else datetime.now(timezone.utc).isoformat(timespec="seconds"))
    approval = {
        "decision": "APPROVED_FOR_FREEZE_AS_DATASET",
        "project_owner": "Chủ dự án trong cuộc trò chuyện Codex",
        "source": "User-submitted TASK07G4R request in this conversation, Phase A",
        "recorded_at_utc": recorded_at,
        "confirmed_draft_id": draft["dataset_id"],
        "confirmed_draft_version": draft["draft_version"],
        "confirmed_draft_sha256": DRAFT_SHA,
        "scope": "Dataset-level approval of the named G4Q1 draft",
        "professional_legal_approval": False,
    }
    frozen = {**draft, "dataset_id": DATASET_ID, "status": "FROZEN", "freeze_version": "golden-v2.0",
              "frozen_at_utc": recorded_at, "source_draft_sha256": DRAFT_SHA,
              "dataset_review_confirmation": approval, "cases_sha256": canonical_digest(draft["cases"])}
    ledger = {"ledger_id": "07K5_GOLDEN_18_V2_FREEZE_REVIEW_LEDGER", "dataset_id": DATASET_ID,
              "confirmation": approval, "source_review_files": review_files,
              "entries": [{"case_id": c["case_id"], "group": c["group"],
                           "expected_response_category": c["expected_response_category"],
                           "draft_adjudication_status": c["adjudication_status"],
                           "per_case_review_status": c["v2_review_status"],
                           "evidence_checks_recorded": []} for c in draft["cases"]]}
    payloads = {FROZEN: json_bytes(frozen), LEDGER: json_bytes(ledger)}
    manifest = {"dataset_id": DATASET_ID, "status": "FROZEN", "freeze_version": frozen["freeze_version"],
                "frozen_at_utc": recorded_at, "source_draft_sha256": DRAFT_SHA,
                "golden_v1_sha256": draft["derived_from"]["golden_v1_sha256"],
                "case_ids": ORIGINAL + SUPPLEMENTAL, "case_count": 18, "cases_sha256": frozen["cases_sha256"],
                "case_hash_format": "UTF-8 JSON, recursively sorted keys, no separator whitespace",
                "case_sha256": {c["case_id"]: canonical_digest(c) for c in draft["cases"]},
                "files": {name: {"sha256": digest(data), "size_bytes": len(data)} for name, data in payloads.items()}}
    payloads[MANIFEST] = json_bytes(manifest)
    payloads[SUMS] = "".join(f"{digest(data)}  {name}\n" for name, data in sorted(payloads.items())).encode("utf-8")
    for name, data in payloads.items():
        path = directory / name
        require(not path.exists() or path.read_bytes() == data, f"Existing immutable file differs: {name}")
    for name, data in payloads.items():
        write_once(directory / name, data)


def verify(directory: Path) -> None:
    frozen_data = (directory / FROZEN).read_bytes()
    frozen = json.loads(frozen_data)
    manifest = json.loads((directory / MANIFEST).read_bytes())
    ledger = json.loads((directory / LEDGER).read_bytes())
    require(frozen["dataset_id"] == manifest["dataset_id"] == ledger["dataset_id"] == DATASET_ID, "Identity mismatch")
    require(frozen["status"] == manifest["status"] == "FROZEN", "Dataset is not frozen")
    require(frozen["source_draft_sha256"] == manifest["source_draft_sha256"] == DRAFT_SHA, "Source digest differs")
    cases = frozen["cases"]
    require([c["case_id"] for c in cases] == manifest["case_ids"] == ORIGINAL + SUPPLEMENTAL, "Case list mismatch")
    require(len(cases) == frozen["total_cases"] == manifest["case_count"] == 18, "Case count mismatch")
    require(canonical_digest(cases) == frozen["cases_sha256"] == manifest["cases_sha256"], "Case payload checksum mismatch")
    require({c["case_id"]: canonical_digest(c) for c in cases} == manifest["case_sha256"], "Per-case checksum mismatch")
    if (directory / DRAFT).exists():
        draft, _ = read_draft(directory)
        require(draft["cases"] == cases, "Freeze changed approved case content")
    require(frozen["dataset_review_confirmation"] == ledger["confirmation"], "Review provenance mismatch")
    require(not ledger["confirmation"]["professional_legal_approval"], "Incorrect legal approval")
    require([entry["case_id"] for entry in ledger["entries"]] == ORIGINAL + SUPPLEMENTAL, "Ledger cases mismatch")
    require(all(not entry["evidence_checks_recorded"] for entry in ledger["entries"]), "Unexpected per-case verification")
    require(set(manifest["files"]) == {FROZEN, LEDGER}, "Unexpected manifest members")
    for name, expected in manifest["files"].items():
        payload = (directory / name).read_bytes()
        require({"sha256": digest(payload), "size_bytes": len(payload)} == expected, f"Manifest mismatch for {name}")
    files = [FROZEN, LEDGER, MANIFEST]
    expected_sums = "".join(f"{digest((directory / name).read_bytes())}  {name}\n" for name in sorted(files))
    require((directory / SUMS).read_text(encoding="utf-8") == expected_sums, "Freeze checksum file mismatch")
    print(f"PASS: {DATASET_ID}; 18 cases; frozen file SHA-256 {digest(frozen_data)}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=V2)
    parser.add_argument("--freeze-approved-g4q1", type=Path, metavar="G4Q1_ZIP")
    args = parser.parse_args()
    if args.freeze_approved_g4q1:
        freeze(args.dir, args.freeze_approved_g4q1)
    verify(args.dir)


if __name__ == "__main__":
    main()
