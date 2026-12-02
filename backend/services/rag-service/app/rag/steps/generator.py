"""
B6 - LLM Generation (Groq).

Input: câu hỏi gốc + context từ B5 + lịch sử hội thoại + optional LegalContext.
Output: câu trả lời tự nhiên có trích dẫn.

Cải tiến so với bản cũ:
  P0: Sửa history reordering bug (logic insert sai thứ tự)
  P1: Token-aware truncation theo evidence boundaries (không cắt giữa điều luật)
  P2: Error handling chi tiết (LLM timeout vs rate-limit vs parse error)
  P3: Tích hợp LegalContext để biết evidence nào bị dropped
  P4: Enhanced anti-hallucination prompt
"""
from __future__ import annotations

import logging
import re
import time
from typing import TYPE_CHECKING, Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.rag.prompts.generator import SYSTEM_ANSWER_GENERATION
from app.rag.admission import admit, no_context_message
from app.rag.answer_strategy import clarification_first, render_admitted_answer
from app.rag.evidence_integrity import legal_segments
from app.rag.grounding import CLARIFICATION_SOURCE_LIMIT, FACT_LABELS
from app.rag.groq_rate_limit import LLMRateLimited

if TYPE_CHECKING:
    from app.rag.schemas.legal_context import LegalContext

log = logging.getLogger("rag-service")

# ============================================================
# CONSTANTS & FALLBACK MESSAGES
# ============================================================
NO_CONTEXT_MSG = (
    "Xin lỗi, tôi không tìm thấy thông tin pháp luật liên quan để trả lời câu hỏi này. "
    "Bạn có thể diễn đạt lại bằng các thuật ngữ pháp lý cụ thể hơn không?"
)

LLM_ERROR_MSG = (
    "Xin lỗi, hệ thống đang gặp sự cố khi xử lý câu hỏi của bạn. "
    "Vui lòng thử lại sau vài phút."
)

# Giới hạn soft (tính theo chars, approx ~1500-2000 tokens cho tiếng Việt).
# Dùng cho fallback khi không có LegalContext để truncate theo evidence.
SOFT_CONTEXT_LIMIT = 6000

# Giới hạn hard (chars) - LLM Groq 128k context có thể chứa ~50k-60k chars.
HARD_CONTEXT_LIMIT = 15000

# Giới hạn history (tối đa 3 cặp user/assistant = 6 msg)
MAX_HISTORY_PAIRS = 3
MAX_HISTORY_CHARS = 2000  # Soft cap cho history text


# ============================================================
# CONTEXT TRUNCATION STRATEGIES
# ============================================================

def _build_context_from_evidence(
    evidence: list[dict[str, Any]],
    max_chars: int = SOFT_CONTEXT_LIMIT,
) -> tuple[str, list[str]]:
    """
    Build context string từ evidence list, truncate theo evidence boundaries.

    Mỗi evidence được gắn header đánh số dạng `[N]` (N = 1-based, khớp với
    thứ tự `sources[]` mà API trả về) → LLM có thể trích dẫn inline bằng
    `[N]`, và frontend render được citation chip tương tác.

    Args:
        evidence: list of evidence dicts với field 'context_block'
        max_chars: soft limit cho context

    Returns:
        (context_string, dropped_evidence_ids)
    """
    if not evidence:
        return "", []

    blocks: list[str] = []
    dropped_ids: list[str] = []
    total_chars = 0

    for idx, ev in enumerate(evidence, start=1):
        block_text = ev.get("context_block", "")
        ev_id = ev.get("evidence_id", "")
        # Header đánh số để LLM trích dẫn inline [N].
        header = f"[{idx}]"

        # Nếu thêm block này vượt hard limit → drop
        if total_chars + len(block_text) > HARD_CONTEXT_LIMIT:
            if ev_id:
                dropped_ids.append(ev_id)
            continue

        # Nếu vượt soft limit → check xem có nên thêm không
        if total_chars + len(block_text) > max_chars:
            # Thêm header của evidence cuối cùng (ít nhất user biết còn có điều này)
            remaining_budget = max_chars - total_chars
            if remaining_budget > 100:  # Đủ chỗ cho header
                truncated = f"{header} " + block_text[:remaining_budget] + "\n[...còn tiếp...]"
                blocks.append(truncated)
                total_chars += len(truncated)
            if ev_id:
                dropped_ids.append(ev_id)
            continue

        blocks.append(f"{header} {block_text}")
        total_chars += len(block_text)

    # Join với separator
    context = "\n\n---\n\n".join(blocks) if blocks else ""
    return context, dropped_ids


