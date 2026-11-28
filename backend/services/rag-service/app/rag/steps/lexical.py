"""
B4 - Lexical channel (Neo4j) bổ sung cho Pinecone vector search.

Vì sao cần kênh lexical:
    Vector search (MiniLM) dùng NGỮ NGHĨA, nên câu hỏi và corpus phải dùng
    cùng cách diễn đạt mới khớp. Trong văn bản pháp luật, cách diễn đạt
    "chính thức" rất khác cách người dùng hỏi:

        user hỏi                 corpus viết
        ------------------------ ---------------------------------------------
        "vượt đèn đỏ"           "không chấp hành hiệu lệnh của đèn tín hiệu
                                 giao thông"
        "chở quá số người"       "chở theo từ 03 người trở lên trên xe"
        "không nhường đường cho   "chuyển hướng không nhường quyền đi trước cho
         người đi bộ"             người đi bộ, xe lăn của người khuyết tật"

    ⇒ Vector search trượt khỏi đúng Điều (recall thấp), dù corpus CÓ đúng
      hành vi. Kênh lexical khớp theo CỤM TỪ (substring) nên bắt được các
      Điều đó.

Cách hoạt động:
    1. `canonical_phrases()`: map cách nói của user → cụm pháp lý trong corpus.
    2. Cypher đếm số phrase/token của câu hỏi xuất hiện trong
       (Article.title + Clause.text + Points.text).
    3. Trả về các Clause khớp, sắp xếp theo điểm khớp giảm dần.

Kênh này chỉ BỔ SUNG recall cho B4 — không thay thế vector search, không
đụng tới B5/B6/B7/B8.
"""
from __future__ import annotations

import re
from typing import Any

from app.core.config import log


# ============================================================
# CANONICAL PHRASES: cách nói của user → cụm pháp lý trong corpus
# ============================================================
# Mỗi cặp: (trigger trong câu hỏi, cụm pháp lý sẽ dùng để match corpus).
# Cụm pháp lý phải xuất hiện NGUYÊN VĂN trong Clause.text hoặc Point.text.
LEGAL_PHRASE_ALIASES: tuple[tuple[str, str], ...] = (
    # --- đèn tín hiệu ---
    ("vượt đèn đỏ", "đèn tín hiệu giao thông"),
    ("vượt đèn vàng", "đèn tín hiệu giao thông"),
    ("không chấp hành đèn", "đèn tín hiệu giao thông"),
    ("đèn đỏ", "đèn tín hiệu giao thông"),
    ("đèn vàng", "đèn tín hiệu giao thông"),
    ("đèn tín hiệu", "đèn tín hiệu giao thông"),
    # --- nhường đường ---
    (
        "không nhường đường cho người đi bộ",
        "không nhường quyền đi trước cho người đi bộ",
    ),
    (
        "không nhường đường",
        "không nhường quyền đi trước cho người đi bộ",
    ),
    ("nhường đường", "nhường quyền đi trước cho người đi bộ"),
    # --- chở quá số người ---
    ("chở quá số người", "chở theo từ 03 người trở lên trên xe"),
    ("chở 3 người", "chở theo từ 03 người trở lên trên xe"),
    ("chở 4 người", "chở theo từ 03 người trở lên trên xe"),
    ("chở quá số lượng người", "chở theo từ 03 người trở lên trên xe"),
    ("chở người", "chở theo từ 03 người trở lên trên xe"),
    # --- tốc độ ---
    ("quá tốc độ", "chạy quá tốc độ quy định"),
    ("vượt tốc độ", "chạy quá tốc độ quy định"),
    ("chạy quá tốc độ", "chạy quá tốc độ quy định"),
    ("tốc độ tối đa", "giới hạn tốc độ tối đa cho phép"),
    ("tốc độ", "tốc độ"),
    # --- cồn ---
    ("nồng độ cồn", "nồng độ cồn"),
    ("cồn", "nồng độ cồn"),
    # --- chiều đường ---
    ("đi ngược chiều", "đi ngược chiều của đường một chiều"),
    ("ngược chiều", "ngi ngược chiều của đường một chiều"),
    ("đi sai làn", "đi không đúng phần đường, làn đường quy định"),
    ("chuyển làn", "chuyển làn đường không đúng nơi cho phép"),
    # --- dừng/đỗ xe ---
    ("đậu xe", "đỗ xe"),
    ("dừng xe", "dừng xe, đỗ xe"),
    ("đỗ xe", "dỗ xe"),
    ("tạm dừng", "dừng xe, đỗ xe"),
    # --- mũ bảo hiểm ---
    ("mũ bảo hiểm", "mũ bảo hiểm cho người đi mô tô, xe máy"),
    ("đội mũ", "mũ bảo hiểm cho người đi mô tô, xe máy"),
    # --- giấy phép ---
    ("tước giấy phép", "tước quyền sử dụng giấy phép"),
    ("tước quyền sử dụng", "tước quyền sử dụng giấy phép"),
    ("giấy phép lái xe", "giấy phép lái xe"),
    ("gplx", "giấy phép lái xe"),
    # --- người đi bộ ---
    ("người đi bộ", "người đi bộ"),
    # --- hành vi khác ---
    ("rú ga", "rú ga"),
    ("còi", "còi"),
    ("lạng lách", "lạng lách"),
    ("đánh võng", "đánh võng"),
    ("không quan sát", "không quan sát"),
    ("tai nạn giao thông", "tai nạn giao thông"),
    ("không chấp hành hiệu lệnh", "không chấp hành hiệu lệnh"),
    ("hiệu lệnh", "hiệu lệnh"),
)


