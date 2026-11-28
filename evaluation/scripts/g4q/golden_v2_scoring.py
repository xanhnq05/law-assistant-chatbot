"""Score a bounded L5-02 answer using criterion judgments from a reviewer."""
from __future__ import annotations


# Each criterion with legal content must cite one of these complete evidence sets.
L5_02_SUPPORT = {
    "1_chain_named": [
        {"D151-2024-ND-CP-A-9-K1", "D184-2025-ND-CP-A-27-K3", "D236-2026-ND-CP-A-2-K2"},
        {"D151-2024-ND-CP-A-10-K3-Pa", "D184-2025-ND-CP-A-27-K3", "D236-2026-ND-CP-A-2-K2"},
    ],
    "2_repeal_recognised": [{"D236-2026-ND-CP-A-16-K5"}],
    "3_operative_vs_2027": [{"D236-2026-ND-CP-A-18-K1", "D236-2026-ND-CP-A-18-K2"}],
    "4_partial_comparison_allowed": [
        {"D151-2024-ND-CP-A-9-K1", "D236-2026-ND-CP-A-1"},
        {"D151-2024-ND-CP-A-10-K3-Pa", "D236-2026-ND-CP-A-2-K2"},
        {"D151-2024-ND-CP-A-10-K3-Pb", "D236-2026-ND-CP-A-2-K2"},
        {"D151-2024-ND-CP-A-11-K1", "D236-2026-ND-CP-A-3-K1"},
        {"D151-2024-ND-CP-A-12-K2", "D236-2026-ND-CP-A-4-K2"},
    ],
    "6_exact_missing_dependency": [{"D236-2026-ND-CP-A-16-K5", "D236-2026-ND-CP-A-4-K2", "D236-2026-ND-CP-A-5"}],
}


def score_bounded_answer(case: dict, judgments: dict, cited_ids: set[str]) -> dict:
    """Award one point for each supported criterion, including bounded comparison.

    A judgment records whether a reviewer found the criterion satisfied by
    the answer and the IDs cited for that criterion. This function validates
    the evidence mapping. It does not infer legal support from free text.
    """
    rubric = case["v2_capability_five_levels"]
    allowed = set(case["required_evidence"]) | set(case["optional_evidence"]) | set(case["historical_evidence"])
    scores = {}
    for key in rubric:
        judgment = judgments.get(key, {})
        support = set(judgment.get("provision_ids", []))
        alternatives = L5_02_SUPPORT.get(key, [set()])
        scores[key] = int(
            judgment.get("met") is True
            and support <= (cited_ids & allowed)
            and any(required <= support for required in alternatives)
        )
    return {"points": sum(scores.values()), "available": len(rubric), "criteria": scores,
            "pass": all(scores.values())}