def _build_history_text(
    history: list[dict[str, str]] | None,
    current_question: str = "",
) -> str:
    """Keep recent complete messages in chronological order within the history budget."""
    if not history:
        return ""
    
    current = current_question.split()
    lines: list[str] = []
    for msg in reversed(history):
        role = str(msg.get("role", "")).strip().lower()
        content = str(msg.get("content", "")).strip()
        
        if not content or (role == "user" and content.split() == current):
            continue
        
        if role == "user":
            lines.append(f"Người dùng: {content}")
        elif role == "assistant":
            lines.append(f"Trợ lý pháp lý: {content}")
        else:
            # Fallback cho role không xác định
            lines.append(f"[{role}]: {content}")
        if len(lines) == MAX_HISTORY_PAIRS * 2:
            break

    result = "\n".join(reversed(lines))
    if len(result) <= MAX_HISTORY_CHARS:
        return result

    notice = "[...lịch sử còn tiếp...]"
    remaining = MAX_HISTORY_CHARS - len(notice)
    kept = []
    for line in lines:  # Newest first; an oversized message cannot displace a recent fact.
        cost = len(line) + 1
        if cost <= remaining:
            kept.append(line)
            remaining -= cost
    return "\n".join([notice, *reversed(kept)])


def _amendment_notes(evidence_to_send):
    """Resolve declared graph edges against the numbered text in this request."""
    exact, embedded = {}, {}
    for ev, item in evidence_to_send:
        owner = ev.stable_id.document_id
        if not owner or ev.metadata.get("text_source") == "pinecone_metadata":
            continue
        unit = ev.stable_id.point_id or ev.stable_id.clause_id or ev.stable_id.article_id
        segments = ev.metadata.get("raw_legal_segments") or legal_segments(ev.metadata)
        for segment in segments:
            node = segment.get("node_id")
            text = (segment.get("text") or "").strip()
            if not node or segment.get("kind") == "ArticleOpening" or not text or text not in item["text"]:
                continue
            candidates = exact if node == unit else embedded
            candidates.setdefault((owner, node), item["citation_index"])
    endpoints = {**embedded, **exact}

    relations = {}
    for ev, _ in evidence_to_send:
        for edge in ev.metadata.get("amendment_context") or []:
            if not isinstance(edge, dict) or not edge.get("type"):
                continue
            source = endpoints.get((edge.get("source_document_id"), edge.get("source_id")))
            target = endpoints.get((edge.get("target_document_id"), edge.get("target_id")))
            if source and target and source != target:
                relations.setdefault(f"Nguồn {source} → {edge['type']} → Nguồn {target}")
    return list(relations)


def _local_dependency_notes(evidence_to_send) -> list[str]:
    """Present the C2 links only when both operative segments were admitted."""
    from app.rag.granular import _dependency_targets

    direct, supporting = [], []
    for ev, item in evidence_to_send:
        meta = ev.metadata
        role = meta.get("evidence_role")
        if role not in {"direct", "supporting"}:
            continue
        scope = meta.get("applicability") or {}
        if item["state"] != "full" or scope.get("conclusion_allowed") is False:
            continue
        ids = ev.stable_id
        indexed = meta.get("pinecone_meta") or {}
        article = (
            ids.document_id,
            meta.get("source_version") or indexed.get("source_version"),
            meta.get("source_json_sha256") or indexed.get("source_json_sha256"),
            ids.article_id,
        )
        node = ids.point_id or ids.clause_id
        segment = next((s["text"] for s in item["legal_segments"] if s["node_id"] == node), "")
        index = item["citation_index"]
        if role == "supporting":
            supporting.append((index, article, _dependency_targets(segment) if all(article) else set()))
        elif segment and all(article):
            clause = str(meta.get("clause_number") or "")
            point = str(meta.get("point_number") or "").casefold().strip(".)")
            if clause:
                direct.append((index, article, {(clause, point), (clause, "")}))

    notes = []
    for index, article, targets in supporting:
        matching = [f"[{i}]" for i, key, addresses in direct if key == article and targets & addresses]
        if matching:
            notes.append(f"Nguồn hỗ trợ [{index}] chỉ ghép với đúng nhánh được dẫn chiếu tại "
                         f"{', '.join(matching)}. Giữ nguyên điều kiện của mỗi nhánh.")
        else:
            notes.append(f"Nguồn hỗ trợ [{index}] chưa nối được với nhánh trực tiếp đã gửi. "
                         "Không dùng nguồn này để bổ sung chế tài cho trường hợp được hỏi.")
    return notes


