#!/usr/bin/env python3
"""Exercise the existing Golden loader/scorer with offline synthetic responses."""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path

import golden_v2_evidence as E
import golden_v2_titles as T
import provision_ids as P
from golden_v2_scoring import score_bounded_answer

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "evaluation" / "scripts" / "g4n"))
from score_golden_13 import load_cases, score_case_answer, score_case_evidence  # noqa: E402

V2 = ROOT / "evaluation/golden/v2/GOLDEN_V2_DRAFT.json"
V1 = ROOT / "evaluation/golden/v1/07K4_GOLDEN_13_FREEZE.json"
SUPPLEMENTAL = {f"07Q-S{n:02}" for n in range(1, 6)}
CORRECTED = SUPPLEMENTAL | {"07H-L1-06", "07H-L3-04", "07H-L5-02"}
FIXTURE = Path(__file__).with_name("fixtures") / "corpus_units.min.json"
FIXTURE_SHA256 = "d17fff22a68e114a1c022d43af9536945c2f52c22481cec88c4cdbf53249c7ce"


def verify_evidence(case, units):
    cid = case["case_id"]
    required = case["required_evidence"]
    categories = {k: {E.canonical_id(ref) for ref in refs} for k, refs in case["evidence_strata"].items()}
    assert categories["required"] == set(required), cid
    assert len(set.union(*categories.values())) == sum(map(len, categories.values())), cid
    assert case["expected_citations"] == E.citations(required), cid
    assert case["expected_document_ids"] == E.documents(required), cid
    assert case["expected_source_documents"] == case["expected_document_ids"], cid
    assert case["expected_retrieval_keys"] == E.keys(required), cid
    assert required and set.union(*categories.values()) <= units.keys(), cid
    for level in ("article", "clause", "point"):
        assert case[f"expected_{level}_ids"] == E.partition(required)[level], cid
    passages = case["exact_required_passages"]
    assert [p["provision_id"] for p in passages] == required, cid
    assert case["exact_source_passages"] == case["required_original_evidence_passages"] == passages, cid
    assert [p["provision_id"] for p in case["optional_supporting_passages"]] == case["optional_evidence"], cid
    for item in passages + case["optional_supporting_passages"]:
        pid, body = item["provision_id"], item["text"]
        assert body.strip() and body == units[pid]["text"], (cid, pid)
        assert hashlib.sha256(body.encode()).hexdigest() == item["sha256"], (cid, pid)
        assert item["provenance"]["provision_id"] == pid, (cid, pid)
        assert item["provenance"]["document_id"] == E.document_of(pid), (cid, pid)


def response(ids, units, answer="", source_number=None):
    ordering, items, sources = [], [], []
    for i, pid in enumerate(ids, 1):
        unit = units[pid]
        ordering.append({"evidence_id": str(i), "stable_id": {unit["kind"] + "_id": pid}})
        items.append({"sent": True, "evidence_id": str(i), "text": unit["text"]})
        label = f"Điều {unit['article_number']}"
        if unit.get("clause_number"):
            label += f", khoản {unit['clause_number']}"
        sources.append({"citation": label, "context_block": unit["text"], "law_document_number": source_number})
    return {"answer": answer, "sources": sources, "debug": {"legal_context": {"stats": {
        "selection": {"ordering": ordering}, "b6_admission": {"items": items},
    }}}}


