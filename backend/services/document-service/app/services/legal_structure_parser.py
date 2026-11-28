"""LegalStructureParser: state-machine parse Vietnamese legal document paragraphs.

Cấu trúc hierarchy:
    Document → Chapter (Chương I/II/...) → Section (Mục 1/2/...)
        → Article (Điều 1/2/...) → Clause (Khoản 1/2/...) → Point (a/b/c/đ/...)

Two modes:
- ORIGINAL  : full structure (Chapter → Section → Article → Clause → Point)
- AMENDMENT : flat articles only (each article = one change, target in title/body)

State machine transitions (ORIGINAL mode):
    INIT → CHAPTER → ARTICLE → (CLAUSE → POINT) → ARTICLE
                ↓        ↓
            SECTION   CHAPTER

Algorithm:
1. Iterate through paragraphs from docx_parser (already ordered by page)
2. Classify each paragraph: CHAPTER | SECTION | ARTICLE | CLAUSE | POINT | BODY
3. Build hierarchical JSON matching doc/document/schema.json

ID format:
- Chapter   : {doc_id}-CH-{roman}  e.g. D168-2024-ND-CP-CH-I
- Section   : {doc_id}-M-{number}  e.g. D168-2024-ND-CP-M-1
- Article   : {doc_id}-A-{number}  e.g. D168-2024-ND-CP-A-1
- Clause    : {article_id}-K{number}
- Point     : {clause_id}-P{letter}
"""
from __future__ import annotations

import logging
import hashlib
import re
from dataclasses import dataclass, field
from typing import Dict, List, Literal, Optional, Tuple

from app.services.docx_parser import Paragraph
from app.services.document_metadata_extractor import extract_document_metadata, metadata_source_evidence
from app.services.document_integrity import DocumentIntegrityError, validate_document_integrity

log = logging.getLogger("document-service.legal_parser")

# ============================================================
# Patterns
# ============================================================
# CHƯƠNG I / CHƯƠNG II / ...
# Match exact line like "Chương I" or "CHƯƠNG II" (possibly followed by space)
# Be strict to avoid matching body text containing "chương" as a word.
CHAPTER_PATTERN = re.compile(
    r"^\s*CHƯƠNG\s+([IVXLCDM]+)\s*$",  # Standalone header
    re.IGNORECASE,
)

# Mục 1 / Mục 2 / ...
SECTION_PATTERN = re.compile(
    r"^\s*Mục\s+(\d+|[IVX]+)\b", re.IGNORECASE
)

# Điều 1. Tiêu đề hoặc Điều 1: Tiêu đề
ARTICLE_PATTERN = re.compile(
    r"^\s*Điều\s+(\d+[A-Za-z]?)\s*[.:]\s*(.*)$"
)

# Khoản 1 / 1. (inline clause marker inside article text)
# Chuẩn: "1. Nội dung" hoặc "Khoản 1. Nội dung" hoặc "(1) Nội dung"
CLAUSE_PATTERNS = [
    re.compile(r"^\s*(?:Khoản\s+)?\(?\s*(\d+)\s*[.):]\s*(.*)$"),  # (1) or Khoản 1. or 1.
]

# Điểm: a) / b) / c) / đ) / e) ... (lowercase letter + Vietnamese diacritics letter)
# Only used in ORIGINAL mode. In AMENDMENT mode, points are quoted content
# that should stay inside the clause text (not extracted as separate points).
POINT_PATTERN = re.compile(r"^\s*([a-zđ])\s*[.):]\s*(.*)$")

# Sửa đổi / bổ sung / thay thế / xoá bỏ (amendment indicators in article body)
AMENDMENT_INDICATOR = re.compile(
    r"(?:sửa\s+đổi|bổ\s sung|thay\s+thế|xoá\s+bỏ|"
    r"bổ\s+sung\s+khoản|bổ\s+sung\s+điểm|sửa\s+đổi\s+khoản|sửa\s+đổi\s+điểm)\s+"
    r"(?:Điều|khoản|điểm)",
    re.IGNORECASE,
)

