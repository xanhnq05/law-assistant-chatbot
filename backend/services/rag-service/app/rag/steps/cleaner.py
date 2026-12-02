"""
B2 - Query Cleaner (v2 — history-aware + retrieval policy decision).

Input:  raw question từ user (có thể có lỗi chính tả, filler,..)
        + optional conversation history (cho follow-up resolution).
Output: dict với:
  - cleaned_query, legal_domain, key_legal_terms, intent (cũ, back-compat)
  - resolved_query, history_dependent (MỚI)
  - expansion_hint, missing_facts (MỚI)
  - retrieval_policy (MỚI - contract chính thức xuống B4)

Chiến lược:
  - Dùng LLM (Groq) để tái cấu trúc + trích structured info.
  - Nếu LLM fail → fallback rule-based (đơn giản nhưng đầy đủ field).
  - Với follow-up (câu có tham chiếu + có history) → gọi LLM resolve trước,
    sau đó mới chạy SYSTEM_QUERY_CLEANER trên câu đã resolved.
"""
from __future__ import annotations

import json
import re
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from app.rag.prompts.cleaner import (
    SYSTEM_FOLLOWUP_RESOLVER,
    SYSTEM_QUERY_CLEANER,
)
from app.rag.steps.lexical import canonical_phrases
from app.rag.steps.policy import (
    ALCOHOL_TOPIC,
    FACT_CORRECTION_PREFIX,
    alcohol_measurement_facts,
    alcohol_measurement_for_retrieval,
    alcohol_retrieval_topic,
    application_missing_facts,
    build_retrieval_policy,
    detect_intent_heuristic,
    detect_missing_facts,
    general_application_request,
    is_alcohol_measurement_update,
    reconcile_intent,
    speed_excess_for_application,
    without_previous_alcohol_measurement,
)
from app.core.config import log
from app.rag.steps.scope import normalize_query_scope
from app.rag.steps.vehicle_scope import (
    normalise_vehicle_scope,
    rewrite_vehicle_wording,
    strip_vi_diacritics,
)
from app.rag.steps.normalisation import normalise_colloquial
from app.rag.grounding import availability_from_user, classify_missing_facts, grounding_handoff, stated_unavailable_facts
from app.rag.groq_rate_limit import LLMRateLimited


# ============================================================
# FILLER WORDS (Tiếng Việt)
# ============================================================
# Pattern: dùng lookbehind/lookahead thay vì \b (vì \b không hoạt động tốt với
# ký tự có dấu tiếng Việt như ạ, ờ, ể...).
# Token phải đứng riêng — có dấu ngăn cách (space/comma/period/?/!) ở 2 bên.
_FILLER_PATTERN = re.compile(
    r"(?:^|(?<=[^a-zA-ZÀ-ỹà-ỹ0-9_]))("
    r"cho mình hỏi|cho tôi hỏi|xin hỏi|cho hỏi|mình hỏi|"
    r"vậy ạ|vậy nhỉ|ạ|nhỉ|nhé|xin được hỏi"
    r")(?:$|(?=[^a-zA-ZÀ-ỹà-ỹ0-9_]))",
    flags=re.IGNORECASE,
)

# Reference markers - câu có khả năng là follow-up
_REFERENCE_PATTERN = re.compile(
    r"\b(còn|vậy|thế|nó|họ|như vậy|đó|ấy|nêu trên|như thế|như trên|như cũ|vẫn)\b",
    flags=re.IGNORECASE,
)


def _rule_based_clean(question: str) -> str:
    """Fallback: chỉ remove filler + normalize whitespace."""
    cleaned = _FILLER_PATTERN.sub("", question)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned or question.strip()


# ============================================================
# TASK07G4O A1 — VEHICLE / COLLOQUIAL NORMALISATION
# ============================================================
# Users type Vietnamese without diacritics and with colloquial spellings
# ("oto", "toc", "muc phat"). The LLM cleaner usually recovers the legal
# wording, but it is not guaranteed (it can rate-limit, and it may keep
# the colloquial vehicle token). The vehicle subject is the single most
# consequential token in a traffic-law question, so it is normalised
# DETERMINISTICALLY before the LLM sees the question.
#
# Only the vehicle surface forms are rewritten; every other word is kept
# verbatim so the meaning of the question cannot change.
def _normalise_vehicle_wording(question: str) -> str:
    """Rewrite colloquial / diacritic-free wording to the legal form.

    TASK07G4O A1. Two independent rewrites are applied:

    1. `normalise_colloquial` restores the legal wording of the traffic
       terms the corpus matches on ("toc" -> "tốc độ", "muc phat" ->
       "mức phạt", "chay qua toc do" -> "chạy quá tốc độ"). Without this
       the lexical channel cannot match the corpus phrase
       "chạy quá tốc độ quy định" at all.
    2. `rewrite_vehicle_wording` normalises the VEHICLE subject ("oto" ->
       "ô tô"), because the vehicle decides which penalty table applies.

    Both rewrites only touch known vocabulary, so the meaning of the
    question cannot change.
    """
    if not question:
        return question
    try:
        rewritten = normalise_colloquial(question)
        rewritten = rewrite_vehicle_wording(rewritten)
    except Exception as exc:  # noqa: BLE001 - normalisation must never break a request
        log.warning("[B2] Query normalisation failed: %s", exc)
        return question
    if rewritten != question:
        log.info("[B2] Normalised query: %r → %r", question[:70], rewritten[:70])
    return rewritten


