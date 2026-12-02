"""Controlled B6 rendering for requests with a proven source structure."""
from __future__ import annotations

import re

from app.rag.granular import _BOUND, _MEASURE, _RANGE, _dependency_targets, _inside_band, _numerical_text, _quantity, _unit
from app.rag.steps.lexical import article_vehicle_group, canonical_phrases
from app.rag.steps.policy import ALCOHOL_TOPIC, alcohol_retrieval_topic
from app.rag.steps.vehicle_scope import scope_matches_group
from app.rag.verification_inputs import content_tokens, normalize
from app.rag.verification_rules import MONEY


_ADDITIONAL_SANCTION = re.compile(
    r"\bbị (trừ điểm giấy phép lái xe \d+ điểm|"
    r"tước quyền sử dụng giấy phép lái xe từ \d+ (?:tháng|năm) đến \d+ (?:tháng|năm))",
    re.I,
)
_RULE_TEXT = re.compile(r"\b(?:nghiêm cấm|không được|được phép|phải)\b", re.I)
_DIRECT_RULE_LEAD = re.compile(r"\b(?:các hành vi bị nghiêm cấm|hành vi bị cấm)\b", re.I)


def clarification_first(handoff, vehicle_scope):
    if (handoff.get("answer_request") == "personal_penalty"
            and "vehicle_type" in handoff.get("blocking_facts", ())
            and vehicle_scope.get("status") in (None, "absent")):
        if "vehicle_type" in handoff.get("unavailable_facts", ()):
            return "insufficient", "Chưa thể xác định mức phạt khi chưa rõ loại phương tiện."
        return "clarification_only", handoff.get("clarification_request") or (
            "Mức phạt phụ thuộc vào loại phương tiện. Bạn có thể cho biết loại xe đã sử dụng không?"
        )
    return None


def _local_article(evidence):
    meta = evidence.metadata
    indexed = meta.get("pinecone_meta") or {}
    ids = evidence.stable_id
    return (ids.document_id, meta.get("source_version") or indexed.get("source_version"),
            meta.get("source_json_sha256") or indexed.get("source_json_sha256"), ids.article_id)


def _segment(item, node):
    if node:
        return next((s["text"] for s in item["legal_segments"] if s["node_id"] == node), "")
    return ""


def _conclusion_evidence(evidence_to_send):
    for evidence, item in evidence_to_send:
        meta = evidence.metadata
        scope = meta.get("applicability") or {}
        if (item["state"] == "full" and scope.get("conclusion_allowed") is not False
                and not meta.get("written_effective_date_only")
                and meta.get("text_source") == "neo4j"):
            yield evidence, item


def _penalty_rows(evidence_to_send):
    for evidence, item in _conclusion_evidence(evidence_to_send):
        ids = evidence.stable_id
        meta = evidence.metadata
        if meta.get("evidence_role") != "direct" or not ids.point_id:
            continue
        paragraph = _segment(item, ids.clause_id)
        condition = _segment(item, ids.point_id)
        amount = MONEY.match(normalize(paragraph).removeprefix("phạt tiền "))
        if not amount or not condition or not all(_local_article(evidence)):
            continue
        if not re.fullmatch(r"đối với người điều khiển xe thực hiện một trong các hành vi vi phạm sau đây:",
                            normalize(paragraph).removeprefix("phạt tiền ")[amount.end():].strip()):
            continue
        yield evidence, item, paragraph, condition


def _linked_sanctions(direct, evidence_to_send):
    article = _local_article(direct)
    meta = direct.metadata
    clause = str(meta.get("clause_number") or "")
    point = str(meta.get("point_number") or "").casefold().strip(".)")
    for evidence, item in _conclusion_evidence(evidence_to_send):
        if evidence.metadata.get("evidence_role") != "supporting" or _local_article(evidence) != article:
            continue
        ids = evidence.stable_id
        passage = _segment(item, ids.point_id or ids.clause_id)
        sanction = _ADDITIONAL_SANCTION.search(passage)
        if (sanction and clause
                and not re.search(r"\b(?:đồng thời|trừ trường hợp|ngoại trừ|nếu)\b", passage, re.I)
                and _dependency_targets(passage[:sanction.start()]) & {(clause, point), (clause, "")}
                and passage[sanction.end():].strip() in {"", ".", ";"}):
            yield f"{sanction[1].capitalize()} [{item['citation_index']}]."


def _vehicle_penalty_rows(context, evidence_to_send):
    for row in _penalty_rows(evidence_to_send):
        group = article_vehicle_group(row[0].metadata.get("article_title") or "")
        if group and scope_matches_group(context.request.vehicle_scope, group):
            yield row


def _render_linked_penalty(context, evidence_to_send):
    handoff = context.request.grounding
    if (handoff.get("answer_request") not in {"penalty", "personal_penalty"}
            or handoff.get("blocking_facts") or handoff.get("measurement")
            or context.request.vehicle_scope.get("status") != "single"):
        return None
    query = context.request.resolved_query or context.request.original_query
    phrases = canonical_phrases(query, require_action=True)
    if len(phrases) != 1:
        return None
    phrase = phrases[0]
    matching = []
    for row in _vehicle_penalty_rows(context, evidence_to_send):
        condition = normalize(row[3])
        main_action = re.split(r"\b(?:trừ|ngoại trừ|trường hợp|nếu)\b", condition, maxsplit=1)[0]
        if phrase in main_action:
            matching.append(row)
    if len(matching) != 1:
        return None
    evidence, item, paragraph, condition = matching[0]
    if _MEASURE.search(_numerical_text(condition)):
        return None
    sanctions = " ".join(_linked_sanctions(evidence, evidence_to_send))
    if sanctions:
        amount = MONEY.search(paragraph).group(0)
        return ("direct", f"Trường hợp đối chiếu được từ nguồn hiện có:\n\n"
                f"- {condition.strip().rstrip('.;')}. **Phạt tiền {amount}** [{item['citation_index']}]. {sanctions}")
    return None


