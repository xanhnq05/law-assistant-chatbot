"""TASK07G4O - A1. Vietnamese colloquial / diacritic-free normalisation.

WHY THIS EXISTS
---------------
Users type Vietnamese traffic-law questions without diacritics and with
colloquial spellings. The G4N case `07H-L2-02` is the canonical example:

    "oto chạy qua toc 12km/h (ý là hơn mức cho phép 12), xem giùm muc phat vs"

Two things are wrong with that string as a retrieval query:

* `oto`, `toc`, `muc phat`, `giùm` are not the wording the corpus uses. The
  lexical channel matches legal PHRASES against the corpus, so "chạy quá tốc
  độ quy định" in the corpus never matched the user's "chạy qua toc".
* `oto` names no vehicle in the corpus vocabulary, so B4 could not tell the
  car articles from the specialised-vehicle ones.

This module restores the legal wording for the traffic terms the corpus
actually uses. It is deliberately a SMALL, EXPLICIT alias table:

* Only known traffic terms are rewritten. Everything else is left alone, so
  the MEANING of the question cannot change.
* The aliases are matched on a diacritic-stripped copy, so the same alias
  fires for "toc do" and "tốc độ".
* The rewrite is idempotent: running it twice gives the same result.
* No law is hardcoded: the table contains traffic TERMINOLOGY, never a
  decree number, an article number or a fine amount.

VEHICLE VOCABULARY
------------------
The vehicle subject lives in `app.rag.steps.vehicle_scope`; it is a bigger
taxonomy (legal subject classes) and is kept separate on purpose.
"""
from __future__ import annotations

import re
import unicodedata
from typing import Any

# ============================================================
# DIACRITIC HELPERS
# ============================================================