def _has_reference_marker(question: str) -> bool:
    """Check nhanh câu có dấu hiệu tham chiếu (heuristic)."""
    if not question:
        return False
    return bool(_REFERENCE_PATTERN.search(question))


# ============================================================
# DETERMINISTIC FOLLOW-UP FALLBACK (không phụ thuộc LLM)
# ============================================================
# Vì sao cần:
#   `_resolve_followup` gọi LLM. Nếu LLM lỗi (429 rate limit, timeout, JSON
#   hỏng) → hàm trả fallback với `history_dependent=False` và câu hỏi giữ
#   nguyên đại từ tham chiếu ("Còn ô tô thì sao?"). B2 không có từ khóa
#   intent → intent rơi về `general_info` → sai hoàn toàn so với expected
#   (`penalty_lookup` / `rule_lookup`).
#   ⇒ Fallback này ghép câu hỏi trước trong history với phần "đối tượng
#   mới" của câu follow-up, để intent đúng ngay cả khi LLM chết.
#
# Ví dụ:
#   prev: "Phạt bao nhiêu khi đi xe máy không nhường đường?"
#   cur : "Còn ô tô thì sao?"  →  "Phạt bao nhiêu khi đi ô tô không nhường đường?"
_FOLLOWUP_SUBJECT_RE = re.compile(
    r"^(?:còn|vậy|thế|như vậy|như thế|đó)?\s*"
    r"(?P<subject>.+?)\s*(?:thì\s*sao|thì\s*vậy|ra\s*sao|thế\s*sao|thì\s*thế\s*sao)?\s*[?.!]*$",
    flags=re.IGNORECASE,
)

# Cụm bị loại bỏ khi ghép (chỉ là phần "hỏi lại" của câu follow-up).
_FOLLOWUP_TAIL_STRIP = (
    "thì thế sao",
    "thì sao",
    "thì vậy",
    "ra sao",
    "thế sao",
)

# Tiền tố tham chiếu ở đầu câu follow-up.
_FOLLOWUP_PREFIX_RE = re.compile(
    r"^(?:còn|vậy|thế|như vậy|như thế|thì)\s+",
    flags=re.IGNORECASE,
)


def _extract_followup_subject(question: str) -> str:
    """Lấy phần "đối tượng mới" từ câu follow-up.

    "Còn ô tô thì sao?"        → "ô tô"
    "Còn ngoài khu đô thị?"     → "ngoài khu đô thị"
    "Vậy mức phạt là bao nhiêu?" → "mức phạt là bao nhiêu"
    """
    q = _rule_based_clean(question or "")
    # Bỏ dấu câu cuối TRƯỚC, nếu không "thì sao?" không khớp "thì sao".
    q = q.strip(" ,.;:?!").strip()
    q = _FOLLOWUP_PREFIX_RE.sub("", q).strip()
    low = q.lower()
    for tail in _FOLLOWUP_TAIL_STRIP:
        if low.endswith(tail):
            q = q[: -len(tail)]
            break
    return q.strip(" ,.;:?!").strip()


# Các cụm mô tả đối tượng, xếp theo độ dài giảm dần để thay đúng cụm.
_SUBJECT_PHRASES: tuple[str, ...] = (
    "xe mô tô, xe gắn máy",
    "xe máy chuyên dùng",
    "xe chở người bốn bánh",
    "người đi bộ",
    "xe mô tô",
    "xe gắn máy",
    "xe máy",
    "xe đạp máy",
    "xe đạp",
    "xe ô tô",
    "ô tô",
    "mô tô",
    "xe tải",
    "xe khách",
    "xe buýt",
    "xe thô sơ",
    "xe cơ giới",
    "ngoài khu đô thị",
    "trong khu đô thị",
    "khu đô thị",
    "đô thị",
)

# Từ bỏ qua khi so sánh "cụm nào trùng chủ đề với subject".
_SUBJECT_STOPWORDS = frozenset(
    {
        "của",
        "cho",
        "với",
        "và",
        "các",
        "những",
        "một",
        "là",
        "được",
        "khi",
        "đi",
        "có",
        "bao",
        "nhiêu",
        "thì",
        "ngoài",
        "trong",
        "ở",
        "tại",
        "mà",
        "thế",
        "nào",
    }
)


def _subject_tokens(text: str) -> set[str]:
    """Tách từ khóa (bỏ stopword) của 1 cụm."""
    words = re.findall(r"[a-zà-ỹ0-9]+", text.lower())
    return {w for w in words if w not in _SUBJECT_STOPWORDS and len(w) > 1}


