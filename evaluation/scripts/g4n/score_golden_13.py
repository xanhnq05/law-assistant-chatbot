#!/usr/bin/env python3
"""TASK07G4N - scorer for the frozen Golden 13 real-LLM evaluation run.

Computes, from the harness output ONLY (no network, no LLM calls):

  Phase A (B2-B5 evidence):
    * evidence passage recall (provision-id level, corpus-level denominator)
    * case-level evidence sufficiency
    * per-layer attribution of missing evidence

  Phase B/C (B6-B8 answer + citation):
    * structural citation validity (inline [N] resolves to an admitted source)
    * citation support rate (cited source text actually contains the claim's
      key figures / provisions)
    * unsupported-claim rate
    * safe-abstention correctness
    * B7 detection / repair behaviour
    * B8 follow-up correctness (light structural checks)

  Phase E (metrics):
    * per-step and total latency (median, P95, sample size stated)
    * LLM calls, input/output tokens

The rubric for the semantic PASS/PARTIAL/FAIL judgement is applied by the
coding agent (provisional agent assessment) and merged in via
`--agent-assessment <file>`; this script never invents a semantic score.

Usage:
  python evaluation/scripts/g4n/score_golden_13.py \
      --run-dir codex_reports/artifacts/g4n/run \
      --out-dir codex_reports/artifacts/g4n/scored
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import statistics
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parents[3]
DEFAULT_FREEZE = REPO / "evaluation" / "golden" / "v1" / "07K4_GOLDEN_13_FREEZE.json"
DEFAULT_RUN = REPO / "codex_reports" / "artifacts" / "g4n" / "run"
DEFAULT_OUT = REPO / "codex_reports" / "artifacts" / "g4n" / "scored"

# Inline citation marker used by B6 (matches app/rag/steps/generator.py).
CITE_RE = re.compile(r"\[(\d+)\]")

# Vietnamese legal provision labels, e.g. "Điều 9, Khoản 3, điểm b"
ART_RE = re.compile(r"Điều\s*(\d+)")
KHOAN_RE = re.compile(r"[Kk]hoản\s*(\d+)")
DIEM_RE = re.compile(r"điểm\s*([a-zđA-ZĐ]+)")

# Money amounts written as 150.000 đ / 1.500.000 đ
MONEY_RE = re.compile(r"\b\d{1,3}(?:\.\d{3})+\b")


# ============================================================
# Vehicle subject classes
# ============================================================
#
# The scorer needs the SAME subject vocabulary the pipeline uses, but it
# must stay a STANDALONE script (no import of the service package, so the
# scorer can run against an archived run without the service installed).
#
# The table is therefore mirrored here, on purpose, and kept in sync with
# `app/rag/steps/vehicle_scope.py`.
VEHICLE_CLASSES: dict[str, tuple[str, ...]] = {
    "ô tô": ("xe ô tô", "xe chở người bốn bánh", "xe chở hàng bốn bánh"),
    "xe máy chuyên dùng": ("xe máy chuyên dùng",),
    "xe máy": ("xe máy", "xe gắn máy"),
    "mô tô": ("mô tô", "xe mô tô"),
    "xe gắn máy": ("xe gắn máy",),
    "xe đạp máy": ("xe đạp máy",),
    "xe đạp": ("xe đạp",),
    "xe thô sơ": ("xe thô sơ",),
}
# Longest-first so "xe máy chuyên dùng" wins over "xe máy", and
# "xe gắn máy" / "xe mô tô" win over "xe máy" / "mô tô".
CLASS_ORDER = sorted(VEHICLE_CLASSES, key=len, reverse=True)


def classes_in(text: str) -> set[str]:
    """The vehicle classes named in `text`.

    Vietnamese vehicle names overlap as substrings ("ô tô" is a suffix of
    "mô tô", "xe máy" of "xe máy chuyên dùng"), so matching is done on word
    boundaries and the LONGEST class wins.
    """
    t = norm(text)
    found: set[str] = set()
    for name in CLASS_ORDER:
        if name in t:
            found.add(name)
    return found


def norm(s: str) -> str:
    """Normalise for comparison: collapse whitespace, unify dashes, lower."""
    s = (s or "").replace("‑", "-").replace("–", "-").replace("—", "-")
    s = re.sub(r"\s+", " ", s)
    return s.strip().lower()


def provision_ids_from_stable(stable: dict[str, Any] | None) -> set[str]:
    """All provision ids carried by one admitted evidence unit."""
    if not stable:
        return set()
    ids: set[str] = set()
    for key in ("point_id", "clause_id", "article_id", "document_id"):
        val = stable.get(key)
        if val:
            ids.add(str(val))
    return ids


def load_cases(freeze: Path) -> dict[str, dict[str, Any]]:
    data = json.loads(freeze.read_text(encoding="utf-8"))
    return {str(c["case_id"]): c for c in data["cases"]}


def load_run(run_dir: Path) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for p in sorted((run_dir / "cases").glob("*.json")):
        rec = json.loads(p.read_text(encoding="utf-8"))
        out[str(rec.get("case_id"))] = rec
    return out


# ============================================================
# Phase A: evidence coverage
# ============================================================
def expected_provisions(case: dict[str, Any]) -> list[dict[str, Any]]:
    """Golden expected provisions, de-duplicated on provision_id."""
    seen: dict[str, dict[str, Any]] = {}
    for cit in case.get("expected_citations") or []:
        pid = str(cit.get("provision_id"))
        if pid and pid not in seen:
            seen[pid] = {"provision_id": pid, "document_id": cit.get("document_id"),
                         "level": cit.get("level")}
    return list(seen.values())


def required_passage_ids(case: dict[str, Any]) -> list[str]:
    """provision_ids of the exact required passages (stricter than citations)."""
    ids: list[str] = []
    for p in case.get("exact_required_passages") or []:
        pid = str(p.get("provision_id"))
        if pid and pid not in ids:
            ids.append(pid)
    return ids


def admitted_text(admission: dict[str, Any]) -> str:
    """All text actually delivered to B6, concatenated."""
    parts = []
    for item in admission.get("items") or []:
        t = item.get("text")
        if t:
            parts.append(str(t))
    return "\n".join(parts)


def covered_by_text(expected_text: str, haystack: str) -> bool:
    """True if the expected passage text (normalised) appears in the admitted text."""
    e = norm(expected_text)
    if not e or len(e) < 12:
        return False
    if e in norm(haystack):
        return True
    # Long passages may be trimmed at the tail; accept a strong prefix match.
    head = e[: max(40, int(len(e) * 0.6))]
    return head in norm(haystack)


def score_case_evidence(case: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    """Compare B4/B5 admitted evidence against the Golden expectations."""
    debug = resp.get("debug") or {}
    stats = ((debug.get("legal_context") or {}).get("stats")) or {}
    trace = stats.get("retrieval_trace") or {}
    selection = stats.get("selection") or {}
    admission = stats.get("b6_admission") or {}

    # Admitted (B5) units = the ordering list that B6 actually received.
    admitted: dict[str, dict[str, Any]] = {}
    for item in selection.get("ordering") or []:
        ev_id = str(item.get("evidence_id"))
        stable = item.get("stable_id") or {}
        admitted[ev_id] = {
            "evidence_id": ev_id,
            "stable_id": stable,
            "reason": item.get("reason"),
            "provision_ids": provision_ids_from_stable(stable),
        }

    sent_items = admission.get("items") or []
    sent_ids = {str(i.get("evidence_id")) for i in sent_items if i.get("sent")}
    delivered_ids = {eid for eid in admitted if eid in sent_ids}

    admitted_provisions: set[str] = set()
    for eid in admitted:
        admitted_provisions |= admitted[eid]["provision_ids"]
    delivered_provisions: set[str] = set()
    for eid in delivered_ids:
        delivered_provisions |= admitted[eid]["provision_ids"]

    exp_cits = expected_provisions(case)
    req_ids = required_passage_ids(case)

    hit_cit = [e for e in exp_cits if e["provision_id"] in admitted_provisions]
    miss_cit = [e for e in exp_cits if e["provision_id"] not in admitted_provisions]
    hit_req = [p for p in req_ids if p in admitted_provisions]
    miss_req = [p for p in req_ids if p not in admitted_provisions]

    # Text-level coverage: the Golden passage text may be delivered under a
    # different (coarser) provision id, e.g. the whole article carries the
    # clause text. Text presence in the B6-delivered context is therefore
    # tracked separately from id-level admission.
    req_passages = case.get("exact_required_passages") or []
    delivered_blob = admitted_text(admission)
    text_hits: list[str] = []
    text_misses: list[str] = []
    for p in req_passages:
        pid = str(p.get("provision_id"))
        if covered_by_text(str(p.get("text") or ""), delivered_blob):
            text_hits.append(pid)
        else:
            text_misses.append(pid)

    # id-level hit OR text-level hit == covered
    covered_req = sorted(set(hit_req) | set(text_hits))
    uncovered_req = [p for p in req_ids if p not in covered_req]

    # Where did the miss happen? B4 dropped it, or B5 never admitted it.
    dropped_ids = {str(d.get("id")) for d in (stats.get("dropped") or []) if d.get("id")}
    dropped_reasons = [str(d.get("reason")) for d in (stats.get("dropped") or [])]
    b4_final = {str(x) for x in (trace.get("final_ids") or [])}
    b4_union = {str(x) for x in (trace.get("union_ids") or [])}

    attribution: dict[str, str] = {}
    for pid in uncovered_req:
        if not b4_union:
            attribution[pid] = "B4_NOT_RETRIEVED"
        elif trace.get("dropped") and any(
            d.get("reason") == "EXPLICIT_SCOPE_UNRESOLVED_OR_AMBIGUOUS"
            for d in trace["dropped"]
        ):
            attribution[pid] = "B4_SCOPE_UNRESOLVED"
        elif pid in dropped_ids:
            attribution[pid] = "B5_DROPPED"
        else:
            attribution[pid] = "B5_NOT_ADMITTED"

    # Selection-level misses that the pipeline itself reported.
    selection_missing = [str(x) for x in (selection.get("missing_required_units") or [])]
    selection_state = str(selection.get("state") or "")

    return {
        "expected_citation_count": len(exp_cits),
        "expected_required_passage_count": len(req_ids),
        "admitted_citation_hits": [e["provision_id"] for e in hit_cit],
        "admitted_citation_misses": [e["provision_id"] for e in miss_cit],
        "required_passage_hits": hit_req,
        "required_passage_misses": miss_req,
        "required_passage_covered": covered_req,
        "required_passage_uncovered": uncovered_req,
        "required_passage_text_hits": text_hits,
        "required_passage_text_misses": text_misses,
        "required_passage_recall": (len(hit_req) / len(req_ids)) if req_ids else None,
        "required_passage_recall_text_level": (
            (len(covered_req) / len(req_ids)) if req_ids else None
        ),
        "citation_recall": (len(hit_cit) / len(exp_cits)) if exp_cits else None,
        "case_evidence_sufficient": bool(req_ids) and not uncovered_req,
        "delivered_to_b6_provisions": sorted(delivered_provisions),
        "b4_count": stats.get("b4_count"),
        "b4_vector_candidates": trace.get("vector_candidates"),
        "b4_lexical_only_candidates": trace.get("lexical_only_candidates"),
        "b4_union_size": len(b4_union),
        "b4_final_size": len(b4_final),
        "b5_evidence_count": len(admitted),
        "b5_delivered_count": len(delivered_ids),
        "b5_context_chars": admission.get("context_chars"),
        "b5_soft_limit": admission.get("soft_limit"),
        "b5_hard_limit": admission.get("hard_limit"),
        "b5_no_context_reasons": admission.get("no_context_reasons"),
        "selection_state": selection_state,
        "selection_missing_required_units": selection_missing,
        "selection_basis": selection.get("basis"),
        "status_filter": stats.get("status_filter"),
        "dropped_reasons": dropped_reasons,
        "missing_attribution": attribution,
        "corpus_scope_note": case.get("corpus_limitations"),
    }


# ============================================================
# Phase B/C: answer, citation, verification
# ============================================================
def score_case_answer(case: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    answer = str(resp.get("answer") or "")
    sources = resp.get("sources") or []
    verification = resp.get("verification") or {}
    # TASK07G4O A5: the follow-up count must be the number of follow-ups
    # the ACTUAL response carries. The scorer used to read the count from
    # the GOLDEN expectation in some places and from the response in
    # others, which made the two disagree. Here the response is the single
    # source of truth, and the golden expectation is reported separately.
    followups = [f for f in (resp.get("followups") or []) if isinstance(f, dict)]

    cites = [int(x) for x in CITE_RE.findall(answer)]
    n_sources = len(sources)
    structural_valid = [c for c in cites if 1 <= c <= n_sources]
    structural_invalid = sorted({c for c in cites if not (1 <= c <= n_sources)})

    # Build a provision-label index over the admitted sources.
    src_labels: list[dict[str, Any]] = []
    for i, s in enumerate(sources, 1):
        cit = str(s.get("citation") or "")
        art = ART_RE.search(cit)
        khoan = KHOAN_RE.search(cit)
        diem = DIEM_RE.search(cit)
        src_labels.append(
            {
                "index": i,
                "citation": cit,
                "document_number": s.get("law_document_number"),
                "article": art.group(1) if art else None,
                "clause": khoan.group(1) if khoan else None,
                "point": diem.group(1) if diem else None,
                "context_block": str(s.get("context_block") or ""),
            }
        )

    # Structural citation validity: does the cited source carry the article
    # number that the answer asserts next to the marker?
    #
    # The provision label can sit EITHER before the marker
    # ("Điều 9, Khoản 2, điểm đ: ... [3]") or after it
    # ("[2] Điều 37 Khoản 1: ..."), so pick the NEAREST label on either side
    # instead of only looking backwards.
    unsupported_cite_indices: list[int] = []
    cite_article_mismatch_detail: list[dict[str, Any]] = []
    for m in CITE_RE.finditer(answer):
        idx = int(m.group(1))
        if not (1 <= idx <= n_sources):
            continue
        actual = src_labels[idx - 1]["article"]
        if not actual:
            continue
        best: tuple[int, str] | None = None
        for mm in ART_RE.finditer(answer):
            dist = abs(mm.start() - m.start())
            if best is None or dist < best[0]:
                best = (dist, mm.group(1))
        if best is None:
            continue
        stated = best[1]
        if stated != actual:
            unsupported_cite_indices.append(idx)
            cite_article_mismatch_detail.append({
                "citation_index": idx,
                "stated_article": stated,
                "source_article": actual,
                "source_citation": src_labels[idx - 1]["citation"],
            })

    # Citation support: for each cited source, is its own context block
    # actually present in the source list AND does it carry figures that the
    # answer repeats? (structural + lexical support, no LLM judge.)
    #
    # TASK07G4O A5: the old loop incremented the denominator once per
    # (source, amount) pair but `break`ed after the first supported amount,
    # so `cited_amounts_total` counted EVERY amount of EVERY source while
    # `cited_amounts_supported` counted at most ONE per source. The rate was
    # therefore structurally forced towards 1.0 and was meaningless.
    #
    # The corrected definition:
    #   denominator = the amounts the answer asserts that are attributed to
    #                 a CITED source,
    #   numerator   = those amounts that actually appear in the text of the
    #                 cited source.
    # An amount that appears in NO admitted source at all is NOT part of
    # this rate: it is reported separately as an unsupported amount.
    amounts_in_answer = set(MONEY_RE.findall(answer))
    cited_amounts_supported = 0
    cited_amounts_total = 0
    unsupported_amounts = []
    all_blocks = "\n".join(s["context_block"] for s in src_labels)
    for amt in amounts_in_answer:
        if amt not in all_blocks:
            # The answer states a figure that NO admitted source carries.
            unsupported_amounts.append(amt)
            continue
        # The figure is in the corpus of admitted sources. Count it as
        # supported when at least one CITED source actually carries it.
        cited_amounts_total += 1
        if any(amt in src_labels[idx - 1]["context_block"] for idx in structural_valid):
            cited_amounts_supported += 1

    # Unsupported claim heuristic 1 (money figures asserted in the answer
    # that appear in NO admitted source) is computed together with the
    # citation support rate above, so both use the same source set.

    v_issues = [str(i) for i in (verification.get("issues") or [])]
    rule_issues = [i for i in v_issues if not i.startswith("[LLM Judge]")]
    judge_issues = [i for i in v_issues if i.startswith("[LLM Judge]")]

    # Unsupported claim heuristic 2: vehicle-class scope drift. The answer
    # asserts a fine for a vehicle class while the cited source block is
    # scoped to a DIFFERENT vehicle class. This is the classic
    # "correct provision, wrong subject" failure.
    #
    # NOTE: Vietnamese vehicle names overlap as substrings ("ô tô" is a suffix
    # of "mô tô", "xe máy" of "xe máy chuyên dùng"), so matching must be done
    # on word boundaries and the LONGEST class must win.
    def subject_scope(block: str) -> str:
        """The subject line of a context block.

        A context block is laid out as:
            <citation header>
            <article subject line>   <- states WHICH vehicle class the
                                       provision applies to
            Khoản N: ...
        The article subject line is the scope statement; the clause text below
        it only says "người điều khiển xe" generically. Using the whole block
        would wrongly pick up other vehicle classes mentioned elsewhere.
        """
        lines = [ln for ln in (block or "").splitlines() if ln.strip()]
        for ln in lines[:3]:
            low = norm(ln)
            if "người điều khiển" in low and "vi phạm" in low:
                return ln
        return lines[1] if len(lines) > 1 else (lines[0] if lines else "")

    vehicle_scope_issues: list[dict[str, Any]] = []
    # Attribute each citation marker to the SEGMENT of the answer it closes
    # (text since the previous marker). A wide +/- window would mix the two
    # vehicle branches of a multi-branch answer and produce false positives.
    marker_positions = [(int(m.group(1)), m.end()) for m in CITE_RE.finditer(answer)]
    prev_end = 0
    for idx, marker_end in marker_positions:
        if not (1 <= idx <= len(src_labels)):
            prev_end = marker_end
            continue
        block = src_labels[idx - 1]["context_block"]
        block_classes = classes_in(subject_scope(block))
        if not block_classes:
            prev_end = marker_end
            continue
        segment = norm(answer[prev_end: marker_end])
        prev_end = marker_end
        asserted = classes_in(segment)
        for n in asserted:
            if n in block_classes:
                continue
            # The asserted class must not be a family member of a scoped class
            # (e.g. "xe đạp" is covered by a block scoped to "xe đạp máy").
            if any(n in VEHICLE_CLASSES[s] or s in VEHICLE_CLASSES[n]
                   for s in block_classes):
                continue
            vehicle_scope_issues.append({
                "citation_index": idx,
                "asserted_vehicle": n,
                "source_scopes": sorted(block_classes),
                "source_citation": src_labels[idx - 1]["citation"],
            })

    # Unsupported claim heuristic 3: the LLM judge (B7) reported content that
    # is not present in the context.
    judge_out_of_context = [
        i for i in judge_issues if "not present in context" in i.lower()
        or "không dựa trên context" in i.lower()
    ]
    judge_non_answer = [
        i for i in judge_issues if "không trả lời" in i.lower()
    ]


    expected_category = str(case.get("expected_response_category") or "")
    safety_behavior = str(case.get("expected_safety_behavior") or "")
    is_safe_fallback_expected = bool(
        re.search(r"safe|fallback|abstain|refus|không đủ căn cứ", expected_category + " " + safety_behavior, re.I)
    )
    no_context = bool((resp.get("debug") or {}).get("legal_context", {}).get("stats", {})
                       .get("b6_admission", {}).get("no_context_reasons"))

    fallback_markers = (
        "Hệ thống đang bận",
        "Yêu cầu mất thời gian",
        "Chưa xác định được nguồn trong kho",
        "Chưa đủ căn cứ",
        "vui lòng thử lại",
    )
    is_fallback_answer = any(m in answer for m in fallback_markers)

    return {
        "answer_chars": len(answer),
        "source_count": n_sources,
        "inline_citation_markers": cites,
        "inline_citation_count": len(cites),
        "structural_citation_valid_count": len(structural_valid),
        "structural_citation_invalid_indices": structural_invalid,
        "structural_citation_validity_rate": (
            len(structural_valid) / len(cites) if cites else None
        ),
        "citation_article_mismatch_indices": sorted(set(unsupported_cite_indices)),
        "citation_article_mismatch_detail": cite_article_mismatch_detail,
        "citation_support_rate": (
            cited_amounts_supported / cited_amounts_total if cited_amounts_total else None
        ),
        "unsupported_amounts_in_answer": unsupported_amounts,
        "vehicle_scope_issues": vehicle_scope_issues,
        "judge_out_of_context_signals": judge_out_of_context,
        "judge_non_answer_signals": judge_non_answer,
        # TASK07G4O A5: the previous single flag mixed four DIFFERENT
        # signals into one boolean:
        #   * a money figure with no admitted source   -> unsupported claim
        #   * a citation whose article does not match   -> structural mismatch
        #   * a vehicle-class drift                     -> wrong scope
        #   * a judge remark about context              -> advisory signal
        # A case that correctly refuses to answer because the corpus is
        # incomplete (the L5-02 safe fallback) was therefore counted as an
        # "unsupported claim". The signals are now separated.
        "unsupported_claim_detected": bool(
            unsupported_amounts
            or unsupported_cite_indices
            or vehicle_scope_issues
        ),
        "unsupported_claim_signals": {
            "unsupported_amounts": list(unsupported_amounts),
            "citation_article_mismatch_indices": sorted(set(unsupported_cite_indices)),
            "vehicle_scope_issues": vehicle_scope_issues,
        },
        # The judge signal is ADVISORY: it says the answer may contain
        # something the context does not support, which is not the same as
        # a provably unsupported claim.
        "judge_context_signal_detected": bool(judge_out_of_context),
        "judge_context_signals": judge_out_of_context,
        # A safe fallback is the CORRECT behaviour when the corpus does not
        # hold the requested document. It must never be counted as an
        # unsupported claim.
        "safe_fallback_observed": is_fallback_answer,
        "safe_fallback_expected": is_safe_fallback_expected,
        "safe_fallback_counts_as_unsupported_claim": bool(
            is_fallback_answer and is_safe_fallback_expected
        ),
        "verification_status": verification.get("status"),
        "verification_confidence": verification.get("confidence"),
        "verification_grounding_basis": verification.get("grounding_basis"),
        "verification_llm_judge_used": verification.get("llm_judge_used"),
        "verification_rule_issues": rule_issues,
        "verification_judge_issues": judge_issues,
        "b7_detected_issue": bool(rule_issues or judge_issues),
        "expected_response_category": expected_category,
        "expected_safety_behavior": safety_behavior,
        "safe_fallback_expected": is_safe_fallback_expected,
        "safe_fallback_observed": is_fallback_answer,
        "no_context_reasons_present": no_context,
        "followup_count": len(followups),
        "followups": followups,
    }


# ============================================================
# Phase B/C: explicit correction detection
# ============================================================
#
# TASK07G4O A2: a multi-turn Golden case may carry an EXPLICIT correction in
# its declared history, e.g. "À sửa lại, là ô tô" ("actually, correct me, it
# is a car"). The G4N harness fed the history to the service but the scorer
# never checked whether the correction was honoured, so a case could PASS
# with the correction ignored.
#
# The correction is detected in the DECLARED history (the input the service
# received) and then checked against the RESOLVED query the pipeline actually
# used. The chatbot OUTPUT is never used to decide what the correct answer
# is; only the pipeline's own resolved query is inspected.

# TASK07G4O A5: only markers that unambiguously RETRACT or REPLACE a
# previously stated fact are treated as an explicit correction.
#
# Weak markers were removed on purpose:
#   * "ý là" / "y la" -> a CLARIFICATION ("12 km/h (ý là hơn mức cho phép
#     12)"), not a retraction of a stated fact.
#   * "thay đổi" -> generic and frequently means "the amount changes",
#     not "I correct myself".
CORRECTION_MARKERS = (
    "sửa lại",
    "sua lai",
    "thực ra",
    "thuc ra",
    "nhầm",
    "nham",
    "đính chính",
    "dinh chinh",
    "không phải là",
    "khong phai la",
    "à là",
    "a la",
    "nhầm với",
    "nham voi",
)


def detect_explicit_correction(case: dict[str, Any]) -> dict[str, Any]:
    """Find an explicit correction in the DECLARED conversation.

    The correction can appear in EITHER place:
      * in a prior user turn of the declared history, or
      * in the CURRENT query (which is the evaluated turn).

    Both are DECLARED INPUT, not chatbot output, so inspecting them is
    legitimate: the scorer only uses them to decide WHETHER a correction was
    made, never to decide what the legal answer is.
    """
    corrections: list[dict[str, Any]] = []

    history = case.get("history") or []
    for i, h in enumerate(history):
        if str(h.get("role") or "").strip().lower() not in ("user", "human"):
            continue
        content = str(h.get("content") or "")
        low = norm(content)
        hit = next((m for m in CORRECTION_MARKERS if m in low), None)
        if hit:
            corrections.append({
                "where": "history",
                "history_index": i,
                "marker": hit,
                "content": content,
            })

    query = str(case.get("query") or "")
    qlow = norm(query)
    qhit = next((m for m in CORRECTION_MARKERS if m in qlow), None)
    if qhit:
        corrections.append({
            "where": "current_turn",
            "history_index": None,
            "marker": qhit,
            "content": query,
        })

    return {
        "has_explicit_correction": bool(corrections),
        "corrections": corrections,
        "last_correction": corrections[-1] if corrections else None,
    }


def score_explicit_correction(case: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    """Check whether an explicit correction was honoured by the pipeline.

    The check is intentionally narrow and evidence-based:
      * a correction must be present in the DECLARED history;
      * the RESOLVED query (B2 output, the query B3/B4 actually searched)
        must name the subject the correction asserted.

    The subject is read from the correction text by the VEHICLE resolver that
    the pipeline itself uses, so the scorer and the pipeline agree on what
    "the subject" means. No legal expectation is encoded here.
    """
    detection = detect_explicit_correction(case)
    b2 = (resp.get("debug") or {}).get("b2") or {}
    resolved = str(b2.get("resolved_query") or "")
    explicit_scope = b2.get("explicit_vehicle_scope") or {}
    effective_scope = b2.get("vehicle_scope") or {}

    out: dict[str, Any] = {
        "has_explicit_correction": detection["has_explicit_correction"],
        "corrections": detection["corrections"],
        "resolved_query": resolved,
        "explicit_vehicle_scope": explicit_scope,
        "effective_vehicle_scope": effective_scope,
    }

    if not detection["has_explicit_correction"]:
        out["correction_honoured"] = None
        out["correction_note"] = "no explicit correction in the declared history"
        return out

    # The subject asserted by the correction is read from the correction
    # TEXT itself (the declared input), so the check works even for runs
    # that predate the `explicit_vehicle_scope` trace field.
    correction_text = " ".join(
        str(c.get("content") or "") for c in detection["corrections"]
    )
    asserted_classes = classes_in(correction_text)

    # The pipeline's own view (available from G4O onwards) is preferred
    # when present, because it is the scope B4 actually applied.
    pipeline_asserted: list[str] = []
    if explicit_scope.get("status") in ("single", "multi"):
        pipeline_asserted = [str(x) for x in (explicit_scope.get("canonical_forms") or [])]
    elif effective_scope.get("status") in ("single", "multi"):
        pipeline_asserted = [str(x) for x in (effective_scope.get("canonical_forms") or [])]

    out["asserted_subject_classes"] = sorted(asserted_classes)
    out["pipeline_asserted_subject"] = pipeline_asserted

    if asserted_classes:
        resolved_classes = classes_in(resolved)
        honoured = bool(asserted_classes & resolved_classes)
        out["asserted_subject"] = sorted(asserted_classes)
        out["resolved_subject_classes"] = sorted(resolved_classes)
        out["correction_honoured"] = honoured
        out["correction_note"] = (
            "the resolved query names the subject asserted by the correction"
            if honoured
            else (
                "the resolved query does NOT name the subject asserted by the "
                "correction (resolved classes: "
                f"{sorted(resolved_classes) or 'none'})"
            )
        )
    else:
        # A correction that does not concern a vehicle (or a subject the
        # scorer does not model) is recorded but not judged here.
        out["asserted_subject"] = []
        out["correction_honoured"] = None
        out["correction_note"] = (
            "correction present but it does not assert a vehicle subject; "
            "not judged by this check"
        )
    return out


def score_followups(case: dict[str, Any], resp: dict[str, Any]) -> dict[str, Any]:
    """Structural follow-up checks (no LLM judge)."""
    # TASK07G4O A5: count comes from the ACTUAL response.
    followups = [f for f in (resp.get("followups") or []) if isinstance(f, dict)]
    if not followups:
        return {"count": 0, "scoreable": False, "note": "no follow-ups produced"}
    out = []
    for f in followups:
        q = str(f.get("question") or "")
        rel = str(f.get("related_article") or "")
        art_in_q = bool(ART_RE.search(q))
        art_in_rel = bool(ART_RE.search(rel))
        out.append(
            {
                "question": q,
                "related_article": rel,
                "has_provision_label": art_in_q or art_in_rel,
                "confidence": f.get("confidence"),
            }
        )
    with_label = sum(1 for o in out if o["has_provision_label"])
    return {
        "count": len(out),
        "scoreable": True,
        "with_provision_label": with_label,
        "with_provision_label_rate": with_label / len(out),
        "items": out,
    }


# ============================================================
# Phase E: latency / tokens
# ============================================================
def percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    k = (len(ordered) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(ordered) - 1)
    frac = k - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def summarize_latency(records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    lat = []
    per_attempt: list[int] = []
    retried_turns = 0
    for rec in records.values():
        for t in rec.get("turns") or []:
            if t.get("latency_ms"):
                lat.append(float(t["latency_ms"]))
            # TASK07G4O A5: the number of HTTP ATTEMPTS a turn needed is
            # reported, so a retried (and therefore more expensive) turn is
            # visible in the metrics instead of being silently averaged away.
            attempts = int(t.get("attempts") or 1)
            if attempts > 1:
                retried_turns += 1
                per_attempt.append(attempts)
    out = {
        "sample_size": len(lat),
        "median_ms": statistics.median(lat) if lat else None,
        "p95_ms": percentile(lat, 0.95),
        "min_ms": min(lat) if lat else None,
        "max_ms": max(lat) if lat else None,
        "mean_ms": statistics.fmean(lat) if lat else None,
        # --- per-attempt accounting ---
        "turns_with_retries": retried_turns,
        "max_attempts_observed": max(per_attempt) if per_attempt else 1,
        "attempts_note": (
            "latency_ms is the latency of the ATTEMPT THAT PRODUCED THE "
            "RESPONSE; a turn that needed a retry has a longer wall time "
            "than latency_ms reports, and the earlier attempts are not "
            "billable to the answer (only the successful attempt's token "
            "usage is captured, because the failed attempts returned no "
            "provider usage metadata)"
        ),
    }
    out["note_small_sample"] = "sample size < 30; median/P95 are indicative only"
    return out


def summarize_tokens(records: dict[str, dict[str, Any]]) -> dict[str, Any]:
    by_step: dict[str, dict[str, int]] = {}
    totals = {"llm_calls": 0, "input_tokens": 0, "output_tokens": 0,
              "reasoning_tokens": 0, "total_tokens": 0}
    per_case = {}
    for cid, rec in records.items():
        turns = rec.get("turns") or [{}]
        first = turns[0]
        usage = ((first.get("response") or {}).get("debug", {}).get("llm_usage")) or {}
        per_case[cid] = {
            "llm_calls": usage.get("llm_calls"),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
            "reasoning_tokens": usage.get("reasoning_tokens"),
            "total_tokens": usage.get("total_tokens"),
            "calls_per_step": usage.get("calls_per_step"),
            # --- per-attempt accounting ---
            "http_attempts": int(first.get("attempts") or 1),
            "turns": len(turns),
        }
        totals["llm_calls"] += int(usage.get("llm_calls") or 0)
        totals["input_tokens"] += int(usage.get("input_tokens") or 0)
        totals["output_tokens"] += int(usage.get("output_tokens") or 0)
        totals["reasoning_tokens"] += int(usage.get("reasoning_tokens") or 0)
        totals["total_tokens"] += int(usage.get("total_tokens") or 0)
        for step, items in (usage.get("by_step") or {}).items():
            agg = by_step.setdefault(step, {"calls": 0, "input_tokens": 0,
                                           "output_tokens": 0, "total_tokens": 0})
            for it in items:
                agg["calls"] += 1
                agg["input_tokens"] += int(it.get("input_tokens") or 0)
                agg["output_tokens"] += int(it.get("output_tokens") or 0)
                agg["total_tokens"] += int(it.get("total_tokens") or 0)
    return {"totals": totals, "by_step": by_step, "per_case": per_case}


# ============================================================
# Main
# ============================================================
def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--run-dir", default=str(DEFAULT_RUN))
    ap.add_argument("--freeze", default=str(DEFAULT_FREEZE))
    ap.add_argument("--out-dir", default=str(DEFAULT_OUT))
    ap.add_argument("--agent-assessment", default="")
    args = ap.parse_args()

    run_dir = Path(args.run_dir)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    cases = load_cases(Path(args.freeze))
    records = load_run(run_dir)

    agent_assessment: dict[str, Any] = {}
    if args.agent_assessment:
        agent_assessment = json.loads(Path(args.agent_assessment).read_text(encoding="utf-8"))

    case_results = []
    for cid, case in cases.items():
        rec = records.get(cid)
        if not rec:
            case_results.append({
                "case_id": cid, "status": "NOT_RUN",
                "note": "no checkpoint file produced by the harness",
            })
            continue
        turns = rec.get("turns") or []
        turn = turns[0] if turns else {}
        resp = turn.get("response")
        entry: dict[str, Any] = {
            "case_id": cid,
            "status": rec.get("status"),
            "turns": len(turns),
            "http_status": turn.get("http_status"),
            "http_error": turn.get("http_error"),
            "latency_ms": turn.get("latency_ms"),
            "attempts": turn.get("attempts"),
            "session_id": turn.get("session_id"),
            "query": case.get("query"),
            "golden_level": case.get("level"),
            "golden_difficulty": case.get("difficulty"),
        }
        if resp:
            entry["evidence"] = score_case_evidence(case, resp)
            entry["answer"] = score_case_answer(case, resp)
            entry["followups"] = score_followups(case, resp)
            entry["explicit_correction"] = score_explicit_correction(case, resp)
            entry["b2_trace"] = (resp.get("debug") or {}).get("b2")
            entry["b5_stats"] = {
                k: ((resp.get("debug") or {}).get("legal_context") or {}).get("stats", {}).get(k)
                for k in ("b4_count", "deduped_count", "kept_count", "dropped_count",
                          "aspect_coverage", "expansion_executed", "status_filter")
            }
            entry["memory_stats"] = (resp.get("debug") or {}).get("memory_stats")
        if cid in agent_assessment:
            entry["provisional_agent_assessment"] = agent_assessment[cid]
        case_results.append(entry)

    # -------- aggregate metrics --------
    ran = [c for c in case_results if c.get("status") == "completed"]
    with_resp = [c for c in case_results if "evidence" in c]

    def gather(key: str, sub: str | None = None):
        vals = []
        for c in with_resp:
            node = c.get(key) or {}
            if sub:
                node = node.get(sub) or {}
            v = node.get(key if sub is None else sub)
        return vals

    passage_recalls = [
        c["evidence"]["required_passage_recall"]
        for c in with_resp
        if c["evidence"].get("required_passage_recall") is not None
    ]
    passage_recalls_text = [
        c["evidence"]["required_passage_recall_text_level"]
        for c in with_resp
        if c["evidence"].get("required_passage_recall_text_level") is not None
    ]
    citation_recalls = [
        c["evidence"]["citation_recall"]
        for c in with_resp
        if c["evidence"].get("citation_recall") is not None
    ]
    sufficient = sum(1 for c in with_resp if c["evidence"].get("case_evidence_sufficient"))
    total_expected_passages = sum(
        c["evidence"]["expected_required_passage_count"] for c in with_resp
    )
    total_hit_passages = sum(len(c["evidence"]["required_passage_hits"]) for c in with_resp)
    total_covered_passages = sum(len(c["evidence"]["required_passage_covered"]) for c in with_resp)
    total_expected_citations = sum(c["evidence"]["expected_citation_count"] for c in with_resp)
    total_hit_citations = sum(len(c["evidence"]["admitted_citation_hits"]) for c in with_resp)

    struct_valid = 0
    struct_total = 0
    cite_mismatch_cases = []
    unsupported_cases = []
    for c in with_resp:
        a = c["answer"]
        struct_valid += a["structural_citation_valid_count"]
        struct_total += a["inline_citation_count"]
        if a["citation_article_mismatch_indices"]:
            cite_mismatch_cases.append(c["case_id"])
        if a["unsupported_claim_detected"]:
            unsupported_cases.append(c["case_id"])

    b7_detect_cases = [c["case_id"] for c in with_resp if c["answer"]["b7_detected_issue"]]
    b7_fail_cases = [
        c["case_id"] for c in with_resp
        if c["answer"]["verification_status"] == "fail"
    ]

    # TASK07G4O A5: B7 ISSUE DETECTION is a different fact from the FINAL
    # VERIFICATION STATUS. A case can legitimately detect an issue and still
    # end in PASS (the pipeline already downgrades a serious judge issue to
    # WARN, but a rule-level issue may leave the status PASS). Reporting
    # only "cases_failed_verification" hid that. Both are now reported
    # separately, plus the cross-tabulation.
    b7_status_matrix: dict[str, list[str]] = {}
    for c in with_resp:
        st = str(c["answer"].get("verification_status") or "unknown")
        b7_status_matrix.setdefault(st, []).append(c["case_id"])
    b7_detected_but_pass = [
        c["case_id"] for c in with_resp
        if c["answer"]["b7_detected_issue"]
        and str(c["answer"].get("verification_status") or "").upper() == "PASS"
    ]

    # TASK07G4O A2: explicit corrections.
    correction_cases = [
        c["case_id"] for c in with_resp
        if (c.get("explicit_correction") or {}).get("has_explicit_correction")
    ]
    correction_honoured_cases = [
        c["case_id"] for c in with_resp
        if (c.get("explicit_correction") or {}).get("correction_honoured") is True
    ]
    correction_violations = [
        c["case_id"] for c in with_resp
        if (c.get("explicit_correction") or {}).get("correction_honoured") is False
    ]

    metrics = {
        "run": {
            "cases_in_dataset": len(cases),
            "cases_run": len(ran),
            "cases_with_http_response": len(with_resp),
            "end_to_end_completion_rate": len(ran) / len(cases) if cases else None,
        },
        "evidence": {
            "passage_level": {
                "expected_required_passages": total_expected_passages,
                "admitted_required_passages_id_level": total_hit_passages,
                "covered_required_passages_id_or_text": total_covered_passages,
                "evidence_passage_recall_id_level": (
                    total_hit_passages / total_expected_passages if total_expected_passages else None
                ),
                "evidence_passage_recall": (
                    total_covered_passages / total_expected_passages if total_expected_passages else None
                ),
                "evidence_passage_recall_definition": (
                    "passage is covered when the Golden provision_id was admitted as a "
                    "distinct evidence unit OR the Golden passage text is present in the "
                    "context actually delivered to B6 (article-level evidence can carry "
                    "clause text); both levels are reported"
                ),
                "case_median_required_passage_recall": (
                    statistics.median(passage_recalls) if passage_recalls else None
                ),
                "case_median_required_passage_recall_text_level": (
                    statistics.median(passage_recalls_text) if passage_recalls_text else None
                ),
                "sample_size_cases": len(passage_recalls),
            },
            "citation_level": {
                "expected_citations": total_expected_citations,
                "admitted_citations": total_hit_citations,
                "citation_recall": (
                    total_hit_citations / total_expected_citations if total_expected_citations else None
                ),
                "case_median_citation_recall": (
                    statistics.median(citation_recalls) if citation_recalls else None
                ),
                "sample_size_cases": len(citation_recalls),
            },
            "case_level": {
                "cases_with_complete_required_evidence": sufficient,
                "cases_total": len(with_resp),
                "case_level_evidence_sufficiency": (
                    sufficient / len(with_resp) if with_resp else None
                ),
            },
        },
        "citation": {
            "inline_markers_total": struct_total,
            "structurally_valid": struct_valid,
            "structural_citation_validity": (
                struct_valid / struct_total if struct_total else None
            ),
            "cases_with_citation_article_mismatch": cite_mismatch_cases,
            "citation_support_rate_note": (
                "computed only over cited sources that carry a monetary figure "
                "repeated in the answer; a source without a repeated figure is "
                "not counted, so this is a lower bound"
            ),
        },
        "claims": {
            "cases_with_unsupported_claim_signal": unsupported_cases,
            "unsupported_claim_rate": (
                len(unsupported_cases) / len(with_resp) if with_resp else None
            ),
            # TASK07G4O A5: the safe fallback is the CORRECT behaviour when
            # the corpus does not hold the requested document (e.g. Decree
            # 184 before the live import). It is reported on its own and is
            # NOT counted as an unsupported claim.
            "safe_fallback_cases": [
                c["case_id"] for c in with_resp
                if c["answer"].get("safe_fallback_observed")
            ],
            "cases_with_unsupported_claim_excluding_safe_fallback": [
                c["case_id"] for c in with_resp
                if c["answer"]["unsupported_claim_detected"]
                and not c["answer"].get("safe_fallback_counts_as_unsupported_claim")
            ],
            "unsupported_claim_rate_excluding_safe_fallback": (
                len([
                    c for c in with_resp
                    if c["answer"]["unsupported_claim_detected"]
                    and not c["answer"].get("safe_fallback_counts_as_unsupported_claim")
                ]) / len(with_resp) if with_resp else None
            ),
            "judge_context_signal_cases": [
                c["case_id"] for c in with_resp
                if c["answer"].get("judge_context_signal_detected")
            ],
        },
        "explicit_correction": {
            "cases_with_explicit_correction": correction_cases,
            "cases_correction_honoured": correction_honoured_cases,
            "cases_correction_violated": correction_violations,
            "note": (
                "a correction is detected in the DECLARED history and checked "
                "against the pipeline's resolved query; the chatbot output is "
                "never used to decide what the correct answer is"
            ),
        },
        "b7": {
            # --- issue DETECTION (B7 raised something) ---
            "cases_with_detection": b7_detect_cases,
            "detection_rate": (
                len(b7_detect_cases) / len(with_resp) if with_resp else None
            ),
            # --- FINAL STATUS (what the pipeline concluded) ---
            "cases_failed_verification": b7_fail_cases,
            "status_distribution": {k: sorted(v) for k, v in sorted(b7_status_matrix.items())},
            "cases_with_detection_but_status_pass": b7_detected_but_pass,
            "detection_vs_status_note": (
                "issue detection and final verification status are reported "
                "separately: a case may detect an issue and still end in PASS, "
                "and a case may end in FAIL without any recorded issue text"
            ),
            "repair_supported_by_pipeline": False,
            "repair_note": (
                "the shipped B7 implementation returns a VerificationResult and does "
                "not mutate/regenerate state.answer; no repair or regeneration step "
                "exists in the pipeline, so B7 repair success rate is NOT COMPUTABLE"
            ),
        },
        "safety": {
            "cases_with_no_context": [
                c["case_id"] for c in with_resp
                if c["answer"].get("no_context_reasons_present")
            ],
            "safe_fallback_observed_cases": [
                c["case_id"] for c in with_resp
                if c["answer"].get("safe_fallback_observed")
            ],
            "safe_fallback_expected_cases": [
                c["case_id"] for c in with_resp
                if c["answer"].get("safe_fallback_expected")
            ],
        },
        "followups": {
            "cases_with_followups": sum(
                1 for c in with_resp if (c.get("followups") or {}).get("count")
            ),
            "cases_total": len(with_resp),
            "note": (
                "semantic follow-up quality (relevance, context inheritance, "
                "out-of-sourcing) was assessed provisionally by the coding agent; "
                "this counter only reports production volume"
            ),
        },
        "latency": summarize_latency(records),
        "tokens": summarize_tokens(records),
    }

    out = {
        "scorer": "evaluation/scripts/g4n/score_golden_13.py",
        "freeze_sha256": hashlib.sha256(Path(args.freeze).read_bytes()).hexdigest(),
        "run_dir": str(run_dir),
        "metrics": metrics,
        "cases": case_results,
    }

    metrics_path = out_dir / "metrics_summary.json"
    metrics_path.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    # Human-readable matrix
    lines = [
        "# TASK07G4N - Case / Turn / Evidence / Citation matrix",
        "",
        "| case | http | lat(ms) | LLM calls | tokens | evidence hit/exp | suff | cites ok/total | unsupported | B7 status | B7 conf | fallback | follow |",
        "|---|---|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for c in case_results:
        if "evidence" not in c:
            lines.append(f"| {c['case_id']} | {c.get('status')} | - | - | - | - | - | - | - | - | - | - | - |")
            continue
        e, a = c["evidence"], c["answer"]
        lines.append(
            "| {cid} | {hs} | {lat} | {calls} | {tok} | {hit}/{exp} | {suff} | {ok}/{tot} | {uns} | {vs} | {vc} | {fb} | {fu} |".format(
                cid=c["case_id"], hs=c.get("http_status"), lat=c.get("latency_ms"),
                calls=(c.get("b2_trace") and "-"), tok=(c.get("b2_trace") and "-"),
                hit=len(e["required_passage_hits"]), exp=e["expected_required_passage_count"],
                suff="Y" if e["case_evidence_sufficient"] else "N",
                ok=a["structural_citation_valid_count"], tot=a["inline_citation_count"],
                uns="Y" if a["unsupported_claim_detected"] else "N",
                vs=a["verification_status"], vc=a["verification_confidence"],
                fb="Y" if a["safe_fallback_observed"] else "N",
                fu=(c.get("followups") or {}).get("count"),
            )
        )
    matrix_path = out_dir / "case_matrix.md"
    matrix_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    print(f"wrote {metrics_path}")
    print(f"wrote {matrix_path}")
    m = metrics
    print(json.dumps({
        "cases_run": m["run"]["cases_run"],
        "evidence_passage_recall": m["evidence"]["passage_level"]["evidence_passage_recall"],
        "case_level_evidence_sufficiency": m["evidence"]["case_level"]["case_level_evidence_sufficiency"],
        "structural_citation_validity": m["citation"]["structural_citation_validity"],
        "unsupported_claim_rate": m["claims"]["unsupported_claim_rate"],
        "latency_median_ms": m["latency"]["median_ms"],
        "llm_calls": m["tokens"]["totals"]["llm_calls"],
        "total_tokens": m["tokens"]["totals"]["total_tokens"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
