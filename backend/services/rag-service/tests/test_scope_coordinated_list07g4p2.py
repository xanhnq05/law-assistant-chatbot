"""TASK07G4P2 - coordinated document list scope resolution.

A question that names SEVERAL decrees in one coordinated list
("Nghị định 151/2024, 184/2025 và 236/2026 ...") must resolve EVERY cited
document, not only the first one. The scope normalizer previously matched
only the literal "nghị định <num>/<year>" phrase, so the request was
silently narrowed to a single document and the other two documents were
never retrieved even though they are in the corpus.

These are synthetic offline contracts; no legal content is asserted.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.rag.steps.scope import normalize_query_scope  # noqa: E402


def _refs(query):
    understanding = normalize_query_scope(query)
    return [
        (r["number"], r["year"], r["role"])
        for r in understanding["document_references"]
    ]


def test_coordinated_list_of_three_decrees_resolves_all_three():
    refs = _refs(
        "Nghị định 151/2024, 184/2025 và 236/2026 liên quan đến "
        "phạt nguội xe máy thế nào?"
    )
    assert refs == [
        ("151", "2024", "source"),
        ("184", "2025", "source"),
        ("236", "2026", "source"),
    ]


def test_coordinated_list_of_two_decrees_resolves_both():
    refs = _refs("So sánh Nghị định 151/2024 và 184/2025")
    assert ("151", "2024", "source") in refs
    assert ("184", "2025", "source") in refs


def test_single_decree_citation_is_unchanged():
    refs = _refs("Nghị định 184/2025/NĐ-CP quy định những nội dung gì?")
    assert refs == [("184", "2025", "source")]


def test_amendment_pair_keeps_the_target_role():
    refs = _refs(
        "Nghị định 184/2025 sửa đổi khoản 2 Điều 7 Nghị định 151/2024 "
        "như thế nào?"
    )
    assert ("184", "2025", "source") in refs
    assert ("151", "2024", "target") in refs


def test_a_bare_number_without_a_year_is_not_treated_as_a_citation():
    # "điều 7 nghị định 900/2030" style citations still work; but a bare
    # number in prose must NOT be promoted to a document reference.
    understanding = normalize_query_scope(
        "Áp dụng khoản 2 Điều 27 cho trường hợp nêu tại khoản 15"
    )
    assert understanding["document_references"] == []


def test_the_list_continuation_requires_a_list_conjunction():
    # Without a conjunction the bare number/year is not part of a list.
    understanding = normalize_query_scope(
        "Nghị định 151/2024 quy định mức phạt 184/2025 không thuộc nội dung"
    )
    numbers = [r["number"] for r in understanding["document_references"]]
    assert numbers == ["151"]