def _rule_based_resolve_followup(
    question: str,
    history: list[dict[str, str]] | None,
) -> dict[str, Any]:
    """Resolve follow-up bằng heuristic (fallback khi LLM fail).

    Chiến lược: lấy câu hỏi user gần nhất trong history làm "template",
    thay các cụm mô tả đối tượng cũ bằng subject mới của câu follow-up.

    Trả `history_dependent=False` nếu không ghép được (an toàn hơn đoán sai).
    """
    empty = {
        "resolved_query": _rule_based_clean(question),
        "history_dependent": False,
        "context_summary": "",
    }
    if not history:
        return empty

    prev_user = ""
    for msg in reversed(history):
        if (msg.get("role") or "").lower() == "user":
            prev_user = (msg.get("content") or "").strip()
            break
    if not prev_user:
        return empty

    # A relative measurement can complete the immediately preceding speeding report.
    excess = re.match(r"^\s*\d+(?:[.,]\d+)?\s*km/h\s+(?:cao\s+)?hơn\s+mức\b", question, re.I)
    if (excess and re.search(r"\b(?:quá|vượt) tốc độ\b", prev_user, re.I)
            and not any(term in question.casefold() for term in _SUBJECT_PHRASES)):
        return {**empty, "resolved_query": _rule_based_clean(prev_user + " " + question),
                "history_dependent": True}
    if not _has_reference_marker(question):
        return empty

    subject = _extract_followup_subject(question)
    if not subject:
        return empty

    prev_clean = _rule_based_clean(prev_user)
    replaced = _replace_subject(prev_clean, subject)
    if not replaced:
        replaced = _inherit_legal_scope_followup(prev_clean, _rule_based_clean(question))
    if not replaced:
        replaced = _inherit_vehicle_followup(prev_clean, _rule_based_clean(question))
    if not replaced:
        return empty

    return {
        "resolved_query": replaced,
        "history_dependent": True,
        "context_summary": "",
    }


def _inherit_vehicle_followup(prev_query: str, cur_query: str) -> str:
    """TASK07G4O A2 - inherit the vehicle subject from the previous turn.

    A follow-up that names no vehicle ("12 km/h hơn mức ghi trên biển. Vậy
    tiền phạt theo căn cứ nào?") is about the SAME vehicle as the previous
    turn ("Biên bản ghi chiếc ô tô tôi đang lái chạy quá tốc độ."). Without
    the inheritance the retrieval loses the subject and can pick the wrong
    penalty table.

    Rules:
      * An EXPLICIT vehicle in the current turn always wins.
      * Only a SINGLE-vehicle previous turn is inherited (a multi-vehicle
        question has no single subject to inherit).
      * The inherited subject is appended, never substituted, so the
        current turn's conduct is preserved.
    """
    cur_scope = normalise_vehicle_scope(cur_query)
    if cur_scope["status"] in ("single", "multi"):
        # The user stated the vehicle in THIS turn -> no inheritance.
        return ""
    prev_scope = normalise_vehicle_scope(prev_query)
    if prev_scope["status"] != "single":
        return ""
    canonical = (prev_scope.get("canonical_forms") or [None])[0]
    if not canonical:
        return ""
    cur_clean = _rule_based_clean(cur_query)
    if not cur_clean:
        return ""
    # Append the inherited subject so the conduct of this turn stays intact.
    return f"{cur_clean} (xe: {canonical})"


_ANAPHORIC_AMENDMENT_RE = re.compile(
    r"\b(?:điều\s+khoản|quy\s+định|khoản|điều|nội\s+dung|phần|văn\s+bản|nghị\s+định)\s+"
    r"(?P<amending>sửa\s+đổi(?:\s*,\s*bổ\s+sung)?\s+|bổ\s+sung\s+|thay\s+thế\s+)?"
    r"(?:ấy|đó|này|trên|nêu\s+trên)\b",
    flags=re.IGNORECASE,
)


def _format_provision_phrase(prov: dict[str, Any], doc_ref: dict[str, Any] | None) -> str:
    parts = []
    if prov.get("point_number"):
        parts.append(f"điểm {prov['point_number']}")
    if prov.get("clause_number"):
        parts.append(f"khoản {prov['clause_number']}")
    if prov.get("article_number"):
        parts.append(f"Điều {prov['article_number']}")
    if doc_ref:
        lit = doc_ref["literal"]
        if doc_ref.get("document_type") == "văn bản" and lit.isdigit():
            parts.append(f"của {lit}")
        else:
            parts.append(f"của {lit}")
    return " ".join(parts)


def _inherit_legal_scope_followup(prev_query: str, cur_query: str) -> str:
    """Inherit document and provision references on anaphoric legal follow-ups without switching owners."""
    cur_scope = normalize_query_scope(cur_query)
    if cur_scope["document_references"]:
        return ""
    prev_scope = normalize_query_scope(prev_query)
    prev_refs = prev_scope["document_references"]
    if not prev_refs:
        return ""

    stripped = _FOLLOWUP_PREFIX_RE.sub("", cur_query).strip()
    m = _ANAPHORIC_AMENDMENT_RE.search(stripped)
    if m:
        is_amending = bool(m.group("amending"))
        src_provs = prev_scope["source_provisions"]
        tgt_provs = prev_scope["target_provisions"]
        if is_amending:
            src_refs = [r for r in prev_refs if r["role"] != "target"]
            tgt_refs = [r for r in prev_refs if r["role"] == "target"]
            if src_provs and src_provs[0].get("document_reference_index") is not None:
                s_ref = prev_refs[src_provs[0]["document_reference_index"]]
                anchor = _format_provision_phrase(src_provs[0], s_ref)
                if tgt_provs and tgt_provs[0].get("document_reference_index") is not None:
                    t_ref = prev_refs[tgt_provs[0]["document_reference_index"]]
                    anchor += " sửa đổi " + _format_provision_phrase(tgt_provs[0], t_ref)
                elif tgt_refs:
                    t_lit = tgt_refs[0]["literal"]
                    anchor += f" sửa đổi {t_lit}"
            elif src_provs and len(prev_refs) == 1:
                anchor = "điều khoản sửa đổi " + _format_provision_phrase(src_provs[0], prev_refs[0])
            elif tgt_provs and tgt_provs[0].get("document_reference_index") is not None:
                t_ref = prev_refs[tgt_provs[0]["document_reference_index"]]
                anchor = "điều khoản sửa đổi " + _format_provision_phrase(tgt_provs[0], t_ref)
            else:
                anchor = "điều khoản sửa đổi của " + src_refs[0]["literal"]
        else:
            all_provs = src_provs + tgt_provs
            if all_provs and all_provs[0].get("document_reference_index") is not None:
                ref = prev_refs[all_provs[0]["document_reference_index"]]
                anchor = _format_provision_phrase(all_provs[0], ref)
            else:
                anchor = prev_refs[0]["literal"]
        return stripped[:m.start()] + anchor + stripped[m.end():]

    # Follow-up naming a new provision in the same single-document context, e.g. "Còn Điều 28 thì sao?"
    if len(prev_refs) == 1 and (cur_scope["source_provisions"] or cur_scope["asks_written_effective_date"]):
        doc_lit = prev_refs[0]["literal"]
        base = _extract_followup_subject(cur_query)
        if base:
            return f"{base} của {doc_lit}?"
    return ""


