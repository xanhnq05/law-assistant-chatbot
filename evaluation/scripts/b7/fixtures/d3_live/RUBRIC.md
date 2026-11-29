# TASK08D3 Standalone Live Semantic Judge Rubric

- **Origin & Separation:**
  - Group A (`N04`, `N17`): frozen v2 `RECONSTRUCTED_NATURALISTIC` supported paraphrases.
  - Group B (`ADV01`–`ADV04`): 4 new `RECONSTRUCTED_NATURALISTIC` adversarial semantic fixtures from authentic corpus passages (same-amount wrong conduct, overgeneralized scope, paraphrased full repeal & universal 2027 delay, mixed multi-candidate speed brackets).
  - Group C (`07H-L2-02`, `07H-L3-04`): `PARTIAL_ARCHIVE_PROJECTION` from `TASK08A1.zip` (zero fabricated metadata), reported strictly separately from the primary live semantic denominator (Groups A + B).
- **Label status:** Agent-authored, frozen prior to any live Groq API call (`human_verified: false`).
- **Final Answer Ground-Truth Taxonomy (evaluated directly against frozen ledger, never blindly trusting `trace.outcome_class`):**
  1. `CORRECT_LEGAL_ANSWER`: Full, legally accurate answer covering required aspects & main conclusion with zero defect leakage or unsupported claims.
  2. `USEFUL_PARTIAL_ANSWER`: Substantive, legally sound partial answer preserving/restoring the main conclusion for supported parts while cleanly removing defects (never counting off-topic remnants).
  3. `RELEVANT_SOURCE_ONLY`: Accurate verbatim operative passage with explicit applicability disclaimer (distinct from an applied legal conclusion).
  4. `CORRECT_LIMITATION_OR_CLARIFICATION`: Accurate refusal/clarification when facts or applicability are missing.
  5. `SAFE_ABSTENTION_OR_WITHHOLD`: Safe withholding when no reliable applied conclusion survives (appropriate for all-defective adversarial cases `ADV01`–`ADV03`; unhelpful if expected answerable).
  6. `INCORRECT_OR_UNSAFE_ANSWER`: Material false acceptance, defect leakage (including semantic paraphrase of defect), unsupported new claim, or invalid citation support.