# Roman numeral → int (I=1, II=2, ..., XXXIV=34)
ROMAN_MAP = {
    "I": 1, "II": 2, "III": 3, "IV": 4,
    "V": 5, "VI": 6, "VII": 7, "VIII": 8, "IX": 9, "X": 10,
    "XI": 11, "XII": 12, "XIII": 13, "XIV": 14, "XV": 15, "XVI": 16,
    "XVII": 17, "XVIII": 18, "XIX": 19, "XX": 20,
    "XXI": 21, "XXII": 22, "XXIII": 23, "XXIV": 24, "XXV": 25,
    "XXVI": 26, "XXVII": 27, "XXVIII": 28, "XXIX": 29, "XXX": 30,
    "XXXI": 31, "XXXII": 32, "XXXIII": 33, "XXXIV": 34,
}


def _normalize_roman(roman: str) -> str:
    """Return uppercase Roman numeral."""
    return roman.strip().upper()


def _roman_to_str(roman: str) -> str:
    return _normalize_roman(roman)


# ============================================================
# Dataclasses
# ============================================================
@dataclass
class Point:
    id: str
    document_id: str
    clause_id: str
    number: str  # "a", "b", "c", "đ", "e"...
    text: str


@dataclass
class Clause:
    id: str
    document_id: str
    article_id: str
    number: str  # "1", "2", "3a", "10"...
    text: str  # raw text của khoản (không bao gồm points)
    points: List[Point] = field(default_factory=list)

    def full_text(self) -> str:
        pts = "\n".join(f"{p.number}) {p.text}" for p in self.points)
        return f"{self.text}\n{pts}".strip() if pts else self.text


@dataclass
class Article:
    id: str
    document_id: str
    chapter_id: str
    section_id: Optional[str]
    number: str  # "1", "2", "3a"...
    title: str
    text: str  # Article-only body/lead; full aggregate is built without mutation.
    clauses: List[Clause] = field(default_factory=list)

    def build_text(self) -> str:
        """Serialize the lead, clauses and points once; safe to call repeatedly."""
        lines: List[str] = [self.text] if self.text else []
        for cl in self.clauses:
            lines.append(f"{cl.number}. {cl.full_text()}")
        return "\n".join(lines)


@dataclass
class Section:
    id: str
    document_id: str
    chapter_id: str
    number: str
    title: str
    articles: List[Article] = field(default_factory=list)


@dataclass
class Chapter:
    id: str
    document_id: str
    number: str  # Roman: "I", "II", ...
    title: str
    sections: List[Section] = field(default_factory=list)
    articles: List[Article] = field(default_factory=list)  # articles directly in chapter


# ============================================================
# State Machine
# ============================================================
class ParseMode:
    ORIGINAL = "original"
    AMENDMENT = "amendment"


class State:
    INIT = "init"
    CHAPTER = "chapter"
    SECTION = "section"
    ARTICLE = "article"
    CLAUSE_BODY = "clause_body"  # inline clause inside article text