def _replace_subject(prev_query: str, subject: str) -> str:
    """Thay cụm mô tả đối tượng trong `prev_query` bằng `subject`.

    Chọn cụm để thay bằng cách so trùng chủ đề với `subject`:
      - "trong khu đô thị" → "ngoài khu đô thị": cụm trùng chủ đề ("khu đô thị")
        ⇒ thay đúng cụm đó.
      - "đi xe máy ..." → "ô tô": không cụm nào trùng chủ đề ⇒ thay cụm
        mô tả phương tiện duy nhất ("xe máy").
    """
    low_prev = prev_query.lower()
    low_subject = subject.lower()
    subject_words = _subject_tokens(subject)

    # 1) Ưu tiên cụm trùng chủ đề với subject (nhiều từ khóa chung nhất).
    best: tuple[int, int, str, int] | None = None  # (score, len, cand, idx)
    fallback: tuple[int, str, int] | None = None  # (len, cand, idx)

    for cand in _SUBJECT_PHRASES:
        idx = low_prev.find(cand)
        if idx < 0:
            continue
        cand_words = _subject_tokens(cand)
        score = len(subject_words & cand_words)
        # Cụm đã nằm trong subject → thay bằng chính nó là vô nghĩa.
        if cand in low_subject:
            continue
        if fallback is None or len(cand) > fallback[0]:
            fallback = (len(cand), cand, idx)
        if score and (best is None or (score, len(cand)) > (best[0], best[1])):
            best = (score, len(cand), cand, idx)

    chosen = best or fallback
    if not chosen:
        return ""

    if best:
        _, _, cand, idx = best
    else:
        _, cand, idx = fallback  # type: ignore[misc]

    return prev_query[:idx] + subject + prev_query[idx + len(cand):]


def _normalize_history(
    history: list[dict[str, str]] | None,
) -> str:
    """Convert history list → 1 chuỗi compact cho LLM."""
    if not history:
        return ""
    pairs: list[str] = []
    # chỉ lấy 3 cặp cuối
    recent = history[-6:]  # 3 pairs * 2 msg
    pair_buf: list[dict[str, str]] = []
    for msg in recent:
        pair_buf.append(msg)
        if len(pair_buf) == 2:
            user_msg = pair_buf[0].get("content", "")
            asst_msg = pair_buf[1].get("content", "")
            pairs.append(
                f"  Người dùng: {user_msg[:300]}\n"
                f"  Trợ lý: {asst_msg[:300]}"
            )
            pair_buf = []
    return "\n".join(reversed(pairs))


def _parse_llm_json(content: str) -> dict[str, Any] | None:
    """Best-effort parse JSON từ LLM output (handle ```json fence)."""
    content = content.strip()
    if content.startswith("```"):
        # Tách block ``` ... ``` và bỏ ngôn ngữ fence
        parts = content.split("```")
        if len(parts) >= 2:
            content = parts[1]
            if content.startswith("json"):
                content = content[4:]
    content = content.strip()
    try:
        return json.loads(content)
    except Exception:
        return None


def _confirmed_facts_from_history(
    history: list[dict[str, str]] | None, *, history_dependent: bool, resolved_query: str,
) -> list[str]:
    """Confirm only the preceding user vehicle that survived a linked resolution."""
    if not history_dependent:
        return []
    previous = _stated_vehicle_scope(_previous_user_turn(history))
    resolved = _stated_vehicle_scope(resolved_query)
    return ["vehicle_type"] if previous["groups"] and previous["groups"] == resolved["groups"] else []


def _previous_user_turn(history: list[dict[str, str]] | None) -> str:
    """The last user message of the conversation, or ""."""
    if not history:
        return ""
    for entry in reversed(history):
        if not isinstance(entry, dict):
            continue
        role = str(entry.get("role") or "").strip().lower()
        if role in ("user", "human"):
            return str(entry.get("content") or "").strip()
    return ""


