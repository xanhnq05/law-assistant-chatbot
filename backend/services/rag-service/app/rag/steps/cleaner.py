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
from app.rag.steps.policy import (
    build_retrieval_policy,
    detect_intent_heuristic,
    detect_missing_facts,
    mentions_vehicle_type,
    reconcile_intent,
)
from app.core.config import log
from app.rag.steps.scope import normalize_query_scope
from app.rag.steps.vehicle_scope import (
    normalise_vehicle_scope,
    rewrite_vehicle_wording,
)
from app.rag.steps.normalisation import normalise_colloquial
from app.rag.grounding import classify_missing_facts, grounding_handoff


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


# ============================================================
# TASK07G4O A2 - VEHICLE SUBJECT INHERITANCE / EXPLICIT CORRECTION
# ============================================================
# Two rules, in this order:
#
#   1. EXPLICIT CORRECTION WINS. If the current turn names a vehicle
#      ("À sửa lại, là ô tô"), that vehicle is authoritative. The
#      conversation history is NOT consulted for the subject any more.
#   2. INHERITANCE. If neither the current turn nor the LLM resolution
#      names a vehicle, the vehicle of the previous user turn is inherited,
#      because the follow-up is about the same vehicle.
#
# The repair is deliberately conservative: it never REPLACES a vehicle
# that is already present in the resolution (that would be an override of
# an explicit statement), it only RESTORES a lost one.

def _confirmed_facts_from_history(history: list[dict[str, str]] | None) -> list[str]:
    """Facts the CONVERSATION has already established.

    TASK07G4O A2/A3: only the VEHICLE is derived deterministically here.
    Other facts (time period, place, ...) are left to the existing LLM /
    heuristic path, because guessing them from free text would be unsafe.
    """
    confirmed: list[str] = []
    for entry in history or []:
        if not isinstance(entry, dict):
            continue
        role = str(entry.get("role") or "").strip().lower()
        if role not in ("user", "human"):
            continue
        content = str(entry.get("content") or "")
        if normalise_vehicle_scope(content)["status"] in ("single", "multi"):
            confirmed.append("vehicle_type")
            break
    return confirmed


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


