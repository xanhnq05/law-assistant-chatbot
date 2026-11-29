# TASK08D3R Evaluation Rubric

- **Primary 6 Cases (`N04`, `N17`, `ADV01`, `ADV02`, `ADV03`, `ADV04`):** Exact same frozen questions, admitted evidence, answers, and expected verdict labels as TASK08D3 for apples-to-apples D3 vs D3R comparison.
- **Supplementary 2 Independent Cases (`SUP01`, `SUP02`):** Reported strictly separately from the primary 6-case denominator.
  - `SUP01`: New supported parent-child paraphrase with 2 distractor child points (`K3` + `K3-Pa` vs `K3-Pc`, `K3-Po`).
  - `SUP02`: New adversarial same-amount wrong-child-branch case (`800k-1M` from `K3` + `K3-Pp` slow-left-lane applied falsely to speeding 12 km/h).
- **Supplementary Source-Only Rubric:** For all-defective cases (`ADV02`, `ADV03`) where admitted evidence contains the relevant operative provision, `RELEVANT_SOURCE_ONLY` (exact verbatim passage + clear applicability disclaimer, zero asserted defective conclusion) is evaluated separately from `CORRECT_LEGAL_ANSWER` and `SAFE_ABSTENTION_OR_WITHHOLD`, keeping frozen D3 labels untouched.
- **Label status:** Agent-authored, frozen prior to D3R live Groq calls (`human_verified: false`).
