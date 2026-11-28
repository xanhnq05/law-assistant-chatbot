"""TASK07G4P1 - Tests for the canonical serving copy adoption logic.

The .doc parser is environment-dependent (Word COM on the Windows host,
headless LibreOffice in the Linux container). These tests prove that the
adoption rule accepts a PRESENTATION-only difference and refuses a genuine
CONTENT difference, so a legacy document can never be overwritten.
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.services.demo_import import (  # noqa: E402
    canonicalise,
    presentation_diff_paths,
    presentation_equivalent,
)


BASE = {
    "document": {
        "id": "D151-2024-ND-CP",
        "number": "151/2024/NĐ-CP",
        "title": "Quy định chi tiết một số điều và biện pháp thi hành Luật Trật tự",
        "status": "partial_expired",
        "date_enacted": "2024-11-15",
        "date_effective": "2025-01-01",
        "part_note": "Nơi nhận: - Ban Bí thư Trung ương Đảng; - Văn phòng Tổng Bí thư.",
    },
    "chapters": [
        {
            "id": "D151-2024-ND-CP-CH-1",
            "number": "I",
            "title": "Chương I",
            "articles": [
                {
                    "id": "D151-2024-ND-CP-A-1",
                    "number": "1",
                    "title": "Phạm vi điều chỉnh",
                    "text": "Nghị định này quy định chi tiết một số điều.",
                    "clauses": [
                        {
                            "id": "D151-2024-ND-CP-A-1-K-1",
                            "number": "1",
                            "text": "Phạm vi điều chỉnh được quy định tại Điều 1.",
                            "points": [
                                {"id": "D151-2024-ND-CP-A-1-K-1-P-a",
                                 "number": "a", "text": "Điểm a của khoản 1 Điều 1."}
                            ],
                        }
                    ],
                }
            ],
        }
    ],
}


def test_identical_payloads_are_equivalent():
    assert presentation_equivalent(copy.deepcopy(BASE), copy.deepcopy(BASE))


def test_whitespace_run_difference_is_presentation_only():
    new = copy.deepcopy(BASE)
    new["chapters"][0]["articles"][0]["text"] = (
        "Nghị định này    quy định chi tiết một số điều."
    )
    assert presentation_equivalent(BASE, new)


def test_trailing_and_leading_whitespace_is_presentation_only():
    new = copy.deepcopy(BASE)
    new["document"]["title"] = "  " + new["document"]["title"] + "\n"
    assert presentation_equivalent(BASE, new)


def test_non_breaking_space_is_presentation_only():
    new = copy.deepcopy(BASE)
    new["chapters"][0]["articles"][0]["text"] = (
        "Nghị định này quy định\u00a0chi tiết một số điều."
    )
    assert presentation_equivalent(BASE, new)


def test_word_table_cell_marker_is_presentation_only():
    """Word COM keeps \\x07 between table cells; LibreOffice does not."""
    new = copy.deepcopy(BASE)
    new["document"]["part_note"] = (
        "Nơi nhận: - Ban Bí thư Trung ương Đảng\x07; - Văn phòng Tổng Bí thư."
    )
    assert presentation_equivalent(BASE, new)


def test_different_document_number_is_not_presentation_only():
    new = copy.deepcopy(BASE)
    new["document"]["number"] = "151/2024/NĐ-CP2"
    assert not presentation_equivalent(BASE, new)


def test_different_legal_text_is_not_presentation_only():
    new = copy.deepcopy(BASE)
    new["chapters"][0]["articles"][0]["text"] = "Nghị định này quy định hoàn toàn khác."
    assert not presentation_equivalent(BASE, new)


def test_different_node_id_is_not_presentation_only():
    new = copy.deepcopy(BASE)
    new["chapters"][0]["articles"][0]["clauses"][0]["id"] = "D151-2024-ND-CP-A-1-K-9"
    assert not presentation_equivalent(BASE, new)


def test_missing_node_is_not_presentation_only():
    new = copy.deepcopy(BASE)
    new["chapters"][0]["articles"][0]["clauses"][0]["points"] = []
    assert not presentation_equivalent(BASE, new)


def test_extra_node_is_not_presentation_only():
    new = copy.deepcopy(BASE)
    new["chapters"][0]["articles"][0]["clauses"].append(
        {"id": "D151-2024-ND-CP-A-1-K-2", "number": "2", "text": "Khoản 2.", "points": []}
    )
    assert not presentation_equivalent(BASE, new)


def test_different_status_is_not_presentation_only():
    new = copy.deepcopy(BASE)
    new["document"]["status"] = "expired"
    assert not presentation_equivalent(BASE, new)


def test_digit_change_is_never_presentation_only():
    """A changed date/number must never be absorbed by the normalisation."""
    new = copy.deepcopy(BASE)
    new["document"]["date_effective"] = "2025-01-02"
    assert not presentation_equivalent(BASE, new)


def test_diff_paths_reports_the_changed_location():
    new = copy.deepcopy(BASE)
    new["chapters"][0]["articles"][0]["text"] = "Khác."
    paths = presentation_diff_paths(BASE, new)
    assert paths
    assert any("text" in p for p in paths)


def test_diff_paths_empty_for_presentation_only_difference():
    new = copy.deepcopy(BASE)
    new["document"]["part_note"] = (
        "Nơi nhận: - Ban Bí thư Trung ương Đảng\x07; - Văn phòng Tổng Bí thư."
    )
    assert presentation_diff_paths(BASE, new) == []


def test_canonicalise_preserves_structure():
    out = canonicalise(copy.deepcopy(BASE))
    assert out["document"]["number"] == "151/2024/NĐ-CP"
    assert out["chapters"][0]["articles"][0]["clauses"][0]["points"][0]["number"] == "a"
