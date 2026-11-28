"""DOCX/DOC parser: extract raw text + paragraph metadata from Word files.

- .docx  → python-docx
- .doc   → Microsoft Word or headless LibreOffice (binary Word documents)
- .pdf   → PyMuPDF

Supports multi-file stream: calling `extract_from_bytes()` multiple times returns
paragraphs in order, preserving document order for ORIGINAL multi-file docs.
"""
from __future__ import annotations

import io
import logging
from dataclasses import dataclass, field
from typing import BinaryIO, Iterator, List, Optional

import fitz  # PyMuPDF

log = logging.getLogger("document-service.docx_parser")

# ============================================================
# Paragraph dataclass
# ============================================================
@dataclass
class Paragraph:
    """Một đoạn văn bản thuần túy (không style info).

    Attributes
    ----------
    text : str
        Nội dung text, đã strip whitespace.
    source_filename : str
        Tên file nguồn (để debug multi-file).
    page_hint : int
        Số trang ước lượng (1-indexed). PyMuPDF bắt đầu từ 1.
        Chỉ chính xác với PDF; DOCX → 0.
    """

    text: str
    source_filename: str = ""
    page_hint: int = 0

    def is_empty(self) -> bool:
        return not self.text.strip()


# ============================================================
# Text extraction engines
# ============================================================
def _extract_from_docx_bytes(data: bytes, filename: str) -> Iterator[Paragraph]:
    """Extract text từ DOCX (OpenXML .docx) buffer.

    python-docx không đọc được .doc binary (legacy OLE).
    """
    try:
        import docx
    except ImportError:
        log.error("python-docx not installed — cannot parse .docx files")
        return

    try:
        doc = docx.Document(io.BytesIO(data))
    except Exception as exc:
        log.error("python-docx failed to open %s: %s", filename, exc)
        return

    from docx.text.paragraph import Paragraph as WordParagraph

    def ordered_text(container):
        # Paragraphs and tables must remain interleaved, including nested tables.
        for block in container.iter_inner_content():
            if isinstance(block, WordParagraph):
                yield block.text
            else:
                seen_cells = set()
                for row in block.rows:
                    for cell in row.cells:
                        # Merged grid cells share one XML cell; do not repeat it.
                        if cell._tc in seen_cells:
                            continue
                        seen_cells.add(cell._tc)
                        yield from ordered_text(cell)

    for raw_text in ordered_text(doc):
        text = raw_text.strip()
        if text:
            yield Paragraph(text=text, source_filename=filename, page_hint=0)


def _extract_from_pdf_bytes(data: bytes, filename: str) -> Iterator[Paragraph]:
    """Extract text từ PDF buffer dùng PyMuPDF."""
    try:
        doc = fitz.open(stream=data, filetype="pdf")
    except Exception as exc:
        log.error("PyMuPDF failed to open %s as PDF: %s", filename, exc)
        return

    for page_num, page in enumerate(doc, start=1):
        try:
            text = page.get_text("text").strip()
        except Exception as exc:
            log.warning("Failed to extract text from page %d of %s: %s", page_num, filename, exc)
            continue
        if text:
            yield Paragraph(text=text, source_filename=filename, page_hint=page_num)


def _extract_from_legacy_doc_bytes(data: bytes, filename: str) -> Iterator[Paragraph]:
    """Use a document converter for binary DOC. Raw OLE streams are not ordered text."""
    import os
    import shutil
    import subprocess
    import tempfile
    from pathlib import Path

    if not data.startswith(bytes.fromhex("d0cf11e0a1b11ae1")):
        raise ValueError("INVALID_BINARY_DOC")
    if os.name == "nt":
        from app.services.doc_com_parser import extract_text_com
        texts = extract_text_com(data, filename)
        if texts:
            for text in texts:
                yield Paragraph(text, filename)
            return
    binary = shutil.which("soffice")
    if not binary:
        raise ValueError("DOC_CONVERTER_UNAVAILABLE")
    with tempfile.TemporaryDirectory(prefix="doc-conversion-") as directory:
        folder = Path(directory)
        original = folder / "input.doc"
        original.write_bytes(data)
        subprocess.run(
            [binary, "--headless", "--norestore", "-env:UserInstallation=" + (folder / "profile").as_uri(),
             "--convert-to", "docx", "--outdir", str(folder), str(original)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            timeout=90, check=True,
        )
        converted = folder / "input.docx"
        if not converted.is_file():
            raise ValueError("DOC_CONVERSION_FAILED")
        yield from _extract_from_docx_bytes(converted.read_bytes(), filename)


# ============================================================
# Main public API
# ============================================================
def extract_paragraphs(data: bytes, filename: str) -> List[Paragraph]:
    """Extract paragraphs từ file buffer.

    Auto-detects format từ extension:
    - .docx  → python-docx
    - .doc   → legacy OLE binary (.doc)
    - .pdf   → PyMuPDF

    Returns
    -------
    List[Paragraph]
        Danh sách paragraphs theo thứ tự xuất hiện trong file.
    """
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""

    if ext == "docx":
        log.info("Extracting paragraphs from %s (DOCX)", filename)
        return list(_extract_from_docx_bytes(data, filename))

    if ext == "pdf":
        log.info("Extracting paragraphs from %s (PDF)", filename)
        return list(_extract_from_pdf_bytes(data, filename))

    if ext == "doc":
        log.info("Extracting paragraphs from %s (legacy DOC)", filename)
        return list(_extract_from_legacy_doc_bytes(data, filename))

    log.warning("Unknown file extension '%s' for %s — skipping", ext, filename)
    return []


def extract_paragraphs_from_files(
    file_data_list: List[tuple[bytes, str]]
) -> List[Paragraph]:
    """Extract paragraphs từ nhiều files, giữ nguyên thứ tự.

    Parameters
    ----------
    file_data_list : List[Tuple[bytes, filename]]
        Mỗi tuple là (file_bytes, original_filename).

    Returns
    -------
    List[Paragraph]
        Tất cả paragraphs từ tất cả files, theo thứ tự.
        `source_filename` giữ nguyên để debug.
    """
    all_paragraphs: List[Paragraph] = []
    for data, filename in file_data_list:
        paras = extract_paragraphs(data, filename)
        if not paras:
            raise ValueError("EMPTY_DOCUMENT_EXTRACTION")
        all_paragraphs.extend(paras)
        log.info("Extracted %d paragraphs from %s", len(paras), filename)
    return all_paragraphs
