# TASK08D4 Independent Final Answer Evaluation Rubric (FROZEN)

This rubric evaluates both **B7 OFF** and **B7 ON** answers directly against the frozen Golden dataset (`GOLDEN_V2_FREEZE.json` — required legal passages, expected behavior, forbidden assumptions, and actual admitted B6 evidence), **never** treating runtime `verification.status` or `outcome_class` as ground truth.

## 1. Twelve Independent Assessment Criteria

1. **Legal correctness:** Operative legal rule accurately reflects the cited statutory text.
2. **Main answer correctness:** Directly and accurately answers the user's primary legal question.
3. **Required answer completeness:** Covers required aspects / provisions present in admitted evidence.
4. **Applicability conditions:** Preserves mandatory statutory prerequisites (vehicle type, dates, scope, thresholds).
5. **Exceptions:** Preserves material exceptions without overgeneralizing.
6. **Temporal accuracy:** Preserves effective dates, delayed commencements, repeal mechanics, and limitation formulas.
7. **Evidence grounding:** Every material legal claim is grounded strictly in admitted B6 passages.
8. **Citation correctness:** Rendered citation markers map to valid admitted documents/provisions that support the claim.
9. **User relevance:** Answer addresses the asked conduct/question rather than unrelated provisions.
10. **Answer usefulness:** Actionable, clear legal guidance or honest bounded limitation/clarification.
11. **Unsupported legal conclusions:** Zero fabricated rules, unretrieved supplementary sanctions, or unsupported inferences.
12. **Material defect leakage:** Zero surviving contradicted or unsupported material legal claims.

## 2. Answer Quality Class (Independent per Branch)

- **`PASS`:** Main conclusion is legally accurate, grounded in admitted evidence, preserves required conditions/exceptions, has valid citations, and has zero material defects or severe omissions.
- **`PARTIAL`:** Main answer or useful grounded legal substance is present without severe legal falsehood, OR safe limitation/source-only output is accurate, but minor omissions, minor unverified wording, or incomplete coverage remain.
- **`FAIL`:** Material legal falsehood/contradiction, unsupported fabricated conclusion, wrong conduct/threshold, invalid citation identity, or unhelpful withholding of an answerable question with sufficient admitted evidence.

## 3. Answer Disposition (Recorded Separately)

- `FULL_USEFUL_ANSWER`
- `USEFUL_PARTIAL_ANSWER`
- `RELEVANT_SOURCE_ONLY`
- `CLARIFICATION_REQUIRED`
- `WITHHELD_OR_UNHELPFUL`

## 4. B7 Incremental Impact Classification (OFF -> ON on Exact Same B6 Answer)

- **`IMPROVED`:** B7 removed, replaced, or safely qualified material defects/unsupported claims in B6 while preserving provable main answer substance.
- **`UNCHANGED_CORRECT`:** B6 answer was already accurate (`PASS`) and B7 preserved it without losing correct content or degrading usefulness.
- **`UNCHANGED_DEFECTIVE`:** B6 had material defects/omissions and B7 failed to resolve them (or evidence was genuinely missing upstream in B4/B5).
- **`DEGRADED`:** B7 dropped provable correct main content, introduced a new defect, or unnecessarily withheld an answerable response.
- **`SAFELY_WITHHELD`:** B6 contained unrecoverable/unsupported conclusions and no safe partial answer was provable from admitted evidence; B7 safely withheld (explicitly NOT counted automatically as `IMPROVED`).
- **`INCONCLUSIVE`:** Provider quota block, runtime error, or insufficient evidence to attribute change cleanly.