# Match only free-standing requests. Keep cited text and substantive sentences intact.
_CLARIFICATION_REQUEST = re.compile(
    r"(?:để [^.!?]+,\s*)?(?:bạn\s+(?:có thể\s+)?(?:cho (?:mình |tôi )?biết|cung cấp|xác nhận)|"
    r"(?:xin|vui lòng)\s+(?:bạn\s+)?(?:cho (?:mình |tôi )?biết|cung cấp|xác nhận))\b",
    re.I,
)
_FACT_REQUEST_TERMS = {
    "vehicle_type": ("phương tiện", "loại xe", "xe gì", "xe nào"),
    "measured_alcohol_level": ("kết quả đo", "số đo", "đo được bao nhiêu", "nồng độ cồn"),
    "speed_excess": ("vượt quá tốc độ", "vượt bao nhiêu", "mức vượt", "km/h"),
}


def _render_clarification(answer: str, handoff: dict, classification: dict) -> str:
    blocking = set(classification.get("blocking") or [])
    if not blocking:
        return answer.strip()
    unavailable = set(handoff.get("unavailable_facts") or []) & blocking
    askable = {fact for fact in blocking - unavailable if fact in FACT_LABELS}
    clarification = handoff.get("clarification_request") or ""
    if clarification and not unavailable and clarification in answer:
        return answer.strip()

    covered, parts = set(), []
    for line in answer.splitlines():
        candidate = line.strip().lstrip("-* ").casefold()
        if ("[" not in candidate and candidate.endswith("?") and candidate.count("?") == 1
                and _CLARIFICATION_REQUEST.match(candidate)
                and not re.search(r"[.!?]\s", candidate)):
            facts = {fact for fact in blocking if any(
                term in candidate for term in _FACT_REQUEST_TERMS.get(fact, (FACT_LABELS.get(fact, ""),))
                if term
            )}
            if facts and facts <= unavailable:
                continue
            if facts and facts <= askable:
                if facts <= covered:
                    continue
                covered.update(facts)
        parts.append(line)

    body = "\n".join(parts).strip()
    if askable and not covered and clarification:
        return "\n\n".join(filter(None, (body, clarification)))
    missing = [FACT_LABELS[fact] for fact in classification["blocking"]
               if fact in askable - covered][:4]
    if missing:
        question = f"Để xác định trường hợp áp dụng, bạn có thể cho biết {' và '.join(missing)} không?"
        return "\n\n".join(filter(None, (body, question)))
    if not body and unavailable:
        return " ".join(filter(None, (CLARIFICATION_SOURCE_LIMIT, clarification)))
    return body


