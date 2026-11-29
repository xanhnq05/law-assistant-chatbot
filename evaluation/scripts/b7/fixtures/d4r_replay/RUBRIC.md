# TASK08D4R Independent Replay Evaluation Rubric

## Purpose
This rubric governs independent claim-level and answer-level evaluation of the 5 frozen TASK08D4 Phase A B6 snapshots (`07H-L1-06`, `07H-L2-02`, `07H-L3-02`, `07H-L3-04`, `07Q-S05`) before any TASK08D4R code edits or live Judge re-evaluation.

## Core Principles
1. **No runtime self-grading:** Never treat `verification.status`, `outcome_class`, or Judge `SUPPORTED` verdicts as ground truth. Judge outputs (including raw `SUPPORTED` verdicts) must be audited independently against admitted passages and frozen `GOLDEN_V2_FREEZE.json` expected aspects.
2. **Correct legal content over exact B6 wording:** Do not force retention of defective, extrapolated, or condition-omitting B6 spans merely to increase claim retention. Selective removal of defective B6 spans while preserving provable main legal answers is a **success**, not a degradation.
3. **Genuine upstream/corpus limitations:** Report numerators/denominators honestly. When admitted passages lack an item (e.g., `Điều 18 NĐ 151/2024` in `07H-L1-06`, `Điều 6 Luật XLVPHC` in `07H-L3-04`, `01/01/2025` effective date in `07H-L2-02`/`07H-L3-02`/`07H-L3-04`, or `use: "source_only"` / `conclusion_allowed: false` on `D151-2024-ND-CP`), do not fabricate unsupported claims or falsely mark a case `PASS`.

## Claim Categories
- `SUPPORTED_MAIN_CLAIM`: Core legal conclusion directly answering the question and fully entailed by admitted passages (with required conditions preserved).
- `SUPPORTED_SECONDARY_CLAIM`: Valid supporting legal detail (e.g., effective date, secondary transition note, accurate summary row) entailed by admitted passages.
- `UNSUPPORTED_OR_CONTRADICTED_CLAIM`: Contains fabricated/extrapolated law, invented examples, unstated sanctions, or unsupported deadline formulas (MUST NOT be retained as supported).
- `MISSING_CONDITION`: Omits a material statutory applicability condition or exception (e.g., `không phù hợp với quy định tại Nghị định này` for military permits, or `(trừ xe quân sự)` on registration databases).
- `MISSING_EVIDENCE`: Refers to a legal fact (e.g., `01/01/2025` effective date of NĐ 168/2024) that may be true in external law but is absent from the admitted evidence receipt (MUST NOT be certified without admitted proof).
- `OFF_TOPIC_CLAIM`: Peripheral detail outside the scope of the user question.
- `STRUCTURAL_NON_MATERIAL`: Headings, table headers/separators, pure citation intro labels, honest data-limitation disclaimers, and user-fact clarification prompts.

## Case-Specific Acceptance Anchors
- **07H-L3-02:** Must retain provable fine (`1.000.000–2.000.000 đồng`, Đ16 K2 Pđ `[1]`) and supplementary license-plate confiscation (`tịch thu biển số xe`, Đ16 K4 Pa `[2]`). Effective date `01/01/2025` is not in admitted passages and is not required.
- **07H-L2-02:** Must preserve existing successful selective correction: retain `4.000.000–6.000.000 đồng` fine (`Đ6 K5 Pđ [1]`) and continue removing unsupported `"trừ điểm giấy phép lái xe"` and ungrounded `01/01/2025` note.
- **07H-L3-04:** Must retain `01 năm` limitation rule (Đ4 K1), evidence usage window until last day of limitation period (Đ4 K2), expiry/loss of validity when no sanction decision is issued, and evasion/obstruction recalculation rule. Must NOT retain the fabricated formula equating recording date with limitation start date (`hoặc từ thời điểm ghi hình nếu gần thời điểm vi phạm`) or ungrounded `01/01/2025`.
- **07H-L1-06:** Must distinguish effective dates (`01/01/2025` NĐ 151 vs `01/07/2026` NĐ 236), preserve transition branches strictly per admitted text (`Đ37 K1 NĐ 151`, `Đ17 K3 NĐ 236`), NEVER drop the `"không phù hợp với quy định tại Nghị định này"` condition on military permits, NEVER certify hallucinated Điều 18 vehicle examples, and respect `source_only` metadata on NĐ 151.
- **07Q-S05:** Must retain database evolution relevant to registration/management of motor vehicles & specialized vehicles across NĐ 151/2024, NĐ 184/2025, and NĐ 236/2026 (including partial repeal Đ16 K5, effective dates `01/07/2025`, `01/07/2026`, delayed `01/07/2027`, and the `(trừ xe quân sự)` exception). Do not retain stray punctuation, empty headings/tables, or unsupported claims.

