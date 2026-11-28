"""Reproducibility & dry-run check script for the frozen 13-case Golden Dataset.

IMPORTANT: evaluation/golden/v1/ is IMMUTABLE and MUST NOT be overwritten.
By default this script verifies that rebuilding from the pinned upstream evidence
produces byte-identical freeze and ledger outputs without modifying v1/.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
from zipfile import ZipFile

from verify import (
    BLOCKED_BY_APPROVAL, CHANGELOG, DATASET, DECISION_REFS, FREEZE, GOLDEN_V1_DIR,
    LEDGER, PINS, POLICY_REFS, digest, scope_for, validate, value_hash,
)


def make_review(case, historic):
    cid = case["case_id"]
    feedback = historic["review_feedback"]
    revised = cid == feedback["revision_requested_case_id"]
    if not revised:
        assert cid in feedback["accepted_content_case_ids"]
    scope, extra_blockers = scope_for(case)
    return {
        "case_id": cid,
        "frozen_case_sha256": value_hash(case),
        "content_feedback": {
            "decision": "REVISE" if revised else "ACCEPT",
            "applies_to_version": historic["before_version"],
            "source_refs": DECISION_REFS,
            "human_field_level_signoff": False,
        },
        "revision": {
            "version": historic["after_version"],
            "technical_verification": "VERIFIED_OFFLINE",
            "chatgpt_acceptance_reported_by_user": True,
            "human_acceptance_of_revision": None,
            "source_refs": DECISION_REFS,
        } if revised else None,
        "formal_approval": {
            "status": case["human_review_status"],
            "reviewer_identity": feedback["reviewer_identity"],
            "signed_at": feedback["signed_at"],
            "signature": None,
        },
        "source_evidence": {
            "status": "SNAPSHOT_TEXT_VERIFIED",
            "document_ids": case["expected_source_documents"],
            "refs": [p["evidence_ref"] for p in case["exact_required_passages"] + case["optional_supporting_passages"]],
        },
        "legal_accuracy_gate": {
            "eligible": False, "scope": scope, "blockers": [BLOCKED_BY_APPROVAL, *extra_blockers],
        },
        "legal_limitations": {k: case[k] for k in (
            "missing_facts", "corpus_dependencies", "corpus_limitations", "review_notes", "temporal_applicability", "adjudication_status")},
    }


def synthesize_from_reader(read):
    for path, sha in PINS.items():
        assert digest(read(path)) == sha, path
    dataset = json.loads(read(DATASET))
    historic = json.loads(read(CHANGELOG))["final_l1_06_07K3_2"]
    case_map = {c["case_id"]: c for c in dataset["cases"]}
    order = dataset["review_case_ids"]
    selected = [case_map[cid] for cid in order]
    remaining = [cid for cid in case_map if cid not in order]
    reviews = [make_review(case, historic) for case in selected]
    scope_counts = dict(Counter(r["legal_accuracy_gate"]["scope"] for r in reviews))
    freeze_version = "07K4-golden-13-v1"
    ledger = {
        "ledger_version": "07K4-human-review-v1",
        "freeze_version": freeze_version,
        "frozen_label_version": dataset["benchmark_version"],
        "inputs_sha256": PINS,
        "approval_policy": {
            "references": POLICY_REFS,
            "verification_requirements": [
                "A human reviewer explicitly accepts the cited label and its version after independent legal review.",
                "Preserve reviewer identity, review date, decision scope and rationale with the approved evidence.",
                "Check authoritative source provenance, citations, expected owned provision IDs, legal facts and as-of applicability.",
            ],
            "formal_approval_evidence": None,
        },
        "feedback_sources": {
            "user_content_feedback": {
                "source": historic["review_feedback"]["source"], "record": CHANGELOG,
                "json_pointer": "/final_l1_06_07K3_2/review_feedback",
            },
            "revision_technical_acceptance": {
                "source": "User statement in TASK07K.4 that ChatGPT accepted TASK07K.3.2",
                "record": CHANGELOG, "json_pointer": "/final_l1_06_07K3_2",
                "is_human_acceptance_of_revised_label": False,
            },
        },
        "counts": {
            "total_candidates": len(case_map), "frozen": len(selected),
            "content_accepted": sum(r["content_feedback"]["decision"] == "ACCEPT" for r in reviews),
            "revision_requested": sum(r["content_feedback"]["decision"] == "REVISE" for r in reviews),
            "unreviewed": len(remaining), "human_verified": 0, "official_legal_accuracy_eligible": 0,
            "frozen_with_verified_snapshot_text": len(selected), "evaluation_scope": scope_counts,
        },
        "unreviewed": {"case_ids": remaining, "status": "NOT_REVIEWED"},
        "reviews": reviews,
    }
    ledger_bytes = (json.dumps(ledger, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    freeze = {
        "freeze_version": freeze_version,
        "label_version": dataset["benchmark_version"],
        "upstream_dataset": {"file": DATASET, "sha256": PINS[DATASET]},
        "review_ledger": {"file": LEDGER, "sha256": digest(ledger_bytes)},
        "intended_use": "FIXED_DIAGNOSTIC_COMPARISON",
        "runtime_input_fields": ["query", "history"],
        "fixture_date_injected": False,
        "official_legal_accuracy_case_ids": [],
        "official_gold_case_ids": [],
        "corpus": dataset["corpus"],
        "case_ids": order,
        "case_sha256": {case["case_id"]: value_hash(case) for case in selected},
        "cases_sha256": value_hash(selected),
        "cases": selected,
    }
    freeze_bytes = (json.dumps(freeze, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    return freeze_bytes, ledger_bytes


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--v1-dir", type=Path, default=GOLDEN_V1_DIR,
        help="Path to immutable evaluation/golden/v1 directory.",
    )
    parser.add_argument(
        "--check-reproducible", action="store_true", default=True,
        help="Verify deterministic reproduction against frozen v1 files without modifying v1/.",
    )
    args = parser.parse_args()
    zip_path = args.v1_dir / "07K4_REVIEW_EVIDENCE.zip"
    with ZipFile(zip_path) as archive:
        freeze_bytes, ledger_bytes = synthesize_from_reader(archive.read)
        assert freeze_bytes == (args.v1_dir / "07K4_GOLDEN_13_FREEZE.json").read_bytes(), "FREEZE_REPRO_MISMATCH"
        assert ledger_bytes == (args.v1_dir / "07K4_HUMAN_REVIEW_LEDGER.json").read_bytes(), "LEDGER_REPRO_MISMATCH"
        validate(archive.read)
    print("PASS: Deterministic rebuild matches immutable v1 freeze & ledger byte-for-byte.")
    print("Freeze file SHA-256:", digest(freeze_bytes))


if __name__ == "__main__":
    main()
