"""Trích metadata cấp văn bản từ nội dung file .doc/.docx đã parse.

Vì sao cần module này:
    `LegalStructureParser` chỉ lo phần *cấu trúc* (Chương → Điều → Khoản →
    Điểm). Metadata cấp văn bản (số hiệu, loại văn bản, ngày ban hành, ngày
    hiệu lực, cơ quan ban hành) nằm ở phần đầu file (header) và phần cuối
    (điều khoản hiệu lực) — parser bỏ qua ⇒ Pinecone/Neo4j lưu
    `document_type = "Văn bản"`, `document_number = ""` ⇒ intent boost
    (B4b/B4c) không hoạt động, citation ghi sai.

Module này đọc danh sách paragraph đã trích và trả về dict metadata theo
đúng key mà `document_processing_service` dùng:
    number, title, type, status, date_enacted, date_effective, issuing_authority

Cách hoạt động:
    1. `Số: 168/2024/NĐ-CP`      → number + type (Nghị định / Luật / ...)
    2. `Hà Nội, ngày 26 tháng 12 năm 2024` → date_enacted
    3. `NGHỊ ĐỊNH` + tiêu đề      → title
    4. `có hiệu lực thi hành từ ngày 01 tháng 01 năm 2025` → date_effective
    5. `CHÍNH PHỦ` / `TM. CHÍNH PHỦ` → issuing_authority
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any, Dict, Iterable, List, Optional

# ============================================================
# Patterns
# ============================================================
# Số hiệu văn bản: "Số: 168/2024/NĐ-CP"
DOC_NUMBER_PATTERN = re.compile(
    r"Số\s*:\s*([0-9A-Za-zÀ-ỹ]+/(?:[0-9]{4}/)?[A-ZĐ][A-ZĐ0-9-]*)",
    re.IGNORECASE,
)

# Ngày ban hành trên header: "Hà Nội, ngày 26 tháng 12 năm 2024"
ENACTED_DATE_PATTERN = re.compile(
    r"ngày\s+(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})",
    re.IGNORECASE,
)

# Ngày có hiệu lực: "có hiệu lực thi hành từ ngày 01 tháng 01 năm 2025"
EFFECTIVE_DATE_PATTERN = re.compile(
    r"có\s+hiệu\s+lực\s+thi\s+hành\s+từ\s+ngày\s+"
    r"(\d{1,2})\s+tháng\s+(\d{1,2})\s+năm\s+(\d{4})",
    re.IGNORECASE,
)

# Tên loại văn bản ở tiêu đề: "NGHỊ ĐỊNH", "LUẬT", "PHÁP LỆNH", "QUYẾT ĐỊNH"
# Dùng để nhận diện TIÊU ĐỀ văn bản nằm ở đầu paragraph (Word hay gộp
# "NGHỊ ĐỊNH" + tiêu đề vào cùng 1 paragraph, ngăn bởi \x0b).
DOC_TYPE_HEADING_PATTERN = re.compile(
    r"^\s*(NGHỊ\s*ĐỊNH|NGHỊ\s*QUYẾT|LUẬT|PHÁP\s*LỆNH|QUYẾT\s*ĐỊNH|THÔNG\s*TƯ)\s*$",
    re.IGNORECASE,
)

# Cùng pattern nhưng KHÔNG neo cuối — dùng cho paragraph gộp heading + tiêu đề.
DOC_TYPE_PREFIX_PATTERN = re.compile(
    r"^\s*(NGHỊ\s*ĐỊNH|NGHỊ\s*QUYẾT|LUẬT|PHÁP\s*LỆNH|QUYẾT\s*ĐỊNH|THÔNG\s*TƯ)\b\s*",
    re.IGNORECASE,
)

# Cơ quan ban hành (dòng đầu file hoặc cuối file)
ISSUING_AUTHORITY_PATTERN = re.compile(
    r"^\s*(TM\.\s*)?(CHÍNH\s*PHỦ|QUỐC\s*HỘI|BỘ\s+[A-ZÀ-ỸĐ\s]+|"
    r"CỤC\s+[A-ZÀ-ỸĐ\s]+|TỔNG\s+[A-ZÀ-ỸĐ\s]+)\s*$",
    re.IGNORECASE,
)

# Tháng tiếng Việt → số
_MONTHS = {
    "01": 1, "1": 1,
    "02": 2, "2": 2,
    "03": 3, "3": 3,
    "04": 4, "4": 4,
    "05": 5, "5": 5,
    "06": 6, "6": 6,
    "07": 7, "7": 7,
    "08": 8, "8": 8,
    "09": 9, "9": 9,
    "10": 10,
    "11": 11,
    "12": 12,
}

# Trailing junk Word hay chèn vào paragraph (ký tự \x07 = cell marker)
_JUNK_RE = re.compile(r"[\x00-\x08\x0b\x0c\x07]")

# Số ký tự tối đa để coi là tiêu đề văn bản
_TITLE_MAX_LEN = 400

# A short document's first 40 paragraphs may already contain legal provisions.
_BODY_START = re.compile(
    r"^(?:Điều\s+\d+[A-Za-z]?\s*[.:]|CHƯƠNG\s+[IVXLCDM]+\b|Mục\s+(?:\d+|[IVX]+)\b)",
    re.IGNORECASE,
)


# ============================================================
# Helpers
# ============================================================
def _clean(text: str) -> str:
    """Loại ký tự điều khiển của Word và gộp whitespace."""
    t = _JUNK_RE.sub(" ", text or "")
    t = t.replace("\x0b", " ").replace("\n", " ")
    return re.sub(r"\s+", " ", t).strip()


def _iso(d: int, m: int, y: int) -> str:
    try:
        return date(y, m, d).isoformat()
    except ValueError as exc:
        raise ValueError(f"INVALID_METADATA_DATE: {y:04d}-{m:02d}-{d:02d}; source review required") from exc


_LEGAL_TYPES_BY_SERIES = {
    "ND": "Nghị định",
    "NQ": "Nghị quyết",
    "PL": "Pháp lệnh",
    "QD": "Quyết định",
    "TT": "Thông tư",
    "TTLT": "Thông tư liên tịch",
}


def classify_legal_document_type(number: str, parsed_type: Optional[str] = None) -> Optional[str]:
    """Prefer an explicit series code, then a recognized source heading."""
    normalized = "/".join(part.strip() for part in (number or "").upper().replace("Đ", "D").split("/"))
    if re.fullmatch(r"[0-9]+/[0-9]{4}/QH[0-9]*", normalized):
        # A bare Quốc hội suffix is shared by laws and some resolutions.
        return "Nghị quyết" if parsed_type == "Nghị quyết" else "Luật"
    series = re.fullmatch(r"[0-9]+/(?:[0-9]{4}/)?([A-Z]+)(?:-[A-Z0-9]+)*", normalized)
    if series and (legal_type := _LEGAL_TYPES_BY_SERIES.get(series[1])):
        return legal_type
    if parsed_type == "Luật" or parsed_type in _LEGAL_TYPES_BY_SERIES.values():
        return parsed_type
    return None


def _detect_type_from_heading(heading: str) -> Optional[str]:
    """Đoán loại văn bản từ tiêu đề ("NGHỊ ĐỊNH" → "Nghị định")."""
    if not heading:
        return None
    h = heading.upper()
    if "NGHỊ ĐỊNH" in h or "NGHI DINH" in h:
        return "Nghị định"
    if "NGHỊ QUYẾT" in h:
        return "Nghị quyết"
    if "PHÁP LỆNH" in h or "PHAP LENH" in h:
        return "Pháp lệnh"
    if "QUYẾT ĐỊNH" in h or "QUYET DINH" in h:
        return "Quyết định"
    if "THÔNG TƯ" in h or "THONG TU" in h:
        return "Thông tư"
    if re.search(r"\bLUẬT\b", h) or re.search(r"\bLUAT\b", h):
        return "Luật"
    return None


def _normalize_authority(raw: str) -> str:
    """Chuẩn hoá tên cơ quan ban hành: bỏ 'TM.', title-case lại phần chính."""
    if not raw:
        return ""
    t = _clean(raw)
    t = re.sub(r"^TM\.?\s*", "", t, flags=re.IGNORECASE).strip()
    if not t:
        return ""
    # Bỏ phần sau dấu phẩy nếu là "TM. CHÍNH PHỦ, KT. ..." style
    t = t.split(",")[0].strip()
    return t


# ============================================================
# Main extractor
# ============================================================
def extract_document_metadata(paragraphs: Iterable[Any]) -> Dict[str, Any]:
    """Trích metadata cấp văn bản từ paragraphs.

    Args:
        paragraphs: iterable các object có thuộc tính `.text`.

    Returns:
        dict với các key có thể thiếu (chỉ gán key khi tìm được):
            number, title, type, status, date_enacted, date_effective,
            issuing_authority
    """
    texts: List[str] = []
    for p in paragraphs:
        raw = getattr(p, "text", None)
        if raw is None and isinstance(p, dict):
            raw = p.get("text")
        if raw:
            texts.extend(t for line in str(raw).splitlines() if (t := _clean(line)))

    meta: Dict[str, Any] = {}
    if not texts:
        return meta

    head: List[str] = []
    for text in texts[:40]:
        if _BODY_START.match(text):
            break
        head.append(text)

    # ---- 1. Số hiệu + loại văn bản ----
    number = ""
    for t in head:
        m = DOC_NUMBER_PATTERN.search(t)
        if m:
            number = m.group(1).strip()
            break
    if number:
        meta["number"] = number

    # ---- 2. Ngày ban hành (header) ----
    # Chỉ lấy trong header, tránh nhầm với ngày trong nội dung điều khoản.
    for t in head:
        m = ENACTED_DATE_PATTERN.search(t)
        if m and ("tháng" in t.lower()) and ("ngày" in t.lower()):
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            meta["date_enacted"] = _iso(d, mo, y)
            break

    # ---- 3. Loại văn bản & tiêu đề từ heading ----
    heading_type = None
    for i, t in enumerate(head):
        # 3a. Paragraph gộp heading + tiêu đề: "NGHỊ ĐỊNH\x0bQuy định ..."
        m_prefix = DOC_TYPE_PREFIX_PATTERN.match(t)
        if m_prefix and not DOC_TYPE_HEADING_PATTERN.match(t):
            heading_type = _detect_type_from_heading(m_prefix.group(1))
            title = t[m_prefix.end() :].strip()
            # Bỏ dấu phân cách cell/line còn sót.
            title = re.sub(r"^[\s\x00-\x08\x0b\x0c\x07]+", "", title)
            title = re.sub(r"[\x00-\x08\x0b\x0c\x07]+", " ", title)
            title = re.sub(r"\s+", " ", title).strip()
            if title and len(title) <= _TITLE_MAX_LEN:
                meta["title"] = title
            break

        if DOC_TYPE_HEADING_PATTERN.match(t):
            heading_type = _detect_type_from_heading(t)
            # Tiêu đề = các paragraph ngay sau heading (loại trừ "Căn cứ...")
            title_parts: List[str] = []
            for nxt in head[i + 1 : i + 6]:
                if nxt.lower().startswith("căn cứ"):
                    break
                if DOC_TYPE_HEADING_PATTERN.match(nxt):
                    break
                title_parts.append(nxt)
            title = " ".join(t for t in title_parts if t).strip()
            if title and len(title) <= _TITLE_MAX_LEN:
                meta["title"] = title
            break

    if doc_type := classify_legal_document_type(number, heading_type):
        meta["type"] = doc_type

    # ---- 4. Ngày có hiệu lực ----
    effective_lines = [t for t in texts if EFFECTIVE_DATE_PATTERN.search(t)]
    general_lines = [t for t in effective_lines if re.match(r"^(?:\d+[.)]\s*)?(?:Nghị định|Luật|Thông tư|Quyết định|Pháp lệnh) này có hiệu lực", t, re.I)]
    unscoped = [t for t in effective_lines if not re.search(r"(?:quy định|khoản|điểm|Điều\s+\d)", t[:EFFECTIVE_DATE_PATTERN.search(t).start()], re.I)]
    for t in general_lines or unscoped:
        m = EFFECTIVE_DATE_PATTERN.search(t)
        if m:
            d, mo, y = int(m.group(1)), int(m.group(2)), int(m.group(3))
            meta["date_effective"] = _iso(d, mo, y)
            break

    scoped = [t for t in effective_lines if t not in general_lines]
    if scoped:
        meta["effective_date_notes"] = "\n".join(scoped)
    # ---- 5. Cơ quan ban hành ----
    # Ưu tiên dòng ký ở cuối ("TM. CHÍNH PHỦ"), fallback dòng đầu ("CHÍNH PHỦ").
    for t in head:
        if ISSUING_AUTHORITY_PATTERN.match(t):
            meta["issuing_authority"] = _normalize_authority(t)
            break
    operative = []
    for t in texts:
        if re.match(r"^PHỤ LỤC\b", t, re.I): break
        operative.append(t)
    for t in reversed(operative[-40:]) if "issuing_authority" not in meta else []:
        if ISSUING_AUTHORITY_PATTERN.match(t):
            authority = _normalize_authority(t)
            if authority:
                meta["issuing_authority"] = authority
                break
    if "issuing_authority" not in meta:
        for t in head:
            if ISSUING_AUTHORITY_PATTERN.match(t):
                authority = _normalize_authority(t)
                if authority:
                    meta["issuing_authority"] = authority
                    break

    # ---- 6. Trạng thái hiệu lực ----
    meta["status"] = "active"

    return meta


def metadata_source_evidence(paragraphs: Iterable[Any]) -> List[dict]:
    """Internal review ledger, not fields added to the public law.json schema."""
    evidence = []
    body_started = False
    annex_started = False
    for index, para in enumerate(paragraphs, 1):
        raw = getattr(para, "text", None) if not isinstance(para, dict) else para.get("text")
        for line in str(raw or "").splitlines():
            text = _clean(line)
            if _BODY_START.match(text): body_started = True
            if re.match(r"^PHỤ LỤC\b", text, re.I): annex_started = True
            kind = None
            if not body_started and DOC_NUMBER_PATTERN.search(text): kind = "header_number"
            elif not body_started and ENACTED_DATE_PATTERN.search(text): kind = "header_date"
            elif not body_started and ISSUING_AUTHORITY_PATTERN.match(text): kind = "header_authority"
            elif EFFECTIVE_DATE_PATTERN.search(text): kind = "effective_statement"
            elif ISSUING_AUTHORITY_PATTERN.match(text): kind = "annex_authority_ignored" if annex_started else "signature_candidate"
            if kind:
                evidence.append({"paragraph": index, "text": text, "kind": kind,
                                 "source_filename": getattr(para, "source_filename", "")})
    return evidence