def _stated_vehicle_scope(text: str) -> dict[str, Any]:
    """Ignore explicit vehicle denials for scope, while preserving the original text."""
    scope = normalise_vehicle_scope(text)
    original = text
    for mention in reversed(scope["mentions"]):
        start, end = mention["start"], mention["end"]
        if re.search(r"\bkhong\s+(?:phai|di|lai|dieu khien)\s+(?:la\s+)?$", strip_vi_diacritics(text[:start])):
            text = text[:start] + " " * (end - start) + text[end:]
    return scope if text == original else normalise_vehicle_scope(text)


def _repair_vehicle_resolution(
    resolved: str, *, question: str, history: list[dict[str, str]] | None,
) -> str:
    current = _stated_vehicle_scope(question)
    inferred = _stated_vehicle_scope(resolved)
    previous = _previous_user_turn(history)
    prior = _stated_vehicle_scope(previous)
    if current["groups"]:
        correction = bool(re.search(r"\b(?:sua lai|khong phai)\b", strip_vi_diacritics(question)))
        if correction and current["status"] == prior["status"] == "single":
            old = prior["mentions"][0]
            corrected = previous[:old["start"]] + current["canonical_forms"][0] + previous[old["end"]:]
            return f"{corrected} {question}"
        same_vehicle = inferred["groups"] == current["groups"]
        if same_vehicle and (not _has_reference_marker(question) or canonical_phrases(resolved)):
            return resolved
        recovered = _rule_based_resolve_followup(question, history)
        if recovered["history_dependent"] and _stated_vehicle_scope(recovered["resolved_query"])["groups"] == current["groups"]:
            return recovered["resolved_query"]
        if same_vehicle:
            return resolved
        if not inferred["groups"] and current["status"] == "single" and _has_reference_marker(question):
            return f"{resolved} {question}"
        return _rule_based_clean(question)

    if inferred["groups"] and (prior["status"] != "single" or prior["groups"] != inferred["groups"]):
        return _rule_based_resolve_followup(question, history)["resolved_query"]
    if not inferred["groups"] and prior["status"] == "single" and _has_reference_marker(question):
        return f"{resolved} (xe: {prior['canonical_forms'][0]})"
    return resolved


def _alcohol_fact_update(text: str) -> str:
    if is_alcohol_measurement_update(text):
        return "measurement"
    scope = _stated_vehicle_scope(text)
    if scope["status"] != "single":
        return ""
    mention = scope["mentions"][0]
    prefix = FACT_CORRECTION_PREFIX.sub("", strip_vi_diacritics(text[:mention["start"]]))
    prefix = re.sub(r"^khong phai\b[^,.;!?]+[,;]\s*", "", prefix)
    if re.fullmatch(r"(?:toi|minh|em)\s+(?:di|lai|dieu khien)\s+", prefix) and not text[mention["end"]:].strip(" .!?"):
        return "vehicle"
    return ""


def _resolve_alcohol_update(question: str, history: list[dict[str, str]] | None) -> dict[str, Any]:
    kind = _alcohol_fact_update(question)
    if not kind:
        return {}
    # Walk backwards so the most recent user statement wins for each fact.
    updates = {kind: question}
    prior_measurement_update = False
    for message in reversed((history or [])[-6:]):
        if message.get("role") not in ("user", "human"):
            continue
        text = (message.get("content") or "").strip()
        previous_kind = _alcohol_fact_update(text)
        if previous_kind:
            updates.setdefault(previous_kind, text)
            prior_measurement_update |= previous_kind == "measurement"
            continue
        if alcohol_retrieval_topic(text):
            anchor = without_previous_alcohol_measurement(text) if "measurement" in updates else text
            if not alcohol_retrieval_topic(anchor):
                anchor = f"{anchor} ({ALCOHOL_TOPIC})"
            if updates.get("vehicle"):
                previous_vehicle = _stated_vehicle_scope(anchor)
                current_vehicle = _stated_vehicle_scope(updates["vehicle"])
                if previous_vehicle["status"] == "single" and previous_vehicle["groups"] != current_vehicle["groups"]:
                    for old in reversed(previous_vehicle["mentions"]):
                        anchor = anchor[:old["start"]] + current_vehicle["canonical_forms"][0] + anchor[old["end"]:]
            return {
                "resolved_query": " ".join([anchor, *reversed(updates.values())]),
                "history_dependent": True,
                "user_fact_text": updates.get("measurement", text),
            }
        break
    if kind == "measurement" and prior_measurement_update and updates.get("vehicle") and alcohol_retrieval_topic(question):
        return {
            "resolved_query": f"{updates['vehicle']} {question} ({ALCOHOL_TOPIC})",
            "history_dependent": True,
            "user_fact_text": question,
        }
    return {}