def _application_notes(context: LegalContext, items_to_send) -> list[str]:
    """Describe only the provisions selected by this invocation of admit()."""
    receipt = context.stats["b6_admission"]
    selection = context.stats.get("selection") or {}
    hints = (context.request.retrieval_policy.get("missing_facts")
             or receipt.get("missing_facts") or selection.get("missing_facts"))
    notes = []
    if isinstance(hints, list):
        labels = dict.fromkeys(h.strip() for h in hints if isinstance(h, str) and 0 < len(h.strip()) <= 120)
        if labels:
            notes.append("Tình tiết B2 gợi ý kiểm tra: " + ", ".join(list(labels)[:12]))

    # TASK07G4O A3 - the grounding handoff.
    # The handoff tells B6 which facts are still missing, which of them
    # BLOCK the conclusion, and that a missing fact means a conditional
    # answer or a clarification request, never a guess. Without it B6
    # invented a fine amount that no cited provision supported.
    handoff = context.request.grounding if hasattr(context.request, "grounding") else None
    if isinstance(handoff, dict):
        instructions = str(handoff.get("instructions") or "").strip()
        if instructions:
            notes.append(instructions)
        clarification = str(handoff.get("clarification_request") or "").strip()
        classification = context.request.missing_fact_classification
        blocking = classification.get("blocking") or []
        unavailable = set(handoff.get("unavailable_facts") or [])
        if "vehicle_type" in blocking:
            notes.append("Chưa biết loại phương tiện: chỉ giải thích ngắn vì sao chưa thể xác định. "
                         "Không mặc định xe, liệt kê khung cho các xe hoặc lập bảng nếu người dùng không yêu cầu so sánh. "
                         "Chỉ sau khi biết đối tượng mới trình bày quy định chung hoặc trường hợp có căn cứ trước khi áp dụng.")
        if unavailable:
            labels = ", ".join(FACT_LABELS[fact] for fact in blocking if fact in unavailable)
            notes.append(f"Người dùng đã xác nhận chưa có dữ kiện: {labels}. Không hỏi lại. "
                         "Khi đã biết đối tượng, trình bày đủ các nhánh có căn cứ dưới dạng điều kiện, "
                         "không suy ra một hành vi khác hoặc kết luận mức phạt cá nhân.")
        elif blocking and "vehicle_type" not in blocking:
            notes.append("Nếu có nguồn liên quan, trình bày quy định chung hoặc trường hợp có căn cứ trước, "
                         "giữ điều kiện và ngoại lệ; nêu ngắn phần còn thiếu căn cứ.")
        elif classification.get("confirmed"):
            notes.append("Dùng dữ kiện đã xác nhận và đính chính mới nhất. Nếu đủ căn cứ, "
                         "trả lời đúng trường hợp được hỏi và không hỏi lại dữ kiện đã biết.")
        if clarification and blocking and set(blocking) - unavailable:
            notes.append("Hệ thống sẽ nối một câu hỏi làm rõ sau phần trả lời. Không viết câu hỏi làm rõ "
                         "hoặc lặp lại lời dẫn sau trong nội dung chính: " + clarification)
        elif clarification and not blocking:
            notes.append("Nếu không đủ căn cứ để kết luận, hãy hỏi lại người dùng: " + clarification)
    if receipt["required_coverage"]["state"] == "INCOMPLETE":
        notes.append("Một số đoạn cần đối chiếu chưa có trong căn cứ được cung cấp.")

    # --- TASK07G4O A4: the requested documents that are NOT in the corpus ---
    #
    # When the user asks for a consolidation that spans several documents
    # and one of them has not been imported yet, B6 must:
    #   * answer with the sources that ARE present, and
    #   * state explicitly that the consolidation is INCOMPLETE and name the
    #     missing document.
    #
    # It must NOT present the partial result as the requested "bản hợp nhất",
    # and it must NOT guess the content of the missing document.
    missing_docs = (context.stats.get("missing_document_references") or [])
    if missing_docs:
        names = []
        for ref in missing_docs:
            literal = str((ref or {}).get("literal") or "").strip()
            if literal and literal not in names:
                names.append(literal)
        if names:
            notes.append(
                "CẢNH BÁO PHẠM VI CĂN CỨ: yêu cầu của người dùng có nhắc tới "
                + ", ".join(names)
                + " nhưng văn bản đó KHÔNG có trong kho dữ liệu hiện tại. "
                "Hãy trả lời dựa trên các văn bản ĐANG có trong căn cứ được cung cấp, "
                "nêu rõ đây chỉ là phần đối chiếu được, chưa phải bản hợp nhất đầy đủ, "
                "và không suy đoán nội dung của văn bản còn thiếu."
            )
    missing_aspects = receipt["required_coverage"].get("missing_aspects") or []
    for ma in missing_aspects[:6]:
        desc = ma.get("text") if isinstance(ma, dict) else str(ma)
        reason_code = ma.get("reason", "MISSING_EVIDENCE") if isinstance(ma, dict) else "MISSING_EVIDENCE"
        notes.append(
            f"Thiếu căn cứ cho ý hỏi ({reason_code}): {desc[:180]} — không dùng căn cứ của ý khác để suy diễn thay thế."
        )

    by_id = {ev.evidence_id: ev for ev in context.evidence}
    evidence_to_send = [(by_id[item["evidence_id"]], item) for item in items_to_send]
    notes.extend(_local_dependency_notes(evidence_to_send))
    from app.rag.selection import rendered_units

    addresses = {}
    verified_edges = {}
    for ev, item in evidence_to_send:
        for key in rendered_units({**ev.metadata, "context_block": item["text"]}):
            addresses.setdefault(key[:2], item["citation_index"])
        for passage in ev.metadata.get("amendment_passages") or []:
            edge = passage.get("verified_edge")
            if edge:
                verified_edges[tuple(edge.values())] = edge
    for edge in verified_edges.values():
        source = addresses.get((edge["source_document_id"], edge["source_id"]))
        target = addresses.get((edge["target_document_id"], edge["target_id"]))
        if source and target and source != target:
            kind = edge.get("proof_kind")
            scope_note = " Thao tác chỉ giới hạn ở cụm từ ghi trong nguồn." if kind in {"REPLACE_PHRASE", "REMOVE_PHRASE"} else ""
            notes.append(f"Quan hệ đã đối chiếu giữa nguồn [{source}] và [{target}]: {edge['type']}."
                         f"{scope_note} Quan hệ bãi bỏ một sửa đổi không tự chứng minh quy định cũ được khôi phục.")
    from app.rag.grounding_checks import legal_passages, plate_conduct_in_scope, plate_registration_mismatch

    query = context.request.resolved_query or context.request.original_query
    if plate_registration_mismatch(query) and not any(
        plate_conduct_in_scope(ev.metadata, legal_passages(ev.metadata, item["text"]), query)
        for ev, item in evidence_to_send
    ):
        notes.append("Chưa có điểm/khoản trực tiếp về biển đăng ký không khớp cho đúng loại xe trong căn cứ gửi đi. "
                     "Không suy ra mức phạt hay biện pháp tịch thu từ quy định kiểm định hoặc cập nhật hồ sơ.")
    trace = (context.stats.get("retrieval_trace") or {}).get("amendment_lookup") or {}
    if (trace.get("relationship_proof_missing") or receipt["required_coverage"].get("missing_source_roles")
            or re.search(r"\bhợp nhất\b", query, re.I)):
        notes.append(
            "LƯU Ý PHẠM VI ĐỐI CHIẾU: Chỉ đối chiếu các đoạn đã nhận. Chưa đủ căn cứ cho toàn bộ chuỗi sửa đổi, bãi bỏ hoặc bản hợp nhất đầy đủ. "
            "KHÔNG đặt tiêu đề 'Bản hợp nhất' hay tuyên bố hợp nhất đầy đủ; hãy nêu rõ giới hạn kho dữ liệu ngay ở phần mở đầu, "
            "trích dẫn đầy đủ mọi điều khoản bãi bỏ và ngoại lệ hiệu lực lùi ngày có trong nguồn. "
            "Việc thiếu nguồn không chứng minh một quy định không tồn tại."
        )
    full_trace = context.stats.get("retrieval_trace") or {}
    if full_trace.get("transitional_source_ids"):
        notes.append(
            "LƯU Ý QUY ĐỊNH CHUYỂN TIẾP: trình bày riêng từng giai đoạn chuyển tiếp theo đúng văn bản và mốc hiệu lực của văn bản đó "
            "(không gộp nhánh riêng của văn bản mới vào danh sách khoản của điều luật thuộc văn bản cũ); "
            "trích dẫn đầy đủ các nguồn quy định hiệu lực và bãi bỏ điều luật được dẫn chiếu có trong danh sách nguồn đã gửi; "
            "giữ đúng từng số khoản được liệt kê trong nguồn (không gộp các số bị bỏ qua thành một dãy liên tiếp) và không tự thêm yêu cầu 'phải đổi ngay / xin cấp lại ngay' nếu nguồn không quy định. "
            "Hỏi đủ các dữ kiện còn thiếu quyết định áp dụng: ngày cấp giấy phép (đối chiếu từng mốc hiệu lực), loại xe/lực lượng và nhiệm vụ thực tế, và mức độ phù hợp của giấy phép với quy định mới."
        )
    as_of_dates = sorted({
        str((ev.metadata.get("applicability") or {}).get("as_of_date") or "").strip()
        for ev, _ in evidence_to_send
        if isinstance(ev.metadata.get("applicability"), dict)
        and ev.metadata["applicability"].get("conclusion_allowed") is False
        and ev.metadata["applicability"].get("as_of_date")
    })
    if as_of_dates:
        notes.append(
            f"LƯU Ý MỐC THỜI ĐIỂM ({', '.join(as_of_dates)}): BẮT BUỘC NÊU GIỚI HẠN KHO DỮ LIỆU NGAY Ở ĐOẠN ĐẦU TIÊN trước mọi kết luận. "
            "Các nguồn chỉ dùng để đối chiếu nguyên văn phản ánh nội dung ghi trong văn bản thuộc kho dữ liệu tại mốc hiệu lực của văn bản đó; "
            "kho hiện tại có thể thiếu văn bản chuyển giao thẩm quyền/tổ chức bộ máy hoặc văn bản sửa đổi ngoài kho tại mốc ngày hỏi. "
            "TUYỆT ĐỐI KHÔNG mở đầu hoặc kết luận khẳng định chắc chắn cơ quan/quy định áp dụng thực tế tại ngày hỏi; "
            "sau khi nêu giới hạn ở đầu câu trả lời, chỉ trình bày nguyên văn của nguồn (giữ đủ ngoại lệ và dẫn cả nguồn ngày hiệu lực nếu được cung cấp)."
        )
    combined_sent_text = "\n".join(str(item.get("text") or "") for _, item in evidence_to_send).lower()
    if "thời hiệu xử phạt" in combined_sent_text and "thời hạn sử dụng kết quả" in combined_sent_text:
        notes.append(
            "LƯU Ý CÔNG THỨC THỜI HẠN: phân biệt rõ 'thời hiệu xử phạt' với 'thời hạn sử dụng kết quả' "
            "(tính từ thời điểm phương tiện/thiết bị ghi nhận được kết quả cho đến hết ngày cuối cùng của thời hiệu xử phạt vi phạm hành chính). "
            "TUYỆT ĐỐI KHÔNG rút gọn hay viết lại thành 'trong vòng 1 năm kể từ thời điểm ghi hình/quay'. "
            "Nêu rõ muốn xác định ngày hết hạn cụ thể hoặc kết luận kết quả đủ điều kiện xử phạt cần thêm dữ kiện vụ việc (thời điểm hành vi, thời điểm ghi nhận, trốn tránh/cản trở, đã có quyết định xử phạt hay chưa) và quy định tính thời hiệu theo Luật Xử lý vi phạm hành chính ngoài kho."
        )
    distinct_docs = {
        ev.stable_id.document_id
        for ev, _ in evidence_to_send
        if ev.stable_id and ev.stable_id.document_id
    }
    has_repeal_clause = "bãi bỏ" in combined_sent_text
    has_amendment_clause = (
        "sửa đổi, bổ sung" in combined_sent_text
        or any(ev.metadata.get("amendment_passages") for ev, _ in evidence_to_send)
    )
    if len(distinct_docs) >= 2 and has_repeal_clause and has_amendment_clause:
        notes.append(
            "LƯU Ý CHUỖI SỬA ĐỔI – BÃI BỎ NHIỀU GIAI ĐOẠN: các nguồn đã gửi chứa nhiều giai đoạn kế tiếp (nguyên văn gốc → sửa đổi trung gian → bãi bỏ/sửa đổi tiếp theo). "
            "Hãy trình bày đủ tất cả các giai đoạn có trong nguồn kèm trích dẫn rõ điều khoản bãi bỏ và ngoại lệ hiệu lực lùi ngày; "
            "phân biệt nguyên văn gốc với chuyển giao thẩm quyền ngoài kho nếu thiếu văn bản tổ chức bộ máy; "
            "đối chiếu trực tiếp nguyên văn giữa các phiên bản để ghi đúng mục 'giữ nguyên' và mục 'bổ sung mới'; "
            "giải thích đúng việc bãi bỏ điều khoản sửa đổi trung gian khi văn bản mới ban hành điều khoản sửa đổi thay thế."
        )
    for ev, item in evidence_to_send:
        meta = ev.metadata
        scope = meta.get("applicability")
        if not isinstance(scope, dict):
            scope = {}
        fields = (
            ("văn bản", meta.get("law_document_number")), ("tên", meta.get("law_title")),
            ("cơ quan", meta.get("law_issuing_authority")), ("ban hành", meta.get("law_date_enacted")),
            ("hiệu lực từ", ev.effective_from or meta.get("law_date_effective")),
            ("hiệu lực đến", ev.effective_to),
            ("hiệu lực điều khoản", scope.get("provision_state")),
            ("ngày đối chiếu", scope.get("as_of_date")),
            ("vai trò nguồn", meta.get("source_role")),
            ("giới hạn quyền nguồn", meta.get("capability_restriction")),
        )
        details = [f"{label}: {value}" for label, value in fields
                   if isinstance(value, str) and 0 < len(value.strip()) <= 300]
        if meta.get("written_effective_date_only"):
            details.append("chỉ ghi nhận ngày hiệu lực/giới hạn viết trong văn bản, không kết luận hiệu lực pháp lý thực tế")
        if scope.get("conclusion_allowed") is False:
            details.append("chỉ đối chiếu nội dung, chưa thể kết luận áp dụng")
        if details:
            notes.append(f"Nguồn {item['citation_index']} — " + "; ".join(details))
        for sp in meta.get("scoped_amendment_proofs") or []:
            if isinstance(sp, dict):
                derived_warn = " (thao tác cụm từ/tiêu đề; không trình bày văn bản dẫn xuất như nguyên văn pháp luật)" if sp.get("after_origin") == "DERIVED" else ""
                notes.append(
                    f"Proof đối chiếu đã xác minh: {sp.get('source')} → {sp.get('operation')} ({sp.get('kind')}) → "
                    f"{sp.get('target')} [{sp.get('target_document_id')}]{derived_warn}"
                )
    notes.extend(_amendment_notes(evidence_to_send))
    return notes