# ============================================================
# TOKENIZER
# ============================================================
_TOKEN_RE = re.compile(r"[\wà-ỹ]+", re.UNICODE)

# Stopword tiếng Việt — từ chức năng, không mang nghĩa pháp lý.
# Bỏ các từ này khỏi token match để tránh mọi clause đều "khớp".
_STOPWORDS = frozenset(
    """
    a an ao bao bị bởi bạn bao giờ cả các cái cần càng chỉ chiếc cho chứ có
    còn cùng cũng của cùng với đã đang đây để đến đều điều do đó được dưới
    gì hay hơn khi không là lại lên lúc mà mỗi một một này nên nếu ngay nhiều
    như nhưng những nơi nữa phải qua ra rằng rất rồi sau sẽ so sự tại theo
    thì trên trước từ từng và vẫn vào vậy vì việc với vừa bao nhiêu
    """.split()
)


_ACT_TRIGGER = re.compile(r"^(?:không|chạy|chở|đi|chuyển|dừng|đỗ|đậu|vượt|tạm dừng)\b")


def _strip_vi(text: str) -> str:
    """Lowercase + remove Vietnamese diacritics (shared with the scope module)."""
    from app.rag.steps.vehicle_scope import strip_vi_diacritics
    return strip_vi_diacritics(text or "")


def _vehicle_label(stripped_surface: str) -> str:
    """The canonical vehicle group for a diacritic-free surface form.

    The label is what the rest of the pipeline compares against, so it must
    be stable regardless of how the user typed the vehicle.
    """
    from app.rag.steps.vehicle_scope import vehicle_group_of_surface
    group = vehicle_group_of_surface(stripped_surface)
    return group or stripped_surface


# TASK07G4O A1: the aliases are ALSO matched against a diacritic-stripped
# copy of the question, so a user who types "chay qua toc do" still hits the
# corpus phrase "chạy quá tốc độ quy định". Short aliases are excluded from
# this pass because stripping makes them collide with ordinary words
# ("cồn" -> "con", "còi" -> "coi").
_MIN_STRIPPED_ALIAS_LEN = 6

_STRIPPED_ALIASES: tuple[tuple[str, str, str], ...] = tuple(
    (trigger, phrase, _strip_vi(trigger))
    for trigger, phrase in LEGAL_PHRASE_ALIASES
    if len(_strip_vi(trigger)) >= _MIN_STRIPPED_ALIAS_LEN
)


def canonical_phrases(query: str, *, require_action: bool = False) -> list[str]:
    """Map cách nói của user → danh sách cụm pháp lý để match corpus."""
    q = (query or "").lower()
    q = re.sub(r"\bđèn\s+(?:đã|vừa|đang)\s+(?:(?:chuyển|bật)(?:\s+sang)?\s+)?(?:màu\s+)?(đỏ|vàng)\b", r"đèn \1", q)
    out: list[str] = []
    for trigger, phrase in LEGAL_PHRASE_ALIASES:
        if (not require_action or _ACT_TRIGGER.match(trigger)) and trigger in q and phrase not in out:
            out.append(phrase)
    # TASK07G4O A1: the diacritic-free pass.
    plain = _strip_vi(q)
    for trigger, phrase, stripped in _STRIPPED_ALIASES:
        if require_action and not _ACT_TRIGGER.match(trigger):
            continue
        if stripped in plain and phrase not in out:
            out.append(phrase)
    return out


