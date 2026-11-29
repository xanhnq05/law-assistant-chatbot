# B7 Naturalistic Evaluation Rubric v2

- **Origin:** All 18 fixtures (`N01`–`N18`) are `RECONSTRUCTED_NATURALISTIC` cases constructed from authentic corpus legal passages (Decrees 168/2024/NĐ-CP, 151/2024/NĐ-CP, 184/2025/NĐ-CP, 236/2026/NĐ-CP) and modeled after realistic B6 answer structures and historical A1 failure modes. They are NOT historical production captures.
- **Label status:** Agent-authored and frozen prior to final scoring (`human_verified: false`). Development (12 cases) and holdout (6 cases) are split strictly by scenario family with zero family overlap.
- **Frozen v1 preservation:** The 36 synthetic v1 fixtures, ledger, rubric, and manifest remain completely untouched for historical comparison. v1 and v2 metric definitions differ explicitly and are reported separately.

## v2 Metric Definitions

1. **Material defect precision / recall:** Computed on annotated material claims where ground-truth verdict is in `{CONTRADICTED, UNSUPPORTED, INCOMPLETE}` (positives) vs `SUPPORTED` (clean negatives). Ground-truth `UNCERTAIN` claims are tracked separately and excluded from binary TP/FP/FN. Predicting `UNCERTAIN` or missing a ground-truth defect counts as FN.
2. **Exact verdict accuracy:** Exact match between predicted and annotated verdict across all annotated material claims.
3. **Correct claim preservation:** Fraction of all protected correct claims retained (or equivalently verified via bounded replacement) in the final answer.
4. **Main answer preservation:** Fraction of annotated `main_answer_claims` preserved or deterministically recovered (via verified `REPLACE_SPAN`) in the final answer when evidence supports an applied conclusion.
5. **Relevant claim preservation:** Fraction of protected `main_answer_claims` + `relevant_supporting_claims` preserved (excluding off-topic peripheral claims).
6. **Required answer coverage:** Fraction of `required_answer_aspects` covered by verified claims/quotes in the final answer on answerable cases.
7. **Omission detection:** Case-level precision and recall comparing `trace.omission_detected` against `expected_omission` across all v2 fixtures (combining receipt coverage incompleteness and omitted conditions/exceptions).
8. **Useful partial answer rate:** Fraction of mixed/partial-answerable cases producing a genuinely useful partial or relevant source-only answer (strictly excluding off-topic peripheral remnants).
9. **Selective correction success:** Evaluated on correction opportunities (cases with at least one material defect where evidence supports a useful corrected or source-only output). Success requires ALL of:
   - Every annotated material defect is removed or replaced with verified operative content (zero defect leakage).
   - Every relevant protected claim is preserved.
   - Main conclusion remains useful / restored if evidence supports it (never counting an off-topic peripheral claim as success).
   - Zero unsupported material introductions (only verified deterministic replacements tracked in `trace.replacements` that pass B7.5 revalidation are permitted as new text).
   - No critical condition or exception is lost.
   - Deleted/unresolved `UNCERTAIN` claims alone NEVER count as correction success.
10. **Incorrect withholding:** Rate of withholding on cases where a useful answer, useful partial, relevant source-only, or clarification is expected (reported overall and separately on clean controls).
11. **Citation accuracy:** Exact document and provision identity validity across all final rendered claim-citation edges.
12. **Unsupported material introductions & removed claim leakage:** Counted at claim level; target is strictly 0.
13. **Paraphrase / semantic tracking:** Reported separately for semantic-review cases (admitted candidate availability, Judge eligibility, deferred claims, deterministic-only retention vs mocked semantic contract retention). Mocked Judge scores validate orchestration and contract compliance, NOT real LLM semantic accuracy.