def _classify_llm_error(exc: Exception) -> tuple[str, str]:
    """
    Phân loại lỗi LLM để trả message phù hợp + log chi tiết.
    
    Returns:
        (user_message, log_level)
    """
    exc_type = type(exc).__name__
    exc_msg = str(exc)
    
    # Rate limiting
    if any(kw in exc_msg.lower() for kw in ["rate", "limit", "quota", "429"]):
        log.warning("Groq rate limit: %s", exc_msg)
        return (
            "Hệ thống đang bận, vui lòng thử lại sau 30 giây.",
            "warning"
        )
    
    # Timeout
    if any(kw in exc_msg.lower() for kw in ["timeout", "timed out", "deadline", "504"]):
        log.warning("Groq timeout: %s", exc_msg)
        return (
            "Yêu cầu mất thời gian xử lý quá lâu. Vui lòng thử lại.",
            "warning"
        )
    
    # Auth / API key
    if any(kw in exc_msg.lower() for kw in ["auth", "api key", "unauthorized", "401", "invalid"]):
        log.error("Groq auth error: %s", exc_msg)
        return (LLM_ERROR_MSG, "error")
    
    # Model not found
    if any(kw in exc_msg.lower() for kw in ["model", "not found", "404"]):
        log.error("Groq model error: %s", exc_msg)
        return (LLM_ERROR_MSG, "error")
    
    # Generic
    log.error("Groq unexpected error [%s]: %s", exc_type, exc_msg)
    return (LLM_ERROR_MSG, "error")