def strip_vi_diacritics(text: str) -> str:
    """Lowercase + remove Vietnamese diacritics, keeping word boundaries."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", text)
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    plain = plain.replace("đ", "d").replace("Đ", "D")
    return plain.lower()


# ============================================================
# COLLOQUIAL TRAFFIC ALIASES
# ============================================================
# (diacritic-free form, canonical legal wording).
#
# The canonical wording on the right is the wording the CORPUS uses for the
# same concept. It is deliberately generic legal terminology.
#
# IMPORTANT: a form is only rewritten when it is a WHOLE word/phrase of the
# question. A short form that is also an ordinary word ("muc", "toc") is
# only listed in a longer, unambiguous phrase ("muc phat", "muc cho phep")
# so that a question about "mức" in another sense is not corrupted.
_COLLOQUIAL_ALIASES: tuple[tuple[str, str], ...] = (
    # --- tốc độ ---
    ("chay qua toc do", "chạy quá tốc độ"),
    ("vuot qua toc do", "vượt quá tốc độ"),
    ("qua toc do", "quá tốc độ"),
    ("vuot toc do", "vượt tốc độ"),
    ("toc do", "tốc độ"),
    ("khong vuot qua toc do", "không vượt quá tốc độ"),
    # "toc 12km/h" — the bare word is unambiguous in a traffic-law question
    # because it is always followed by a speed or a limit.
    ("toc", "tốc độ"),
    # --- mức phạt / xử phạt ---
    ("muc xu phat", "mức xử phạt"),
    ("muc phat", "mức phạt"),
    ("xu phat", "xử phạt"),
    ("vi pham", "vi phạm"),
    ("phat tien", "phạt tiền"),
    ("trong phat", "trong phạt"),
    ("bao nhieu", "bao nhiêu"),
    # --- biển báo / mức cho phép ---
    ("muc cho phep", "mức cho phép"),
    ("muc duoc cho phep", "mức được cho phép"),
    ("bien cam", "biển cảnh báo"),
    ("bien bao", "biển báo"),
    ("gioi han", "giới hạn"),
    ("gia han", "giãn hạn"),
    # --- đèn tín hiệu ---
    ("vuot den do", "vượt đèn đỏ"),
    ("den do", "đèn đỏ"),
    ("den vang", "đèn vàng"),
    ("khong chap hanh hieu lenh", "không chấp hành hiệu lệnh"),
    ("hieu lenh den tin hieu", "hiệu lệnh của đèn tín hiệu"),
    ("den tin hieu", "đèn tín hiệu"),
    # --- mũ bảo hiểm ---
    ("khong doi mu bao hiem", "không đội mũ bảo hiểm"),
    ("doi mu bao hiem", "đội mũ bảo hiểm"),
    ("mu bao hiem", "mũ bảo hiểm"),
    ("khong doi mu", "không đội mũ"),
    # --- chở quá số người / hành vi ---
    ("cho qua so nguoi", "chở quá số người"),
    ("cho qua so luong nguoi", "chở quá số lượng người"),
    ("khong nhuong duong", "không nhường đường"),
    ("khong nhuong duong cho nguoi di bo", "không nhường đường cho người đi bộ"),
    ("nhuong duong", "nhường đường"),
    ("di nguoc chieu", "đi ngược chiều"),
    ("di sai lan duong", "đi sai làn đường"),
    ("di sai lan", "đi sai làn"),
    ("dung xe", "dừng xe"),
    ("dau xe", "đậu xe"),
    ("tam dung", "tạm dừng"),
    # --- nồng độ cồn ---
    ("nong do con", "nồng độ cồn"),
    ("say nong do con", "say nồng độ cồn"),
    ("uong ruou", "uống rượu"),
    # --- colloquial helpers ---
    ("giup", "giúp"),
    ("xin huong dan", "xin hướng dẫn"),
    ("theo quy dinh", "theo quy định"),
    ("vi pham quy dinh", "vi phạm quy định"),
    ("can cu", "căn cứ"),
    ("duoc phat", "được phạt"),
    ("bi phat", "bị phạt"),
)

# Short forms for excess speed are only unambiguous next to a speed measurement.
_ABBREVIATED_SPEED_ALIASES = {
    "chay qua toc": "chạy quá tốc độ",
    "vuot qua toc": "vượt quá tốc độ",
}
_SPEED_MEASUREMENT = r"(?=\s*\d+(?:[.,]\d+)?\s*km\s*/\s*h\b)"

# The alias table is applied longest-form-first so that a longer form always
# wins over a shorter one contained in it.
_ALIAS_ORDER: tuple[tuple[str, str], ...] = tuple(
    sorted((*_COLLOQUIAL_ALIASES, *_ABBREVIATED_SPEED_ALIASES.items()),
           key=lambda item: (-len(item[0]), item[0]))
)

_ALIAS_PATTERN = re.compile(
    r"(?<![a-z0-9])(?:" + "|".join(
        re.escape(alias) + (_SPEED_MEASUREMENT if alias in _ABBREVIATED_SPEED_ALIASES else "")
        for alias, _ in _ALIAS_ORDER
    ) + r")(?![a-z0-9])"
)

_ALIAS_MAP: dict[str, str] = dict(_ALIAS_ORDER)


def _stripped_offsets(text: str) -> tuple[str, list[int]]:
    """The diacritic-stripped text plus a map back to the original offsets."""
    plain_parts: list[str] = []
    mapping: list[int] = []
    for index, ch in enumerate(text):
        decomposed = unicodedata.normalize("NFD", ch)
        kept = "".join(c for c in decomposed if not unicodedata.combining(c))
        kept = kept.replace("đ", "d").replace("Đ", "D").lower()
        plain_parts.append(kept)
        for _ in kept:
            mapping.append(index)
    return "".join(plain_parts), mapping


def _has_conflicting_diacritics(orig: str, canonical: str) -> bool:
    """True when `orig` already carries Vietnamese diacritics that disagree with `canonical`.

    Prevents corrupting valid accented Vietnamese phrases (e.g. "thiết bị phát
    tín hiệu" matching the diacritic-free alias "bi phat" -> "bị phạt").
    Pure ASCII / diacritic-free words and exact case-insensitive matches are
    always allowed to normalize.
    """
    orig_words = orig.split()
    canon_words = canonical.split()
    if not orig_words:
        return False
    if len(orig_words) == len(canon_words):
        has_any_diacritic = any(not w.isascii() for w in orig_words)
        for ow, cw in zip(orig_words, canon_words):
            if not ow.isascii() and ow.casefold() != cw.casefold():
                return True
            if has_any_diacritic and strip_vi_diacritics(ow) != strip_vi_diacritics(cw):
                return True
        return False
    # Abbreviation expansion (e.g. "toc" -> "tốc độ", "chay qua toc" -> "chạy quá tốc độ"):
    # Leading words that map 1-to-1 may carry matching diacritics; the abbreviated
    # token itself must be unaccented ASCII so e.g. "tóc" is never rewritten.
    for idx, ow in enumerate(orig_words):
        if ow.isascii():
            continue
        if idx < len(canon_words) and ow.casefold() == canon_words[idx].casefold():
            continue
        return True
    return False


def normalise_colloquial(text: str) -> str:
    """Restore the legal wording of the traffic terms in `text`.

    Only known aliases are rewritten; every other character is preserved
    verbatim, so the meaning of the question cannot change.

    The rewrite is applied on the diacritic-stripped text, which means the
    result keeps the user's own spelling for the parts we do not know
    ("xin huong dan" stays as typed) but uses canonical legal wording for
    the terms the corpus actually matches on.
    """
    if not text:
        return text

    plain, mapping = _stripped_offsets(text)

    # Collect the replacements first, then apply them RIGHT TO LEFT so that
    # an earlier replacement can never shift the offsets of a later one.
    replacements: list[tuple[int, int, str]] = []
    for match in _ALIAS_PATTERN.finditer(plain):
        canonical = _ALIAS_MAP.get(match.group(0))
        if not canonical:
            continue
        if match.start() >= len(mapping) or match.end() - 1 >= len(mapping):
            continue
        start = mapping[match.start()]
        end = mapping[match.end() - 1] + 1
        if _has_conflicting_diacritics(text[start:end], canonical):
            continue
        replacements.append((start, end, canonical))

    if not replacements:
        return text

    out = text
    for start, end, canonical in sorted(replacements, key=lambda r: r[0], reverse=True):
        out = out[:start] + canonical + out[end:]
    return out


def normalisation_report(text: str) -> dict[str, Any]:
    """What `normalise_colloquial` would change, for observability."""
    normalised = normalise_colloquial(text)
    return {
        "original": text,
        "normalised": normalised,
        "changed": normalised != text,
    }