def _vehicle_mentions():
    """Matcher for the vehicle subject of a question or an article title.

    TASK07G4O A1: this used to build a regex from `_VEHICLE_TYPES`, which
    only matched accented wording. A user typing "oto chạy qua toc 12km/h"
    therefore had NO vehicle mention, so B4 could not tell the car articles
    from the specialised-vehicle ones.

    The matcher now runs against a diacritic-stripped copy of the text and
    uses the shared vehicle vocabulary from `app.rag.steps.vehicle_scope`,
    so the query side and the article-title side speak the same language.
    """
    from app.rag.steps.vehicle_scope import VEHICLE_SURFACE_FORMS_STRIPPED
    forms = sorted(VEHICLE_SURFACE_FORMS_STRIPPED, key=lambda v: (-len(v), v))
    return re.compile(r"(?<![a-z0-9])(?:" + "|".join(map(re.escape, forms)) + r")(?![a-z0-9])")


def vehicle_issue_branches(query, *, require_multiple=True):
    """Separate explicitly stated vehicle and conduct in the same part of a question.

    TASK07G4O A1: the vehicle mention is now searched in the diacritic-
    stripped text, so "oto chạy qua toc 12km/h" yields a branch. The
    VEHICLE LABEL is the canonical group, so the query side and the article
    title side are always comparable.
    """
    vehicles = _vehicle_mentions()
    branches = []
    plain_sentences = re.split(r"[,;.!?]", _strip_vi(query))
    accent_sentences = re.split(r"[,;.!?]", query.casefold())
    for sentence_plain, sentence in zip(plain_sentences, accent_sentences):
        mentions = list(vehicles.finditer(sentence_plain))
        for i, mention in enumerate(mentions):
            end = mentions[i+1].start() if i+1 < len(mentions) else len(sentence_plain)
            part = sentence[mention.start():end].strip()
            phrases = canonical_phrases(part, require_action=not require_multiple)
            if not phrases and i+1 < len(mentions) and re.fullmatch(r"\s*(?:và|với)\s*", sentence[mention.end():end]):
                tail = sentence[mentions[i+1].end():]
                if re.match(r"\s+(?:đều|cùng)\b", tail):
                    part = mention.group() + tail
                    phrases = canonical_phrases(part)
            if phrases:
                label = _vehicle_label(mention.group())
                branches.append((part, label, phrases))
    if require_multiple:
        return branches if len({v for _, v, _ in branches}) > 1 else []
    return branches if len(vehicles.findall(_strip_vi(query))) == 1 else []


def vehicle_group(vehicle):
    """Normalize names that share a legal subject; keep specialized vehicles distinct.

    TASK07G4O A1: the mapping now goes through the shared vehicle scope
    vocabulary, so a mention found in the QUERY and a mention found in an
    ARTICLE TITLE always collapse onto the same group. The specialised
    vehicle class stays distinct from `mô tô`, because the corpus applies a
    different penalty table to it.
    """
    if not vehicle:
        return None
    from app.rag.steps.vehicle_scope import vehicle_group_of_surface
    return vehicle_group_of_surface(vehicle)


def article_vehicle_group(title):
    """The vehicle subject an article title regulates, or None.

    TASK07G4O A1: the subject line of the article is the AUTHORITY on which
    vehicle class the article regulates. The title is matched against the
    diacritic-stripped vehicle vocabulary, so `người điều khiển xe ô tô
    ...` resolves to the same group as the user's `oto`.
    """
    if not title:
        return None
    subject = re.search(r"\bngười điều khiển\s+(.*)", title.casefold())
    if not subject:
        return None
    name = subject[1].removeprefix("xe ") if subject[1].startswith("xe mô tô") else subject[1]
    vehicle = _vehicle_mentions().match(_strip_vi(name))
    return vehicle_group(vehicle.group()) if vehicle else None


def query_tokens(query: str) -> list[str]:
    """Token nội dung của câu hỏi (bỏ stopword, bỏ chữ đơn)."""
    words = _TOKEN_RE.findall((query or "").lower())
    seen: list[str] = []
    for w in words:
        if len(w) > 1 and w not in _STOPWORDS and w not in seen:
            seen.append(w)
    return seen