# ============================================================
# STEP: RESOLVE FOLLOW-UP (MỚI)
# ============================================================
def _resolve_followup(
    llm,
    question: str,
    history: list[dict[str, str]] | None,
) -> dict[str, Any]:
    """
    B2 substep: resolve câu hỏi follow-up dựa trên history.

    Returns:
        {
            "resolved_query": str,
            "history_dependent": bool,
            "context_summary": str,
        }
    """
    fallback = {
        "resolved_query": _rule_based_clean(question),
        "history_dependent": False,
        "context_summary": "",
    }
    alcohol_update = _resolve_alcohol_update(question, history)
    if alcohol_update:
        return {**fallback, **alcohol_update}
    if llm is None or not history:
        # Không có LLM → dùng heuristic resolve (vẫn tốt hơn giữ đại từ).
        return _rule_based_resolve_followup(question, history)

    try:
        history_str = _normalize_history(history)
        if not history_str:
            return _rule_based_resolve_followup(question, history)

        user_msg = (
            f"conversation_history:\n{history_str}\n\n"
            f"current_question: {question}\n\n"
            f"Trả về JSON."
        )
        raw = llm.invoke([
            SystemMessage(content=SYSTEM_FOLLOWUP_RESOLVER),
            HumanMessage(content=user_msg),
        ])
        parsed = _parse_llm_json(raw.content or "")
        if not parsed:
            log.warning(
                "[B2] Follow-up resolver returned unparsable JSON; "
                "falling back to rule-based resolve"
            )
            return _rule_based_resolve_followup(question, history)

        resolved = str(parsed.get("resolved_query") or "").strip()
        if not resolved:
            return _rule_based_resolve_followup(question, history)

        previous = _previous_user_turn(history)
        current_topics = set(canonical_phrases(question))
        if alcohol_retrieval_topic(question):
            current_topics.add(alcohol_retrieval_topic(question))
        prior_topics = set(canonical_phrases(previous))
        if alcohol_retrieval_topic(previous):
            prior_topics.add(alcohol_retrieval_topic(previous))
        independent_topic = current_topics and (
            not _has_reference_marker(question) or not current_topics.intersection(prior_topics)
        )
        if independent_topic:
            return fallback
        recovered = _rule_based_resolve_followup(question, history)
        if recovered["history_dependent"] and re.match(r"^\s*\d+(?:[.,]\d+)?\s*km/h", question, re.I):
            return recovered
        if parsed.get("history_dependent") is False:
            # A bare vehicle after a legal conduct question is a reference even
            # when the model fails to mark the dependency.
            subject = _extract_followup_subject(question)
            scope = _stated_vehicle_scope(subject)
            if (
                _has_reference_marker(question)
                and scope["status"] == "single"
                and scope["mentions"][0]["surface"].casefold() == subject.casefold()
                and prior_topics
            ):
                return recovered
            return fallback
        resolved = _repair_vehicle_resolution(resolved, question=question, history=history)

        return {
            "resolved_query": resolved,
            "history_dependent": resolved != fallback["resolved_query"],
            "context_summary": str(parsed.get("context_summary") or ""),
        }
    except LLMRateLimited:
        raise
    except Exception as exc:
        # LLM lỗi khác (timeout, ...) → KHÔNG được trả câu gốc
        # với đại từ tham chiếu, vì B2 sẽ không nhận ra intent.
        log.warning(
            "[B2] Follow-up resolver failed (%s: %s); "
            "falling back to rule-based resolve",
            type(exc).__name__,
            exc,
        )
        return _rule_based_resolve_followup(question, history)