def _repair_vehicle_resolution(
    resolved: str,
    *,
    question: str,
    history: list[dict[str, str]] | None,
) -> str:
    """TASK07G4O A2 - restore the vehicle subject of a follow-up resolution.

    See the module comment above for the precedence rules.
    """
    if not resolved:
        return resolved

    resolved_scope = normalise_vehicle_scope(resolved)
    if resolved_scope["status"] in ("single", "multi"):
        # The resolution already names a vehicle -> respect it.
        return resolved

    # Rule 1: an explicit vehicle in the CURRENT turn wins over history.
    cur_scope = normalise_vehicle_scope(question)
    if cur_scope["status"] == "single":
        canonical = (cur_scope.get("canonical_forms") or [None])[0]
        if canonical:
            return f"{resolved} (xe: {canonical})"
        return resolved
    if cur_scope["status"] == "multi":
        # Multi-vehicle current turn: the resolution must cover them all.
        canonical = " / ".join(cur_scope.get("canonical_forms") or [])
        if canonical:
            return f"{resolved} (xe: {canonical})"
        return resolved

    # Rule 2: inherit from the previous user turn.
    previous = _previous_user_turn(history)
    if not previous:
        return resolved
    prev_scope = normalise_vehicle_scope(previous)
    if prev_scope["status"] != "single":
        return resolved
    canonical = (prev_scope.get("canonical_forms") or [None])[0]
    if not canonical:
        return resolved
    return f"{resolved} (xe: {canonical})"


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

        # TASK07G4O A2 - repair the LLM resolution against the vehicle
        # subject. The LLM follow-up resolver routinely replaces the
        # concrete vehicle with a generic word ("ô tô" -> "xe"), which
        # silently drops the penalty subject. Two repairs are applied:
        #   1. If the CURRENT turn names a vehicle but the resolution
        #      lost it, the current turn's vehicle is put back.
        #   2. If neither the current turn nor the resolution names a
        #      vehicle, the vehicle is inherited from the previous turn.
        resolved = _repair_vehicle_resolution(
            resolved,
            question=question,
            history=history,
        )

        return {
            "resolved_query": resolved,
            "history_dependent": bool(parsed.get("history_dependent", True)),
            "context_summary": str(parsed.get("context_summary") or ""),
        }
    except Exception as exc:
        # LLM chết (429 rate limit, timeout, ...) → KHÔNG được trả câu gốc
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
          - resolved_query, history_dependent (MỚI)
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
    stated_vehicles = set(normalise_vehicle_scope(question).get("groups") or [])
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

    if llm is None:
        cleaned = rule_fallback
        llm_missing_facts: list[str] | None = None
    else:
        try:
            raw = llm.invoke([
                SystemMessage(content=SYSTEM_QUERY_CLEANER),
                HumanMessage(content=f"Câu hỏi của người dùng: {resolved_query}"),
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

    # Detect missing_facts:
    # Dùng câu đã giải tham chiếu cho heuristic, trước bản rút gọn của cleaner.
    if llm_missing_facts is not None:
        missing = llm_missing_facts
    else:
        missing = detect_missing_facts(resolved_query, intent, key_terms)

    # ===== Step 3b (TASK07G4O A1/A2): vehicle subject scope =====
    # The scope is derived from the resolved (history-aware) question, so a
    # follow-up inherits the vehicle type of the conversation when the
    # follow-up does not name one itself (07H-L6-02). An EXPLICIT vehicle in
    # the current turn always wins over the inherited one (07H-L6-01).
    vehicle_scope = normalise_vehicle_scope(resolved_query)
    explicit_vehicle_scope = normalise_vehicle_scope(question)

    if "vehicle_type" in missing and (
        named_group and intent != "penalty_lookup"
        or mentions_vehicle_type(question) or mentions_vehicle_type(resolved_query)
    ):
        missing = [fact for fact in missing if fact != "vehicle_type"]

    # A vehicle IS named (in the current turn or inherited from the
    # conversation) → `vehicle_type` is not missing any more.
    if "vehicle_type" in missing and vehicle_scope["status"] in ("single", "multi"):
        missing = [fact for fact in missing if fact != "vehicle_type"]

    # Literal citations survive an LLM paraphrase. A requested amendment target
    # is an answer to retrieve, not a missing user-supplied document scope.
    understanding = normalize_query_scope(resolved_query)
    if understanding['document_references']:
        missing = [fact for fact in missing if fact != 'document_scope']
        if understanding['target_document_requested'] and intent == 'missing_fact_query' and not missing:
            intent = 'rule_lookup'

    # ===== Step 3c (TASK07G4O A3): classify the missing facts =====
    # A missing fact that the CONVERSATION already established is not
    # missing. In G4N case `07H-L6-02` B2 asked for `vehicle_type` even
    # though the user had already said "chiếc ô tô", which pushed B6 into
    # guessing. The confirmed facts are read from the conversation history
    # and from the vehicle scope that was just derived.
    confirmed_facts = _confirmed_facts_from_history(history)
    if vehicle_scope["status"] in ("single", "multi"):
        confirmed_facts.append("vehicle_type")
    fact_classification = classify_missing_facts(
        missing,
        confirmed_facts=confirmed_facts,
    )
    # The facts that are genuinely still unknown become the missing list.
    missing = list(fact_classification["all"])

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
        "intent": intent,
        "original": question,
        # ----- new fields -----
        "resolved_query": resolved_query or cleaned["cleaned_query"],
        "history_dependent": history_dependent,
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
        "grounding": grounding_handoff(fact_classification),
        # ----- debug/observability -----
        "context_summary": resolution.get("context_summary", ""),
    }