# ============================================================
# CYPHER — lexical search trên Neo4j
# ============================================================
# Chấm điểm:
#   - Cụm pháp lý (phrase) trùng → điểm CAO (3 điểm/cụm) — đây là tín hiệu
#     mạnh nhất vì cụm pháp lý gần như là duy nhất trong corpus.
#   - Token đơn trùng → điểm thấp (1 điểm/token).
# Điểm dùng để sort; sau đó B4 quy đổi sang score để hòa vào vector score.
NEO4J_LEXICAL_SEARCH = """
MATCH (d:Document)-[:HAS_CHAPTER]->(ch:Chapter)-[:HAS_ARTICLE]->(a:Article)
WHERE a.document_id = d.id AND ch.document_id = d.id
  AND ($doc_types IS NULL OR d.type IN $doc_types)
  AND ($document_ids IS NULL OR d.id IN $document_ids)
  AND ($as_of IS NULL OR all(start IN [d.date_enacted,d.date_effective]
       WHERE start IS NULL OR NOT (toString(start) =~ '[0-9]{4}-[0-9]{2}-[0-9]{2}') OR toString(start)<=$as_of))
OPTIONAL MATCH (a)-[:HAS_CLAUSE]->(c:Clause)
WHERE c.document_id = d.id
OPTIONAL MATCH (c)-[:HAS_POINT]->(p:Point)
WHERE p.document_id = d.id
WITH d, ch, a, c, collect(p.text) AS ptexts
WITH d, ch, a, c,
     toLower(coalesce(a.title, '')) AS atitle,
     toLower(coalesce(c.text, CASE WHEN c IS NULL THEN a.text ELSE '' END, '')) AS ctext,
     toLower(reduce(s = '', pt IN ptexts | s + ' ' + pt)) AS ptext,
     $phrases AS phrases,
     $tokens AS tokens
WITH d, ch, a, c,
     size([t IN tokens WHERE atitle CONTAINS t]) AS title_hits,
     3 * size([t IN phrases WHERE atitle CONTAINS t OR ctext CONTAINS t OR ptext CONTAINS t]) +
     1 * size([t IN tokens  WHERE atitle CONTAINS t OR ctext CONTAINS t OR ptext CONTAINS t])
       AS hits
WHERE hits > 0
RETURN d.id AS document_id,
       d.type AS document_type,
       d.number AS document_number,
       d.title AS document_title,
       d.issuing_authority AS document_issuing_authority,
       d.date_enacted AS document_date_enacted,
       d.date_effective AS document_date_effective,
       ch.id AS chapter_id,
       ch.number AS chapter_number,
       ch.title AS chapter_title,
       a.id AS article_id,
       a.number AS article_number,
       a.title AS article_title,
       c.id AS clause_id,
       c.number AS clause_number,
       title_hits,
       hits
ORDER BY hits DESC, toInteger(a.number), toInteger(c.number)
LIMIT $limit
"""


def lexical_search(
    neo_session,
    query: str,
    *,
    limit: int = 30,
    doc_types: list[str] | None = None,
    document_ids: list[str] | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Tìm Clause khớp từ khóa của câu hỏi (kênh lexical bổ sung cho vector).

    Args:
        neo_session: context manager `engine.neo_session()`.
        query:        câu hỏi (đã clean/resolved nếu có).
        limit:        số Clause tối đa trả về.
        doc_types:    lọc theo loại văn bản (vd ["Nghị định"]).

    Returns:
        list dict (đã sort theo điểm khớp giảm dần).
    """
    phrases = canonical_phrases(query)
    tokens = query_tokens(query)
    from app.rag.grounding_checks import plate_registration_mismatch
    if plate_registration_mismatch(query):
        phrases += ["biển số không đúng", "biển số không đúng với chứng nhận đăng ký", "biển số không phù hợp"]
    if not phrases and not tokens:
        return []

    try:
        with neo_session() as s:
            rows = s.run(
                NEO4J_LEXICAL_SEARCH,
                phrases=phrases,
                tokens=tokens,
                limit=int(limit),
                doc_types=doc_types or None,
                document_ids=document_ids,
                as_of=as_of,
            )
            return [dict(r) for r in rows]
    except Exception as exc:
        log.warning("Lexical search failed (query=%r): %s", query, exc)
        return []


def lexical_score_map(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Chuyển danh sách row lexical → {clause_id: score 0..1}.

    Điểm được chuẩn hoá theo max hits trong cùng tập kết quả, để hòa được
    vào score của Pinecone (thang 0..1).
    """
    if not rows:
        return {}
    max_hits = max(float(r.get("hits") or 0.0) for r in rows)
    if max_hits <= 0:
        return {}
    out: dict[str, float] = {}
    for r in rows:
        cid = r.get("clause_id") or r.get("article_id")
        if not cid:
            continue
        score = float(r.get("hits") or 0.0) / max_hits
        # Giữ điểm cao nhất nếu cùng clause xuất hiện nhiều lần.
        if score > out.get(cid, 0.0):
            out[cid] = score
    return out