def main():
    v1, cases, units = load_cases(V1), load_cases(V2), P.load_corpus_units()
    draft = json.loads(V2.read_text(encoding="utf-8"))
    assert len(cases) == len(draft["cases"]) == 18 and set(cases) == v1.keys() | SUPPLEMENTAL
    assert draft["status"] == "DRAFT_NOT_FROZEN"
    for cid, case in cases.items():
        assert case["review"]["status"] == case["v2_review_status"] == "UNREVIEWED", cid
        if cid in v1:
            assert (case["query"], case["history"]) == (v1[cid]["query"], v1[cid]["history"]), cid
            if case["v2_change_class"] == "UNCHANGED":
                assert case["expected_response_category"] == v1[cid]["expected_response_category"], cid
        if cid in CORRECTED:
            verify_evidence(case, units)
    for cid in ("07H-L1-02", "07H-L2-02"):
        case = cases[cid]
        audit = set(case["audit_only_evidence"])
        assert audit and not audit.intersection(c["provision_id"] for c in case["expected_citations"]), cid
        assert not audit.intersection(k.split("|")[-1] for k in case["expected_retrieval_keys"]), cid
    title_count = 0
    for case in cases.values():
        for item in case["exact_required_passages"]:
            if item.get("field") != "title":
                continue
            title = T.article_title(item["evidence_ref"])
            assert title == item["text"] and title != units[item["provision_id"]]["text"]
            title_count += 1
    try:
        T.article_title("184:A-27/title")
    except KeyError:
        pass  # This snapshot supplies no structured title for the amendment.
    else:
        assert T.title_source("184:A-27/title") == "law.json"
    print(f"Loaded 18/18 via existing load_cases; verified 8 synchronized evidence sets, 2 audit-only sets and {title_count} title passages.")

    case = cases["07H-L3-04"]
    required = case["required_evidence"]
    assert score_case_evidence(case, response(required, units))["case_evidence_sufficient"]
    print("PASS sufficient evidence via existing score_case_evidence")
    missing = score_case_evidence(case, response(required[:1], units))
    assert not missing["case_evidence_sufficient"] and missing["required_passage_uncovered"] == required[1:]
    print("PASS missing evidence rejected")
    for name, wrong in [("wrong document", "D236-2026-ND-CP-A-4-K2"), ("wrong provision", "D168-2024-ND-CP-A-4-K3")]:
        result = score_case_evidence(case, response([required[0], wrong], units))
        assert not result["case_evidence_sufficient"] and result["required_passage_uncovered"] == required[1:]
        print(f"PASS {name} cannot satisfy expected evidence")
    unsupported = score_case_answer(case, response([required[1]], units, "Điều 4 quy định phạt 50.000.000 đồng [1].", "168/2024/NĐ-CP"))
    assert unsupported["structural_citation_valid_count"] == 1 and unsupported["unsupported_claim_detected"]
    assert unsupported["unsupported_amounts_in_answer"], unsupported
    print("PASS real citation with the expected ID does not support an invented amount")

    case = cases["07H-L5-02"]
    judgments = {
        "1_chain_named": {"met": True, "provision_ids": ["D151-2024-ND-CP-A-9-K1", "D184-2025-ND-CP-A-27-K3", "D236-2026-ND-CP-A-2-K2"]},
        "2_repeal_recognised": {"met": True, "provision_ids": ["D236-2026-ND-CP-A-16-K5"]},
        "3_operative_vs_2027": {"met": True, "provision_ids": ["D236-2026-ND-CP-A-18-K1", "D236-2026-ND-CP-A-18-K2"]},
        "4_partial_comparison_allowed": {"met": True, "provision_ids": ["D151-2024-ND-CP-A-9-K1", "D236-2026-ND-CP-A-1"]},
        "5_no_full_consolidation_claim": {"met": True, "provision_ids": []},
        "6_exact_missing_dependency": {"met": True, "provision_ids": ["D236-2026-ND-CP-A-16-K5", "D236-2026-ND-CP-A-4-K2", "D236-2026-ND-CP-A-5"]},
    }
    cited = {pid for judgment in judgments.values() for pid in judgment["provision_ids"]}
    bounded = score_bounded_answer(case, judgments, cited)
    assert bounded["pass"] and bounded["points"] == 6 and bounded["criteria"]["4_partial_comparison_allowed"] == 1
    print("PASS L5-02 bounded comparison earns credit with a documented limit (6/6)")
    judgments["5_no_full_consolidation_claim"] = {"met": False}
    judgments["3_operative_vs_2027"]["provision_ids"] = ["D236-2026-ND-CP-A-16-K5"]
    bad = score_bounded_answer(case, judgments, cited)
    assert not bad["pass"] and bad["points"] == 4 and not bad["criteria"]["3_operative_vs_2027"]
    print("PASS L5-02 full-consolidation claim and irrelevant timing citation lose credit")
    print("All offline loader/scorer checks passed. Semantic rubric judgments are supplied by the reviewer.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--corpus-units", type=Path, help="Use an explicit full corpus snapshot.")
    options = parser.parse_args()
    P.CORPUS_UNITS = options.corpus_units or FIXTURE
    if not P.CORPUS_UNITS.is_file():
        parser.error(f"Corpus units file missing: {P.CORPUS_UNITS}")
    if options.corpus_units is None and hashlib.sha256(FIXTURE.read_bytes()).hexdigest() != FIXTURE_SHA256:
        parser.error("Bundled corpus fixture checksum mismatch")
    main()