# ============================================================
# STEP: MAIN QUERY CLEANER (back-compat + mở rộng)
# ============================================================
def step_clean_query(
    llm,
    question: str,
    history: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """
    B2 (v2): làm sạch + tái cấu trúc câu hỏi, có history-aware resolve và
    build retrieval policy cho B4.

    Args:
        llm:       LLM instance (Groq) — có thể None sẽ fallback rule-based.
        question:  raw user question.
        history:   optional conversation history (max 6 msg = 3 pairs).
                   Nếu có + câu có reference marker → sẽ LLM-resolve trước.

    Returns:
        dict với các field cũ (back-compat) + field mới:
          - cleaned_query, legal_domain, key_legal_terms, intent, original (cũ)
          - resolved_query, history_dependent, request_scope (MỚI)
          - expansion_hint, missing_facts (MỚI)
          - retrieval_policy (MỚI - contract B2→B4)
    """
    # ===== Step 1: resolve follow-up nếu có reference + history =====
    resolution = _resolve_followup(llm, question, history)
    resolved_query = resolution["resolved_query"]
    history_dependent = resolution["history_dependent"]

    # Nếu không cần resolve, fallback cleaned_query = rule-based clean của câu gốc
    if not history_dependent and not resolved_query:
        resolved_query = _rule_based_clean(question)

    # ===== Step 1b (TASK07G4O A1): canonicalise the vehicle subject =====
    # The vehicle subject decides which penalty table applies, so it must be
    # canonical BEFORE the LLM cleaner runs: the LLM otherwise may keep the
    # colloquial spelling ("oto") and the whole downstream chain loses the
    # subject. Only the vehicle surface form is rewritten.
    resolved_query = _normalise_vehicle_wording(resolved_query)
    named_group = re.search(r"\bxe cơ giới\b", question, re.I)
    explicit_vehicle_scope = _stated_vehicle_scope(question)
    stated_vehicles = set(explicit_vehicle_scope["groups"])
    if named_group and (not re.search(r"\bxe cơ giới\b", resolved_query, re.I)
                        or set(normalise_vehicle_scope(resolved_query)["groups"]) - stated_vehicles):
        resolved_query = _normalise_vehicle_wording(_rule_based_clean(question))

    # ===== Step 2: gọi LLM với SYSTEM_QUERY_CLEANER trên câu đã resolved =====
    rule_fallback = {
        "cleaned_query": resolved_query,
        "legal_domain": "giao thông đường bộ",
        "key_legal_terms": [],
        "intent": detect_intent_heuristic(question),
        "expansion_hint": "default",
        "missing_facts": [],
    }

    request_scope = "uncertain"
    availability_rows = []
    answer_request = ""
    if llm is None:
        cleaned = rule_fallback
        llm_missing_facts: list[str] | None = None
    else:
        try:
            cleaner_input = f"Câu hỏi của người dùng: {resolved_query}"
            if resolved_query != question:
                cleaner_input += f"\n\nNguyên văn lượt hiện tại: {question}"
            raw = llm.invoke([
                SystemMessage(content=SYSTEM_QUERY_CLEANER),
                HumanMessage(content=cleaner_input),
            ])
            parsed = _parse_llm_json(raw.content or "")
            if not parsed:
                cleaned = rule_fallback
                llm_missing_facts = None
            else:
                cleaned = {
                    "cleaned_query": str(parsed.get("cleaned_query") or resolved_query).strip()
                    or resolved_query,
                    "legal_domain": str(parsed.get("legal_domain") or "giao thông đường bộ"),
                    "key_legal_terms": list(parsed.get("key_legal_terms") or []),
                    "intent": str(parsed.get("intent") or "general_info"),
                    "expansion_hint": str(parsed.get("expansion_hint") or "default"),
                    "missing_facts": list(parsed.get("missing_facts") or []),
                }
                # LLM đã trả missing_facts (kể cả list rỗng) → đó là quyết định
                # cuối cùng, KHÔNG được heuristic override.
                # `None` = LLM không trả field này → mới dùng heuristic.
                llm_missing_facts = (
                    list(parsed["missing_facts"])
                    if isinstance(parsed.get("missing_facts"), list)
                    else None
                )
                scope = parsed.get("request_scope")
                if scope in ("legal", "out_of_scope", "conversation", "uncertain"):
                    request_scope = scope
                availability_rows = parsed.get("fact_availability")
                answer_request = parsed.get("answer_request")
        except LLMRateLimited:
            raise
        except Exception:
            cleaned = rule_fallback
            llm_missing_facts = None

    if named_group:
        # Legal category in the original turn takes precedence over a narrower LLM paraphrase.
        paraphrase = cleaned["cleaned_query"]
        if (not re.search(r"\bxe cơ giới\b", paraphrase, re.I)
                or set(normalise_vehicle_scope(paraphrase)["groups"]) - stated_vehicles):
            cleaned = {**cleaned, "cleaned_query": resolved_query, "key_legal_terms": []}

    # ===== Step 3: bổ sung heuristic nếu LLM không trả =====
    key_terms = cleaned["key_legal_terms"]
    intent = cleaned["intent"]
    if not key_terms:
        key_terms = [w for w in resolved_query.split() if len(w) >= 3][:5]
    heuristic_intent = detect_intent_heuristic(resolved_query)
    if not intent or intent == "general_info":
        # Re-detect intent với heuristic mở rộng.
        # Dùng `resolved_query` (đã resolve theo history) chứ không phải câu gốc:
        # "Còn ô tô thì sao?" không chứa từ khóa intent, nhưng sau resolve thành
        # "Phạt bao nhiêu khi ô tô không nhường đường?" thì rõ ràng là penalty_lookup.
        if heuristic_intent != "general_info":
            intent = heuristic_intent

    # Hiệu chỉnh intent LLM với heuristic (2 lỗi lặp lại: câu hỏi về biện
    # pháp xử phạt bị xếp rule_lookup; câu hỏi chung chung bị xếp penalty_lookup).
    intent = reconcile_intent(intent, heuristic_intent, resolved_query)
    general_request = general_application_request(resolved_query)
    personal = bool(re.search(r"\b(?:toi|minh|em|chau)\b", strip_vi_diacritics(resolved_query)))
    personal_penalty = (
        request_scope not in ("conversation", "out_of_scope")
        and not general_request and personal
        and heuristic_intent == "penalty_lookup"
    )
    if personal_penalty:
        intent = "penalty_lookup"

    vehicle_scope = _stated_vehicle_scope(resolved_query)
    if stated_vehicles and set(vehicle_scope["groups"]) != stated_vehicles:
        vehicle_scope = explicit_vehicle_scope
    vehicle_known = bool(vehicle_scope["groups"])
    if personal_penalty and set(_stated_vehicle_scope(cleaned["cleaned_query"])["groups"]) - set(vehicle_scope["groups"]):
        cleaned["cleaned_query"] = resolved_query
        key_terms = []

    retrieval_topic = alcohol_retrieval_topic(resolved_query) if request_scope != "out_of_scope" else ""
    if retrieval_topic:
        key_terms = [retrieval_topic, *(term for term in key_terms if str(term).casefold() != retrieval_topic)]

    missing = (
        llm_missing_facts if llm_missing_facts is not None
        else detect_missing_facts(resolved_query, intent, key_terms)
    )
    user_fact_text = resolution.get("user_fact_text", question)
    previous = _previous_user_turn(history) if history_dependent else ""
    model_availability = availability_from_user(availability_rows, question, previous)
    speed_excess = speed_excess_for_application(user_fact_text) if not general_request else ""
    if (not general_request and not speed_excess and previous
            and not re.search(r"\bkm\s*/\s*h\b", question, re.I)
            and not stated_unavailable_facts(question, ("speed_excess",))
            and availability_from_user(availability_rows, question).get("speed_excess") not in {"unavailable", "ambiguous"}):
        speed_excess = speed_excess_for_application(previous)
    required, irrelevant = application_missing_facts(
        resolved_query, intent, vehicle_known=vehicle_known, measurement_text=user_fact_text,
        speed_excess_known=bool(speed_excess),
    )
    if request_scope in ("conversation", "out_of_scope"):
        required = []
    missing = [fact for fact in [*required, *missing] if fact not in irrelevant]
    if vehicle_known or (named_group and intent != "penalty_lookup"):
        missing = [fact for fact in missing if fact != "vehicle_type"]

    # Literal citations survive an LLM paraphrase. A requested amendment target
    # is an answer to retrieve, not a missing user-supplied document scope.
    understanding = normalize_query_scope(resolved_query)
    if understanding['document_references']:
        missing = [fact for fact in missing if fact != 'document_scope']
        if understanding['target_document_requested'] and intent == 'missing_fact_query' and not missing:
            intent = 'rule_lookup'

    confirmed_facts = _confirmed_facts_from_history(
        history, history_dependent=history_dependent, resolved_query=resolved_query,
    )
    if vehicle_known:
        confirmed_facts.append("vehicle_type")
    if retrieval_topic:
        confirmed_facts.extend(alcohol_measurement_facts(user_fact_text))

    availability = {
        **stated_unavailable_facts(previous, missing),
        **model_availability,
        **stated_unavailable_facts(question, missing),
    }
    # Measurements and vehicle corrections already have explicit application rules.
    confirmed_facts.extend(fact for fact, status in availability.items()
                           if status == "confirmed" and fact in {"time_period", "as_of_date"})
    if speed_excess:
        confirmed_facts.append("speed_excess")
    fact_classification = classify_missing_facts(
        missing,
        confirmed_facts=confirmed_facts,
    )
    # The facts that are genuinely still unknown become the missing list.
    missing = list(fact_classification["all"])
    availability = {fact: status for fact, status in availability.items()
                    if status != "confirmed" and fact not in fact_classification["confirmed"]}
    if personal_penalty:
        answer_request = "personal_penalty"
    elif answer_request not in ("list_or_compare", "permission", "duty", "prohibition"):
        answer_request = ("personal_penalty" if not general_request and
                          (intent == "penalty_lookup" and personal
                           or answer_request == "personal_penalty" and request_scope == "legal" and personal)
                          else "")
    if intent == "rule_lookup" and not answer_request:
        if re.search(r"\b(?:cho phép|được phép|có được)\b", resolved_query, re.I):
            answer_request = "permission"
        elif re.search(r"\b(?:nghiêm cấm|bị cấm|cấm những)\b", resolved_query, re.I):
            answer_request = "prohibition"
        elif re.search(r"\b(?:nghĩa vụ|có phải|phải làm gì)\b", resolved_query, re.I):
            answer_request = "duty"

    # ===== Step 4: build retrieval policy =====
    policy = build_retrieval_policy(
        intent=intent,
        missing_facts=missing,
        expansion_hint=cleaned.get("expansion_hint", "default"),
    )

    # TASK07G4O A1: the vehicle subject is part of the retrieval contract.
    # B4 uses it to prefer (and B5 to reject) passages about a DIFFERENT
    # subject class. It is attached to the policy so B4 never has to
    # re-derive it, and so the trace shows what the query was about.
    policy["vehicle_scope"] = vehicle_scope

    # Nếu câu đã được resolve mà ban đầu là reference → flag "neighbors" để
    # B4 expand để chắc chắn không thiếu context (an toàn cho follow-up).
    if history_dependent and policy["expansion"] == "siblings":
        policy["expansion"] = "neighbors"

    # ===== Step 5: trả về full dict =====
    return {
        # ----- back-compat fields (luôn có) -----
        "cleaned_query": cleaned["cleaned_query"],
        "legal_domain": cleaned["legal_domain"],
        "key_legal_terms": key_terms,
        "retrieval_topic": retrieval_topic,
        "retrieval_measurement": alcohol_measurement_for_retrieval(user_fact_text) if retrieval_topic else "",
        "application_measurement": speed_excess,
        "intent": intent,
        "original": question,
        # ----- new fields -----
        "resolved_query": resolved_query or cleaned["cleaned_query"],
        "history_dependent": history_dependent,
        "request_scope": request_scope,
        "expansion_hint": cleaned.get("expansion_hint", "default"),
        "missing_facts": missing,
        "retrieval_policy": policy,
        "query_understanding": understanding,
        "as_of_date": understanding.get("as_of_date"),
        # ----- TASK07G4O A1/A2: vehicle subject scope -----
        "vehicle_scope": vehicle_scope,
        "explicit_vehicle_scope": explicit_vehicle_scope,
        # ----- TASK07G4O A3: missing-fact classification + grounding handoff -----
        "missing_fact_classification": fact_classification,
        "confirmed_facts": fact_classification.get("confirmed") or [],
        "fact_availability": availability,
        "answer_request": answer_request,
        "grounding": grounding_handoff(fact_classification),
        # ----- debug/observability -----
        "context_summary": resolution.get("context_summary", ""),
    }