def _render_penalties(context, evidence_to_send):
    handoff = context.request.grounding
    if handoff.get("answer_request") != "personal_penalty" or context.request.vehicle_scope.get("status") != "single":
        return None
    # Use the same literal bounds understood by C2. Keep their original wording in the answer.
    missing = set(handoff.get("blocking_facts") or ())
    measure = handoff.get("measurement")
    reading = _MEASURE.fullmatch(measure or "")
    query = context.request.resolved_query or context.request.original_query
    topics = set(canonical_phrases(query))
    alcohol = (
        handoff.get("retrieval_topic") == ALCOHOL_TOPIC
        or "measured_alcohol_level" in missing
        or reading is not None and _unit(reading[2]) in {"mg/l", "mg/100ml"}
    )
    bounded = []
    matching = []
    for evidence, item, paragraph, condition in _vehicle_penalty_rows(context, evidence_to_send):
        normalized = _numerical_text(condition)
        bounds = [*(_RANGE.finditer(normalized)), *(_BOUND.finditer(normalized))]
        if not bounds:
            continue
        if alcohol:
            if alcohol_retrieval_topic(condition) != ALCOHOL_TOPIC:
                continue
        elif not topics.intersection(canonical_phrases(normalized[:min(bound.start() for bound in bounds)], require_action=True)):
            continue
        branch = (evidence, item, paragraph, condition)
        bounded.append(branch)
        if reading and _quantity(reading[1]) > 0 and _inside_band(measure, condition):
            matching.append(branch)
    if missing and missing - {"measured_alcohol_level", "alcohol_measurement_unit",
                              "alcohol_measurement_medium", "speed_excess"}:
        return None
    if not bounded or not missing and not measure:
        if missing and missing <= set(handoff.get("unavailable_facts") or ()):
            return "insufficient", "Chưa đủ căn cứ để xác định mức phạt từ các dữ kiện và nguồn hiện có."
        return None

    lines = []
    if missing:
        lines.append("Chưa thể xác định mức phạt cụ thể. Các trường hợp đối chiếu được từ nguồn hiện có:")
    elif len(matching) != 1:
        return ("insufficient", f"Chưa xác định được một trường hợp áp dụng duy nhất cho kết quả **{measure}** "
                "từ các đoạn nguồn hiện có.")
    else:
        lines.append(f"Với kết quả **{measure}**, trường hợp đối chiếu được từ nguồn hiện có:")
    missing_support = False
    for evidence, item, paragraph, condition in (bounded if missing else matching):
        amount = MONEY.search(paragraph).group(0)
        conditions = condition.strip().rstrip(".;")
        branch = f"- {conditions}. **Phạt tiền {amount}** [{item['citation_index']}]."
        supporting = " ".join(_linked_sanctions(evidence, evidence_to_send))
        lines.append(f"{branch} {supporting}".rstrip())
        missing_support |= not supporting
    if missing_support:
        lines.extend(("", "Các dòng chỉ nêu mức tiền chưa đủ căn cứ để kết luận về chế tài khác."))
    clarification = handoff.get("clarification_request")
    if missing - set(handoff.get("unavailable_facts") or ()) and clarification:
        lines.extend(("", clarification))
    return "conditional" if missing else "direct", "\n".join(lines)


def _render_rule_lookup(context, evidence_to_send):
    if context.request.intent != "rule_lookup" or context.request.grounding.get("answer_request") not in {
        "permission", "prohibition", "duty",
    }:
        return None
    penalized = []
    has_penalty_evidence = False
    other_evidence = False
    topics = content_tokens(context.request.resolved_query or context.request.original_query)
    for evidence, item in _conclusion_evidence(evidence_to_send):
        ids = evidence.stable_id
        segment = _segment(item, ids.point_id or ids.clause_id or ids.article_id)
        parent = _segment(item, ids.clause_id)
        if not segment:
            continue
        if parent.lower().startswith("phạt tiền ") or segment.lower().startswith("phạt tiền "):
            has_penalty_evidence = True
            if segment != parent and len(content_tokens(segment) & topics) >= 2:
                penalized.append((item, segment))
            continue
        other_evidence = True
        title = str(evidence.metadata.get("article_title") or "")
        if (len(content_tokens(segment) & topics) >= 2
                and (_RULE_TEXT.search(segment) or _DIRECT_RULE_LEAD.search(title))):
            # Existing generation is still available for actually admitted rule passages.
            return None
    if not penalized:
        if has_penalty_evidence and not other_evidence:
            return "insufficient", "Chưa có căn cứ trực tiếp trong các nguồn hiện có để xác định quy định được hỏi."
        return None
    item, condition = next(((item, text) for item, text in penalized if "chưa vượt quá" in text.lower()),
                           penalized[0])
    rule = {"permission": "mức hoặc trường hợp được phép", "prohibition": "phạm vi điều cấm",
            "duty": "phạm vi nghĩa vụ"}[context.request.grounding["answer_request"]]
    condition = condition.strip().rstrip(".;")
    return ("partial", f"Chưa có căn cứ trực tiếp để xác định {rule}. "
            f"Nguồn hiện có quy định xử phạt hành vi sau: {condition} [{item['citation_index']}]. "
            "Căn cứ xử phạt này chỉ chứng minh trường hợp được nêu.")


def render_admitted_answer(context, evidence_to_send):
    return (_render_rule_lookup(context, evidence_to_send)
            or _render_penalties(context, evidence_to_send)
            or _render_linked_penalty(context, evidence_to_send))
