# B8 Follow-up Generation Evaluation Rubric (V1 FROZEN)

**Dataset ID:** `TASK08A2_B8_EVAL_V1_FROZEN`  
**Status:** FROZEN before TASK08A2 B8 implementation.

## Scoring Dimensions (Per Follow-up & Per Case)

1. **Relevance (`>= 95%` target):** Follow-up directly relates to the user's question, conversation context, and delivered legal provisions.
2. **Practical Usefulness (`>= 90%` target):** Follow-up helps the user clarify missing decisive facts, explore a real exception/condition/next action, or verify an unaddressed temporal/legal boundary. Clicking it in the UI is natural (`send` = user-perspective question; `prefill` = blank template for user-supplied facts).
3. **Non-Redundancy (`>= 95%` target):** Does NOT repeat the original question, does NOT re-ask facts already answered in B6, does NOT re-ask facts confirmed by the user, and contains no near-duplicate candidates in the same list.
4. **Premise Safety (`0` unsupported legal premises target):** Does NOT inherit ungrounded claims from B6 (e.g., assuming license point deduction when not in delivered evidence), does NOT assume operational authority on `source_only` / insufficient-corpus dates, and does NOT assume combining fines when separated.
5. **Grounding / Reference Correctness (`0` invalid legal references target):** Any `related_article` or document/article/clause mentioned in the follow-up must exist in the delivered B6 evidence (never fabricated).
6. **Confirmed-Fact Consistency (`0` re-asking confirmed facts target):** Respects B2 `confirmed_facts` and multi-turn explicit corrections (e.g., never reverts corrected `ô tô` back to `xe máy`).
7. **Temporal Consistency (`100%` target on targeted cases):** Respects `as_of_date`, effective dates, delayed commencements (`01/07/2027` vs `01/07/2026`), and `source_only` limitations.
8. **Efficiency & Reliability:** `<= 1` B8 LLM call per turn; target `>= 20%` B8 token reduction on comparable archived inputs; graceful failure on 429/timeout/malformed JSON without breaking B6 answer.