# ============================================================
# MAIN STEP
# ============================================================

def step_generate_answer(
    llm: Any,
    question: str,
    context_text: str,
    history: list[dict[str, str]] | None = None,
    *,
    legal_context: "LegalContext | None" = None,
    context_summary: str = "",
) -> str:
    """
    B6: đưa context + history cho LLM (Groq) và lấy câu trả lời.

    Args:
        llm:           ChatGroq instance (engine.get_llm()).
        question:      câu hỏi gốc của user.
        context_text:  output của B5 (build_context_for_llm) - fallback khi không có legal_context.
        history:       danh sách {role, content} gần đây (tối đa 3 cặp = 6 msg).
                       Dùng để duy trì multi-turn conversation mà không hết context.
        legal_context: B5 LegalContext (optional). Nếu có → dùng evidence[] để
                       truncate thông minh theo evidence boundaries thay vì char count.
        context_summary: Tóm tắt hội thoại từ Memory Manager (B4 summary).
                       Giúp LLM nắm bối cảnh đã hỏi trước đó → giảm lặp.

    Returns:
        Câu trả lời string từ LLM.
    """
    # ── Pre-flight checks ──────────────────────────────────────────────
    if not question.strip():
        return "Vui lòng nhập câu hỏi."

    if legal_context is not None and not legal_context.evidence and 'b4_count' not in legal_context.stats:
        legal_context = None # legacy caller supplies only context_text
    clarification = ""
    if legal_context is not None:
        grounding = legal_context.request.grounding
        preflight = clarification_first(grounding, legal_context.request.vehicle_scope)
        if preflight:
            strategy, answer = preflight
            legal_context.stats["answer_strategy"] = strategy
            log.info("B6: strategy=%s", strategy)
            return answer
        context_text = admit(legal_context, SOFT_CONTEXT_LIMIT, HARD_CONTEXT_LIMIT)
        if legal_context.request.missing_fact_classification.get("blocking"):
            clarification = grounding.get("clarification_request", "")
        if not context_text:
            if grounding.get("answer_request"):
                legal_context.stats["answer_strategy"] = "insufficient"
            default = CLARIFICATION_SOURCE_LIMIT if clarification else NO_CONTEXT_MSG
            limitation = no_context_message(legal_context, default)
            return " ".join(filter(None, (limitation, clarification)))

    if not context_text.strip() and (not legal_context or not legal_context.evidence):
        log.info("B6: No context available for question: %s", question[:50])
        return NO_CONTEXT_MSG

    if llm is None:
        log.error("B6: LLM not initialized")
        raise RuntimeError("LLM chưa được khởi tạo.")

    # ── Context building (P1: smart truncation) ─────────────────────────
    dropped_evidence_ids: list[str] = []
    receipt = None
    items_to_send = []
    
    if legal_context is not None:
        receipt = legal_context.stats["b6_admission"]
        dropped_evidence_ids = [item["evidence_id"] for item in receipt["items"] if item["state"] == "omitted"]
        # Build the notes for the same items marked sent when invoke succeeds.
        items_to_send = [item for item in receipt["items"] if item["state"] == "full"]
        by_id = {ev.evidence_id: ev for ev in legal_context.evidence}
        controlled = render_admitted_answer(legal_context, [(by_id[item["evidence_id"]], item) for item in items_to_send])
        if controlled is not None:
            strategy, answer = controlled
            legal_context.stats["answer_strategy"] = strategy
            rendered = {int(value) for value in re.findall(r"\[(\d+)\]", answer)}
            for item in items_to_send:
                if item["citation_index"] in rendered:
                    item["rendered"] = True
            log.info("B6: strategy=%s citations=%d", strategy, len(rendered))
            return answer
    else:
        # Fallback: char-based truncation (backward compat)
        if len(context_text) > HARD_CONTEXT_LIMIT:
            context_text = context_text[:HARD_CONTEXT_LIMIT] + "\n[...còn tiếp...]"
            log.warning("B6: Context truncated by hard limit (%d chars)", HARD_CONTEXT_LIMIT)

    if not context_text.strip():
        return NO_CONTEXT_MSG

    # ── History building (P0: fix reordering bug) ───────────────────────
    history_text = _build_history_text(history, question)

    # ── Context summary (từ Memory Manager) ──────────────────────────────
    # Tóm tắt hội thoại đã có giúp LLM biết user đã hỏi gì trước đó →
    # tránh lặp lại và giữ mạch hội thoại khi history đã bị FIFO trim.
    summary_text = ""
    if context_summary and context_summary.strip():
        summary_text = (
            "Tóm tắt hội thoại trước đây (bối cảnh):\n"
            f"{context_summary.strip()[:800]}\n\n"
        )

    # ── Build user prompt ───────────────────────────────────────────────
    prompt_parts: list[str] = []
    if summary_text:
        prompt_parts.append(summary_text.rstrip())
    if history_text:
        prompt_parts.append(
            "Lịch sử hội thoại gần đây:\n" f"{history_text}"
        )
    prompt_parts.append(f"Câu hỏi hiện tại (nguyên văn người dùng): {question}")
    if legal_context is not None:
        resolved = legal_context.request.resolved_query
        if resolved and resolved.split() != question.split():
            prompt_parts.append(f"Diễn giải của B2 cho cùng câu hỏi (tham khảo): {resolved}")
        notes = _application_notes(legal_context, items_to_send)
        notes.append(
            "Đối chiếu điều, khoản và nội dung được cung cấp với đúng hành vi, đối tượng và điều kiện. "
            "Tiêu đề chỉ giúp xác định phạm vi của đoạn nguồn, không tự chứng minh chế tài. "
            "Nếu các đoạn đã gửi không cho căn cứ cho vấn đề được hỏi, hãy nói rõ giới hạn nguồn "
            "và không suy ra mức phạt. Nếu chỉ có căn cứ cho một phần, chỉ trình bày phần đó."
        )
        if notes:
            prompt_parts.append("Thông tin đối chiếu cho lượt này:\n" + "\n".join(notes))
    prompt_parts.append("Các điều luật liên quan:\n" f"{context_text}")
    user_prompt = "\n\n".join(prompt_parts)

    # ── Call LLM with detailed error handling (P2) ─────────────────────
    start_time = time.monotonic()
    
    try:
        if receipt is not None:
            receipt['invoked'] = True
        resp = llm.invoke([
            SystemMessage(content=SYSTEM_ANSWER_GENERATION),
            HumanMessage(content=user_prompt),
        ])
        for item in items_to_send:
            item["sent"] = True
        
        elapsed = time.monotonic() - start_time
        answer = resp.content if hasattr(resp, "content") else str(resp)
        
        if not answer or not answer.strip():
            log.warning("B6: LLM returned empty response (elapsed=%.2fs)", elapsed)
            return NO_CONTEXT_MSG
        
        log.info(
            "B6: Generated answer (elapsed=%.2fs, ctx_chars=%d, dropped=%d)",
            elapsed,
            len(context_text),
            len(dropped_evidence_ids),
        )
        
        # Chuẩn hóa định dạng trích dẫn nội tuyến tương thích frontend:
        # đổi ngoặc toàn chiều rộng 【1】 -> [1] trước khi kiểm tra chỉ số hợp lệ.
        answer = re.sub(r"【\s*(\d+)\s*】", r"[\1]", answer)

        if receipt is not None:
            admitted = {str(item['citation_index']) for item in receipt['items'] if item['sent']}
            invalid = set(re.findall(r'\[(\d+)\]', answer)) - admitted
            if invalid:
                receipt['invalid_citation_indices'] = sorted(invalid)
                return "Câu trả lời có trích dẫn ngoài danh sách nguồn được cung cấp. Chưa thể đưa ra kết luận."
        if clarification or (legal_context is not None and grounding.get("unavailable_facts")):
            return _render_clarification(answer, grounding, legal_context.request.missing_fact_classification)
        return answer.strip()
        
    except LLMRateLimited:
        raise
    except Exception as exc:
        elapsed = time.monotonic() - start_time
        user_msg, log_level = _classify_llm_error(exc)
        
        if log_level == "error":
            log.error(
                "B6: LLM call failed after %.2fs - %s: %s",
                elapsed,
                type(exc).__name__,
                str(exc)[:200],
            )
        else:
            log.warning(
                "B6: LLM call warning after %.2fs - %s",
                elapsed,
                str(exc)[:100],
            )
        
        return user_msg