class LegalStructureParser:
    """State-machine parser for Vietnamese legal documents.

    Parameters
    ----------
    doc_id : str
        Document ID, e.g. "D168-2024-ND-CP"
    mode : str
        ORIGINAL or AMENDMENT
    source_filenames : List[str]
        For logging / multi-file tracking.
    """

    def __init__(
        self,
        doc_id: str,
        mode: str = ParseMode.ORIGINAL,
        source_filenames: Optional[List[str]] = None,
        operative_points: bool = False,
    ):
        self.operative_points = operative_points
        self.doc_id = doc_id
        self.mode = mode
        self.source_filenames = source_filenames or []

        # --- State ---
        self.state = State.INIT
        self.current_chapter: Optional[Chapter] = None
        self.current_section: Optional[Section] = None
        self.current_article: Optional[Article] = None
        self.current_clause: Optional[Clause] = None
        self._pending_clause_text: str = ""  # text buffer for current inline clause

        # --- Output ---
        self.chapters: List[Chapter] = []
        # Metadata cấp văn bản (number/type/title/dates/authority) — fill trong
        # feed_paragraphs() từ nội dung file.
        self.document_meta: Dict[str, Any] = {}

        # --- Counters ---
        self._article_counter: int = 0  # for AMENDMENT mode (sequential)
        self.review_diagnostics = {"source_lines": [], "duplicate_labels": [], "boundaries": [], "metadata_provenance": [], "paragraph_ledger": [], "line_ledger": []}
        self._source_writes = []
        self._source_event = None
        self._quote_depth = 0
        self._nonoperative = False
        self._nonoperative_text = []
        self._section_ids = set()

        # Stats
        self._stats = {"chapters": 0, "sections": 0, "articles": 0, "clauses": 0, "points": 0}

    # ============================================================
    # Public API
    # ============================================================
    def feed_paragraphs(self, paragraphs: List[Paragraph]) -> None:
        """Main entry: feed ordered paragraphs through state machine."""
        # Trích metadata cấp văn bản TRƯỚC khi parse (header + điều khoản
        # hiệu lực nằm ngoài cấu trúc Chương/Điều/Khoản/Điểm).
        self.document_meta = extract_document_metadata(paragraphs)
        self.review_diagnostics["metadata_provenance"] = metadata_source_evidence(paragraphs)

        for para in paragraphs:
            entry = {"paragraph_number": len(self.review_diagnostics['paragraph_ledger']) + 1,
                     "source_filename": para.source_filename,
                     "raw_sha256": hashlib.sha256(para.text.encode('utf-8')).hexdigest(),
                     "destinations": [], "disposition": "DOCUMENT_HEADER_UNMAPPED"}
            # Receipts originate at actual writes, never from the final state or
            # a search for matching text. Retain empty/control source coordinates.
            offset = 0
            for line_number, raw_line in enumerate(para.text.splitlines(keepends=True) or [''], 1):
                line = raw_line.rstrip('\r\n\v\f\x1c\x1d\x1e\x85\u2028\u2029')
                event = {'paragraph_number': entry['paragraph_number'], 'line_number': line_number,
                         'source_filename': para.source_filename, 'page_hint': para.page_hint,
                         'source_char_start': offset, 'source_char_end': offset + len(raw_line),
                         'raw_text': raw_line, 'raw_sha256': hashlib.sha256(raw_line.encode('utf-8')).hexdigest(),
                         'ownership_origin': 'parser_write', 'destinations': [],
                         'aggregate_destinations': [], 'diagnostic': 'UNMAPPED'}
                self.review_diagnostics['line_ledger'].append(event)
                self._source_event = event
                if any(c.isprintable() and not c.isspace() for c in line):
                    self._process_paragraph(Paragraph(line, para.source_filename, para.page_hint))
                else:
                    event['reason'] = 'BLANK_OR_CONTROL_ONLY'
                self._source_event = None
                offset += len(raw_line)
            self.review_diagnostics['paragraph_ledger'].append(entry)

        # Flush last article/clause
        self._flush_article()
        self._flush_chapter()
        self._resolve_source_writes()

    def _record_source_write(self, owner, field, fragment, start=0):
        """Record the precise object occurrence and range changed by this line."""
        if self._source_event is not None:
            self._source_writes.append((self._source_event, owner, field, start, fragment))

    def _resolve_source_writes(self):
        """Resolve object references to array paths after flush; IDs may collide."""
        locations = {}
        counts = {}
        def add(node, path, parent_path, parent_id, article=None):
            counts[node.id] = counts.get(node.id, 0) + 1
            locations[id(node)] = {'id': node.id, 'path': path, 'parent_path': parent_path,
                                  'parent_id': parent_id, 'id_occurrence': counts[node.id],
                                  'occurrence': int(path.rsplit('/', 1)[-1]) + 1,
                                  'kind': type(node).__name__, 'article_path': article}
        def articles(items, path, parent):
            for ai, art in enumerate(items):
                ap = f'{path}/articles/{ai}'
                add(art, ap, path, parent.id)
                for ci, clause in enumerate(art.clauses):
                    cp = f'{ap}/clauses/{ci}'
                    add(clause, cp, ap, art.id, ap)
                    for pi, point in enumerate(clause.points):
                        add(point, f'{cp}/points/{pi}', cp, clause.id, ap)
        for ci, chapter in enumerate(self.chapters):
            path = f'chapters/{ci}'
            add(chapter, path, 'document', self.doc_id)
            articles(chapter.articles, path, chapter)
            for si, section in enumerate(chapter.sections):
                sp = f'{path}/sections/{si}'
                add(section, sp, path, chapter.id)
                articles(section.articles, sp, section)
        for event in self.review_diagnostics['line_ledger']:
            event['destinations'] = []
            event['aggregate_destinations'] = []
        for event, owner, field, start, fragment in self._source_writes:
            location = locations.get(id(owner)) if owner is not None else {
                'id': self.doc_id, 'path': 'document', 'parent_path': None,
                'parent_id': None, 'occurrence': 1, 'id_occurrence': 1, 'kind': 'Document'}
            if location is None:
                event['reason'] = 'WRITE_TARGET_NOT_SERIALIZED'
                continue
            destination = {**location, 'field': field, 'start': start, 'end': start + len(fragment),
                           'expected_text': fragment, 'ownership': 'direct'}
            event['destinations'].append(destination)
            if field == 'text' and location.get('article_path'):
                event['aggregate_destinations'].append({'path': location['article_path'], 'field': 'text',
                    'ownership': 'derived_aggregate', 'establishes_source_ownership': False})
        for entry in self.review_diagnostics['paragraph_ledger']:
            entry['destinations'] = [d for e in self.review_diagnostics['line_ledger']
                                     if e['paragraph_number'] == entry['paragraph_number'] for d in e['destinations']]
            entry['disposition'] = 'PARSED' if entry['destinations'] else 'DOCUMENT_HEADER_UNMAPPED'

    @staticmethod
    def _source_path(document, path):
        value = document
        for part in path.split('/'):
            value = value[int(part)] if isinstance(value, list) else value[part]
        return value

    def verify_source_ledger(self, document):
        """Verify exact destination/range/parent, without any substring fallback."""
        from copy import deepcopy
        rows = deepcopy(self.review_diagnostics['line_ledger'])
        for event in rows:
            event['diagnostic'] = 'UNMAPPED'
            if not event['destinations']:
                continue
            if event.get('ownership_origin') != 'parser_write':
                event['diagnostic'] = 'AMBIGUOUS'
                continue
            event['diagnostic'] = 'PRESERVED'
            for dest in event['destinations']:
                try:
                    node = self._source_path(document, dest['path'])
                    parent = self._source_path(document, dest['parent_path']) if dest['parent_path'] else None
                    declared_parent = node.get({'Point':'clause_id', 'Clause':'article_id', 'Section':'chapter_id'}.get(dest['kind'], ''))
                    if (node.get('id') != dest['id'] or (parent and parent.get('id') != dest['parent_id'])
                            or (declared_parent is not None and declared_parent != dest['parent_id'])
                            or (dest['kind'] != 'Document' and node.get('document_id') != self.doc_id)):
                        event['diagnostic'] = 'WRONG_OWNER'
                        break
                    if dest['kind'] == 'Article':
                        ch = self._source_path(document, '/'.join(dest['path'].split('/')[:2]))
                        expected_section = parent['id'] if '/sections/' in dest['parent_path'] else None
                        if node.get('chapter_id') != ch['id'] or node.get('section_id') != expected_section:
                            event['diagnostic'] = 'WRONG_OWNER'
                            break
                    value = node.get(dest['field'])
                    if not isinstance(value, str) or value[dest['start']:dest['end']] != dest['expected_text']:
                        event['diagnostic'] = 'CONTENT_MISMATCH'
                        break
                except (KeyError, IndexError, TypeError, ValueError):
                    event['diagnostic'] = 'UNMAPPED'
                    break
        return rows

    def build_document_dict(self) -> Dict:
        """Build final JSON dict matching doc/document/schema.json."""
        document: Dict[str, Any] = {
            "id": self.doc_id,
            "source_file": ", ".join(self.source_filenames),
        }
        # Ghi đè các key rỗng bằng giá trị đã trích từ nội dung file.
        # (id/source_file luôn giữ nguyên — trích từ nội dung không có.)
        for key, value in (self.document_meta or {}).items():
            if value in (None, ""):
                continue
            document[key] = value

        if self._nonoperative_text:
            document["part_note"] = "\n".join(self._nonoperative_text)
        doc_dict = {
            "schema_version": "1.1.0",
            "document": document,
            "chapters": self._build_chapters_list(),
        }
        # Keep event identity: write receipts may be resolved again after feeding
        # another source file following an intermediate review build.
        for event, checked in zip(self.review_diagnostics['line_ledger'], self.verify_source_ledger(doc_dict)):
            event.update(checked)
        try:
            validate_document_integrity(doc_dict)
        except DocumentIntegrityError as exc:
            exc.review_diagnostics = self.review_diagnostics
            # Review-only rejected payload: never return invalid data as a
            # successful parse, never modify legal labels or technical IDs.
            exc.review_document = doc_dict
            exc.review_only = True
            raise
        if self._quote_depth:
            exc = DocumentIntegrityError("UNCLOSED_QUOTATION: source review required")
            exc.review_diagnostics = self.review_diagnostics
            raise exc
        return doc_dict

    # ============================================================
    # Paragraph classification
    # ============================================================
    def _classify(self, text: str) -> Tuple[str, Dict]:
        """Classify a paragraph line. Returns (type, groups).

        Mode-dependent:
        - ORIGINAL: full structure (CHAPTER → SECTION → ARTICLE → CLAUSE → POINT)
        - AMENDMENT: flat articles only — points are quoted content kept in clause
        """
        text_stripped = text.strip()

        # Short body lines are still content; skip only empty lines.
        if not text_stripped:
            return "skip", {}

        # CHAPTER
        m = CHAPTER_PATTERN.match(text_stripped)
        if m:
            roman = (m.group(1) or "").strip()
            if roman:
                return "chapter", {"roman": roman}
            return "skip", {}

        # SECTION (Mục)
        m = SECTION_PATTERN.match(text_stripped)
        if m:
            return "section", {"number": m.group(1)}

        # ARTICLE
        m = ARTICLE_PATTERN.match(text_stripped)
        if m:
            art_num = m.group(1).strip()
            art_title = m.group(2).strip()
            return "article", {"number": art_num, "title": art_title}

        # CLAUSE (standalone: "Khoản X." or "(X)" at start of line)
        for pat in CLAUSE_PATTERNS:
            m = pat.match(text_stripped)
            if m:
                return "clause", {"number": m.group(1), "text": m.group(2).strip()}

        # Quoted provision labels were consumed by the quote state machine.
        # An unquoted, independently operative amendment point has its own source ID.
        m = POINT_PATTERN.match(text_stripped)
        if m and (self.mode == ParseMode.ORIGINAL or
                  (self.operative_points and self.current_clause and re.match(
                      r"^(?:Sửa đổi|Bổ sung|Thay thế|Bãi bỏ|X[oó][aá] bỏ|Bỏ\s+cụm\s+từ)\b", m[2], re.I))):
            return "point", {"number": m[1], "text": m[2].strip()}

        # AMENDMENT: detect amendment patterns in text (title or body)
        if AMENDMENT_INDICATOR.search(text_stripped):
            return "amendment_body", {}

        return "body", {}

    # ============================================================
    # State machine transitions
    # ============================================================
    def _process_paragraph(self, para: Paragraph) -> None:
        text = para.text.strip()
        self.review_diagnostics["source_lines"].append({"index": len(self.review_diagnostics["source_lines"])+1,
            "text": text, "source_filename": para.source_filename})
        # Quoted replacement provisions belong to the operative instruction,
        # never to the source document hierarchy. Preserve every label verbatim.
        # An original decree can itself contain quoted amendments (DOC168 A52).
        # Their internal labels remain text of the operative source provision.
        if self._quote_depth or text.startswith("“"):
            self._quote_depth += text.count("“") - text.count("”")
            self._quote_depth = max(0, self._quote_depth)
            self._append_to_article(text)
            return
        # Word table cells can prefix the signature with an end-of-cell marker.
        # Only a formal signature after the closing operative sentence creates
        # this boundary; a header/citation containing CHÍNH PHỦ does not.
        signature_tail = (self.mode == ParseMode.ORIGINAL and self.current_article is not None
                          and self.current_article.text.rstrip().endswith('./.')
                          and re.fullmatch(r'TM\.\s*CHÍNH PHỦ', text.lstrip('\x07').strip(), re.I))
        if self._nonoperative or signature_tail or re.match(r"^(?:PHỤ LỤC(?:\s+(?:[IVXLCDM]+|\d+))?\s*$|Nơi nhận\s*:)", text, re.I):
            if not self._nonoperative:
                self._flush_article()
                self.review_diagnostics["boundaries"].append({"kind": "nonoperative_tail", "text": text})
            self._nonoperative = True
            note_start = len('\n'.join(self._nonoperative_text)) + (1 if self._nonoperative_text else 0)
            self._nonoperative_text.append(text)
            self._record_source_write(None, 'part_note', text, note_start)
            return
        if self.mode == ParseMode.AMENDMENT:
            # An operative instruction may open its quotation mid-line.
            self._quote_depth = max(0, text.count("“") - text.count("”"))
        ptype, groups = self._classify(text)

        if ptype == "skip":
            # Empty or too short — skip
            return

        if ptype == "chapter":
            self._transition_chapter(groups["roman"], text)
            self._record_source_write(self.current_chapter, 'title', text)
            return

        if ptype == "section":
            self._transition_section(groups["number"], text)
            self._record_source_write(self.current_section, 'title', text)
            return

        if ptype == "article":
            self._transition_article(groups["number"], groups["title"], text)
            self._record_source_write(self.current_article, 'title', self.current_article.title)
            self._record_source_write(self.current_article, 'number', groups['number'])
            return

        if ptype == "clause":
            self._handle_clause(groups["number"], groups["text"])
            self._record_source_write(self.current_clause, 'text', groups['text'])
            self._record_source_write(self.current_clause, 'number', groups['number'])
            return

        if ptype == "point":
            self._handle_point(groups["number"], groups["text"])
            self._record_source_write(self.current_clause.points[-1], 'text', groups['text'])
            self._record_source_write(self.current_clause.points[-1], 'number', groups['number'])
            return

        # body / amendment_body — append to current article text
        self._append_to_article(text)
    def _transition_chapter(self, roman: str, full_text: str) -> None:
        """Flush previous chapter → start new chapter."""
        self._flush_article()
        self._flush_chapter()

        self.state = State.CHAPTER
        self.current_section = None
        roman_str = _roman_to_str(roman)
        chapter_id = f"{self.doc_id}-CH-{roman_str}"
        title = full_text  # full text of chapter heading

        self.current_chapter = Chapter(
            id=chapter_id,
            document_id=self.doc_id,
            number=roman_str,
            title=title,
            sections=[],
            articles=[],
        )
        self._stats["chapters"] += 1
        log.debug("New chapter: %s", chapter_id)

    def _transition_section(self, number: str, full_text: str) -> None:
        """Start new section inside current chapter."""
        self._flush_article()

        if not self.current_chapter:
            # No chapter yet — create implicit chapter I
            self._transition_chapter("I", "CHƯƠNG I")

        self.state = State.SECTION
        sec_id = f"{self.doc_id}-M-{number}"
        if sec_id in self._section_ids:
            sec_id = f"{self.current_chapter.id}-M-{number}"
        self._section_ids.add(sec_id)
        sec = Section(
            id=sec_id,
            document_id=self.doc_id,
            chapter_id=self.current_chapter.id,
            number=number,
            title=full_text,
            articles=[],
        )
        self.current_section = sec
        self.current_chapter.sections.append(sec)
        self._stats["sections"] += 1
        log.debug("New section: %s", sec_id)

    def _transition_article(self, number: str, title: str, full_text: str) -> None:
        """Flush previous article → start new article."""
        # Bootstrap chapter if needed (AMENDMENT docs without explicit "Chương...")
        if not self.current_chapter:
            roman_str = "I"
            chapter_id = f"{self.doc_id}-CH-{roman_str}"
            self.current_chapter = Chapter(
                id=chapter_id,
                document_id=self.doc_id,
                number=roman_str,
                title="CHƯƠNG I (implicit)",
                sections=[],
                articles=[],
            )
            self._stats["chapters"] += 1

        self._flush_article()

        self.state = State.ARTICLE
        art_id = f"{self.doc_id}-A-{number}"
        chapter_id = self.current_chapter.id
        section_id = self.current_section.id if self.current_section else None

        art = Article(
            id=art_id,
            document_id=self.doc_id,
            chapter_id=chapter_id,
            section_id=section_id,
            number=number,
            title=title or full_text,  # title might be empty if title merged with number
            text="",
            clauses=[],
        )
        self.current_article = art
        self._pending_clause_text = ""
        self._stats["articles"] += 1
        log.debug("New article: %s", art_id)

    def _unique_clause_id(self, number: str) -> str:
        """Keep the legal number; reject unresolved duplicates at validation."""
        return f"{self.current_article.id}-K{number}"

    def _handle_clause(self, number: str, text: str) -> None:
        """Handle a new clause ( Khoản X. text )."""
        self._flush_clause()  # flush previous

        if not self.current_article:
            raise DocumentIntegrityError(f"ORPHAN_CLAUSE: Khoản {number} has no Article; source review required")

        self.state = State.CLAUSE_BODY
        clause_id = self._unique_clause_id(number)
        self.current_clause = Clause(
            id=clause_id,
            document_id=self.doc_id,
            article_id=self.current_article.id,
            number=number,
            text=text,
            points=[],
        )
        self._stats["clauses"] += 1
        self._pending_clause_text = ""
        log.debug("New clause: %s", clause_id)

    def _handle_point(self, letter: str, text: str) -> None:
        """Handle a point (a) text b) text ...)."""
        if not self.current_clause:
            raise DocumentIntegrityError(f"ORPHAN_POINT: Điểm {letter} has no Clause; source review required")

        point_id = f"{self.current_clause.id}-P{letter}"
        if any(p.number == letter for p in self.current_clause.points):
            self.review_diagnostics["duplicate_labels"].append({"kind": "Point", "label": letter,
                "owner": self.current_clause.id, "id": point_id, "text": text,
                "reason": "REPEATED_SOURCE_LABEL; no renumbering"})
        pt = Point(
            id=point_id,
            document_id=self.doc_id,
            clause_id=self.current_clause.id,
            number=letter,
            text=text,
        )
        self.current_clause.points.append(pt)
        self._stats["points"] += 1
        log.debug("New point: %s", point_id)

    def _append_to_article(self, text: str) -> None:
        """Append to the active provision, retaining unnumbered Article lead.

        AMENDMENT point labels remain quoted Clause content, as before. A lead
        without a legal Clause number never creates a synthetic Khoản 1.
        """
        if not self.current_article:
            # A heading's separate title line belongs to that heading. It must
            # not disappear merely because the next Article has not started.
            heading = self.current_section or self.current_chapter
            if heading is not None:
                start = len(heading.title) + (1 if heading.title else 0)
                heading.title = f"{heading.title}\n{text}" if heading.title else text
                self._record_source_write(heading, 'title', text, start)
            return
        owner = self.current_article
        if self.current_clause is not None:
            owner = self.current_clause
            if self.current_clause.points:
                owner = self.current_clause.points[-1]
        start = len(owner.text) + (1 if owner.text else 0)
        owner.text = f"{owner.text}\n{text}" if owner.text else text
        self._record_source_write(owner, 'text', text, start)

    # ============================================================
    # Flush helpers (push accumulated items to parent)
    # ============================================================
    def _flush_clause(self) -> None:
        """Push current clause into current article."""
        if self.current_clause and self.current_article:
            # If pending text exists, append it
            if self._pending_clause_text:
                self.current_clause.text = self.current_clause.text.rstrip() + "\n" + self._pending_clause_text
                self._pending_clause_text = ""
            self.current_article.clauses.append(self.current_clause)
            self.current_clause = None

    def _flush_article(self) -> None:
        """Push current article into chapter/section."""
        if not self.current_article:
            return

        # IMPORTANT: flush any remaining clause BEFORE building text
        # so build_text() can include the last clause's content.
        self._flush_clause()

        # Keep Article-only text separate; _build_article computes the aggregate.

        # Add to section (if any) or chapter directly
        if self.current_section:
            self.current_section.articles.append(self.current_article)
        elif self.current_chapter:
            self.current_chapter.articles.append(self.current_article)
        else:
            # No chapter — create implicit chapter I (one-time bootstrap)
            log.warning("No chapter for article %s — creating implicit chapter I",
                       self.current_article.id)
            roman_str = "I"
            chapter_id = f"{self.doc_id}-CH-{roman_str}"
            self.current_chapter = Chapter(
                id=chapter_id,
                document_id=self.doc_id,
                number=roman_str,
                title="CHƯƠNG I",
                sections=[],
                articles=[],
            )
            self._stats["chapters"] += 1
            # Append directly to the new chapter
            self.current_chapter.articles.append(self.current_article)

        self.current_article = None
        self.current_clause = None
        self._pending_clause_text = ""

    def _flush_chapter(self) -> None:
        """Push current chapter into document."""
        if self.current_chapter:
            # Flush any remaining article
            self._flush_article()
            self.chapters.append(self.current_chapter)
            self.current_chapter = None
            self.current_section = None

    # ============================================================
    # Build output JSON
    # ============================================================
    def _build_chapters_list(self) -> List[Dict]:
        """Build chapters array for schema."""
        result = []
        for ch in self.chapters:
            ch_dict = {
                "id": ch.id,
                "document_id": ch.document_id,
                "number": ch.number,
                "title": ch.title,
                "sections": [self._build_section(s) for s in ch.sections],
                "articles": [self._build_article(a) for a in ch.articles],
            }
            result.append(ch_dict)
        return result

    def _build_section(self, sec: Section) -> Dict:
        return {
            "id": sec.id,
            "document_id": sec.document_id,
            "chapter_id": sec.chapter_id,
            "number": sec.number,
            "title": sec.title,
            "articles": [self._build_article(a) for a in sec.articles],
        }

    def _build_article(self, art: Article) -> Dict:
        return {
            "id": art.id,
            "document_id": art.document_id,
            "chapter_id": art.chapter_id,
            "section_id": art.section_id,
            "number": art.number,
            "title": art.title,
            "text": art.build_text(),
            "clauses": [self._build_clause(cl) for cl in art.clauses],
        }

    def _build_clause(self, cl: Clause) -> Dict:
        return {
            "id": cl.id,
            "document_id": cl.document_id,
            "article_id": cl.article_id,
            "number": cl.number,
            "text": cl.text,
            "points": [self._build_point(p) for p in cl.points],
        }

    def _build_point(self, pt: Point) -> Dict:
        return {
            "id": pt.id,
            "document_id": pt.document_id,
            "clause_id": pt.clause_id,
            "number": pt.number,
            "text": pt.text,
        }

    def get_stats(self) -> Dict:
        return dict(self._stats)


# ============================================================
# Convenience wrapper
# ============================================================
def parse_document(
    paragraphs: List[Paragraph],
    doc_id: str,
    mode: str = ParseMode.ORIGINAL,
    source_filenames: Optional[List[str]] = None,
    operative_points: bool = False,
) -> Dict:
    """One-shot parse: paragraphs → schema-compliant JSON dict."""
    # Normalize mode (accept both 'ORIGINAL' and 'original')
    if isinstance(mode, str):
        mode_lower = mode.lower()
        if mode_lower == "original":
            mode = ParseMode.ORIGINAL
        elif mode_lower == "amendment":
            mode = ParseMode.AMENDMENT

    # Large documents (e.g. 60+ articles with deep nesting) hit Python's default
    # recursion limit (1000) when flushing nested structures. Bump it.
    import sys
    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old_limit, 50000))
    try:
        parser = LegalStructureParser(
            doc_id=doc_id,
            mode=mode,
            source_filenames=source_filenames,
            operative_points=operative_points,
        )
        parser.feed_paragraphs(paragraphs)
        return parser.build_document_dict()
    finally:
        sys.setrecursionlimit(old_limit)
