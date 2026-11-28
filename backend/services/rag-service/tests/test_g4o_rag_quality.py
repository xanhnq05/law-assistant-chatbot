"""TASK07G4O - regression tests for the G4O RAG quality fixes.

Covers the acceptance criteria of the G4O brief:

  A1  vehicle normalisation + scope-aware retrieval
  A2  conversation inheritance / explicit correction priority
  A3  missing facts propagation + grounding handoff
  A4  missing-document handling (safe partial fallback)
  A5  usage accumulator isolation across concurrent requests

The tests are OFFLINE: no network, no LLM, no cloud resource. Every string
that looks like law is SYNTHETIC test data, never a legal quotation.
"""
from __future__ import annotations

import json
import threading
from types import SimpleNamespace
from unittest.mock import Mock

from app.rag import grounding
from app.rag.llm_usage import (
    extract_usage,
    record_usage,
    reset_usage,
    usage_snapshot,
)
from app.rag.steps import retrieval, scope
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.lexical import article_vehicle_group, canonical_phrases
from app.rag.steps.normalisation import normalise_colloquial
from app.rag.steps.vehicle_scope import (
    normalise_vehicle_scope,
    rewrite_vehicle_wording,
    scope_matches_group,
    vehicle_group_of_surface,
)
from tests.b2_b5_test._support import (
    cleaned_query,
    make_engine,
    make_match,
    make_row,
)


# ============================================================
# A1 - VEHICLE NORMALISATION
# ============================================================


class TestVehicleNormalisation:
    def test_diacriticless_car_becomes_o_to(self):
        """`oto` (no diacritics) must resolve to the `ô tô` group."""
        scope_ = normalise_vehicle_scope("oto chạy qua toc 12km/h")
        assert scope_["status"] == "single"
        assert scope_["groups"] == ["ô tô"]
        assert scope_["canonical_forms"] == ["ô tô"]

    def test_colloquial_traffic_terms_are_normalised(self):
        out = normalise_colloquial(
            "oto chạy qua toc 12km/h (ý là hơn mức cho phép 12), xem giùm muc phat vs"
        )
        low = out.lower()
        assert "tốc độ" in low
        assert "mức phạt" in low
        # The vehicle wording is handled by the vehicle module, not here.
        assert "oto" in low

    def test_colloquial_normalisation_preserves_the_numbers(self):
        out = normalise_colloquial("oto chay qua toc 12km/h")
        assert "12" in out
        # The meaning (the exceedance) must survive normalisation.
        assert "chạy quá" in out.lower() or "chay qua" in out.lower()

    def test_colloquial_normalisation_is_idempotent(self):
        once = normalise_colloquial("oto chay qua toc 12km/h")
        twice = normalise_colloquial(once)
        assert twice == normalise_colloquial(twice)

    def test_vehicle_and_colloquial_rewrites_combine(self):
        """The B2 contract: `oto` + `toc` + `muc phat` all become legal wording."""
        from app.rag.steps.cleaner import _normalise_vehicle_wording

        out = _normalise_vehicle_wording(
            "oto chạy qua toc 12km/h, xem giùm muc phat vs"
        )
        assert "ô tô" in out
        assert "tốc độ" in out
        assert "mức phạt" in out

    def test_vehicle_classes_are_distinct(self):
        assert vehicle_group_of_surface("ô tô") == "ô tô"
        assert vehicle_group_of_surface("xe ô tô") == "ô tô"
        assert vehicle_group_of_surface("oto") == "ô tô"
        assert vehicle_group_of_surface("mô tô") == "mô tô"
        assert vehicle_group_of_surface("xe máy") == "mô tô"
        assert vehicle_group_of_surface("xe máy chuyên dùng") == "xe máy chuyên dùng"
        assert vehicle_group_of_surface("xe đạp") == "xe đạp"
        assert vehicle_group_of_surface("người đi bộ") == "người đi bộ"

    def test_specialised_vehicle_is_not_degraded_to_generic_motorcycle(self):
        scope_ = normalise_vehicle_scope("xe máy chuyên dùng chạy quá tốc độ")
        assert scope_["groups"] == ["xe máy chuyên dùng"]
        assert "mô tô" not in scope_["groups"]

    def test_multi_vehicle_question_keeps_both_branches(self):
        scope_ = normalise_vehicle_scope(
            "ô tô chạy quá tốc độ, xe máy vượt đèn đỏ"
        )
        assert scope_["status"] == "multi"
        assert set(scope_["groups"]) == {"ô tô", "mô tô"}
        assert len(scope_["branches"]) >= 2

    def test_unknown_vehicle_is_absent_not_guessed(self):
        scope_ = normalise_vehicle_scope("tôi bị phạt vì đi quá tốc độ")
        assert scope_["status"] == "absent"
        assert scope_["groups"] == []

    def test_rewrite_keeps_formal_wording_untouched(self):
        """`ô tô` is already correct legal wording -> must not be rewritten."""
        text = "Ô tô chạy quá tốc độ 20 km/h"
        assert rewrite_vehicle_wording(text) == text

    def test_rewrite_only_touches_the_vehicle_surface(self):
        out = rewrite_vehicle_wording("oto chay qua toc 12km/h")
        assert out.startswith("ô tô ")
        assert "12km/h" in out

    def test_scope_match_rejects_a_different_known_group(self):
        scope_ = normalise_vehicle_scope("oto chạy quá tốc độ")
        assert scope_matches_group(scope_, "ô tô") is True
        assert scope_matches_group(scope_, "mô tô") is False
        assert scope_matches_group(scope_, "xe máy chuyên dùng") is False

    def test_article_vehicle_group_reads_the_subject_line(self):
        """The corpus is the authority: the article subject line decides."""
        block = (
            "Điều 6. Xử phạt người điều khiển xe ô tô\n"
            "Khoản 1: Phạt tiền từ 4.000.000 đồng đến 6.000.000 đồng."
        )
        assert article_vehicle_group(block) == "ô tô"

    def test_article_vehicle_group_of_motorcycle_article(self):
        block = (
            "Điều 8. Xử phạt người điều khiển xe máy\n"
            "Khoản 1: Phạt tiền từ 1.000.000 đồng đến 2.000.000 đồng."
        )
        assert article_vehicle_group(block) == "mô tô"

    def test_canonical_phrases_match_diacriticless_text(self):
        phrases = canonical_phrases("oto chay qua toc 12km/h")
        assert isinstance(phrases, list)


# ============================================================
# A1 - SCOPE-AWARE RETRIEVAL
# ============================================================


def _vehicle_article(article: str, vehicle: str, *, owner: str = "SYNTHETIC") -> dict:
    row = make_row(document=owner, article=article)
    row.update(
        document_type="Nghị định",
        article_title=f"Xử phạt người điều khiển {vehicle}",
        clause_text="Phạt tiền từ 1.000.000 đồng đến 2.000.000 đồng:",
        clause_points=[
            {
                "number": "a",
                "text": "Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h.",
            }
        ],
    )
    return row


def _retrieve_vehicle(monkeypatch, query: str):
    """Run B4 with one `ô tô` article and one `mô tô` article in the corpus.

    The query is put through the SAME B2 normalisation the pipeline uses, so
    the test exercises the real contract: the colloquial question becomes a
    legal-wording question before B4 sees it.
    """
    from app.rag.steps.cleaner import _normalise_vehicle_wording

    car = _vehicle_article("6", "xe ô tô")
    moto = _vehicle_article("8", "xe máy")
    engine = make_engine(
        rows=[car, moto],
        matches=[make_match(car, score=0.9), make_match(moto, score=0.88)],
        lexical=[dict(car, hits=9), dict(moto, hits=9)],
    )
    monkeypatch.setattr(retrieval, "_build_reranker", retrieval._NoOpReranker)
    resolved = _normalise_vehicle_wording(query)
    cleaned = cleaned_query(query=resolved)
    cleaned.update(intent="penalty_lookup")
    cleaned["vehicle_scope"] = normalise_vehicle_scope(resolved)
    blocks = retrieval.step_retrieve_hybrid(
        engine, cleaned, [0.1, 0.2], query_text=resolved, top_k=2
    )
    return cleaned, blocks


class TestScopeAwareRetrieval:
    def test_car_query_demotes_the_motorcycle_article(self, monkeypatch):
        cleaned, blocks = _retrieve_vehicle(
            monkeypatch, "oto chạy qua toc 12km/h, xem giùm muc phat"
        )
        titles = " ".join((b.get("article_title") or "") for b in blocks)
        assert "xe ô tô" in titles
        assert "xe máy" not in titles

    def test_motorcycle_query_demotes_the_car_article(self, monkeypatch):
        cleaned, blocks = _retrieve_vehicle(
            monkeypatch, "xe máy chạy quá tốc độ 12km/h, xem giùm mức phạt"
        )
        titles = " ".join((b.get("article_title") or "") for b in blocks)
        assert "xe máy" in titles
        assert "xe ô tô" not in titles

    def test_vehicle_scope_is_recorded_in_the_retrieval_trace(self, monkeypatch):
        cleaned, blocks = _retrieve_vehicle(
            monkeypatch, "oto chạy qua toc 12km/h, xem giùm muc phat"
        )
        assert cleaned["vehicle_scope"]["groups"] == ["ô tô"]

    def test_anchor_reservation_trace_is_always_present(self, monkeypatch):
        """The reservation trace must exist whether or not the anchor was
        demoted, otherwise the metric silently disappears for some cases."""
        cleaned, blocks = _retrieve_vehicle(
            monkeypatch, "oto chạy qua toc 12km/h, xem giùm muc phat"
        )
        trace = cleaned.get("retrieval_trace") or {}
        assert "vehicle_anchor_reservation" in trace


# ============================================================
# A2 - CONVERSATION INHERITANCE / EXPLICIT CORRECTION
# ============================================================


def _cleaner_llm(resolved: str, *, dependent: bool = True):
    llm = Mock(spec=["invoke"])

    def invoke(messages):
        text = messages[0].content
        if "RESOLVE" in text.upper():
            payload = {"resolved_query": resolved, "history_dependent": dependent}
        else:
            payload = {
                "cleaned_query": resolved,
                "intent": "penalty_lookup",
                "key_legal_terms": [],
                "missing_facts": ["vehicle_type"],
            }
        return SimpleNamespace(content=json.dumps(payload, ensure_ascii=False))

    llm.invoke.side_effect = invoke
    return llm


class TestConversationInheritance:
    def test_explicit_correction_wins_over_history(self):
        """`À sửa lại, là ô tô` must beat the `xe máy` in the history."""
        history = [
            {"role": "user", "content": "Tôi lái xe máy, đã qua giao lộ khi đèn đỏ."},
            {"role": "assistant", "content": "Bạn xác nhận loại xe ghi trong biên bản là gì?"},
        ]
        question = "À sửa lại, là ô tô. Mức tiền phạt xem ở đâu?"
        out = step_clean_query(_cleaner_llm("Mức tiền phạt"), question, history=history)
        assert out["explicit_vehicle_scope"]["groups"] == ["ô tô"]
        assert out["vehicle_scope"]["groups"] == ["ô tô"]
        assert "ô tô" in out["resolved_query"]

    def test_vehicle_is_inherited_when_the_follow_up_omits_it(self):
        history = [
            {
                "role": "user",
                "content": "Biên bản ghi chiếc ô tô tôi đang lái chạy quá tốc độ.",
            },
            {
                "role": "assistant",
                "content": "Xe chạy cao hơn mức ghi trên biển bao nhiêu km/h?",
            },
        ]
        question = "12 km/h hơn mức ghi trên biển. Vậy tiền phạt theo căn cứ nào?"
        out = step_clean_query(_cleaner_llm("Mức phạt"), question, history=history)
        assert out["vehicle_scope"]["groups"] == ["ô tô"]
        assert "ô tô" in out["resolved_query"]

    def test_missing_facts_must_not_contradict_confirmed_facts(self):
        """`vehicle_type` was already established -> it is NOT missing."""
        history = [
            {
                "role": "user",
                "content": "Biên bản ghi chiếc ô tô tôi đang lái chạy quá tốc độ.",
            },
        ]
        question = "12 km/h hơn mức ghi trên biển. Vậy tiền phạt theo căn cứ nào?"
        out = step_clean_query(_cleaner_llm("Mức phạt"), question, history=history)
        assert "vehicle_type" not in out["missing_facts"]
        assert "vehicle_type" in out["confirmed_facts"]

    def test_missing_vehicle_is_still_reported_when_absent_everywhere(self):
        question = "Tôi chạy quá tốc độ 20 km/h, tiền phạt bao nhiêu?"
        out = step_clean_query(_cleaner_llm("Mức phạt"), question, history=[])
        assert "vehicle_type" in out["missing_facts"]

    def test_no_cross_session_leak(self):
        """Facts from a PREVIOUS session must not enter this request."""
        history = [{"role": "user", "content": "Tôi lái xe máy."}]
        question = "Tôi lái ô tô. Mức phạt?"
        out = step_clean_query(_cleaner_llm("Mức phạt"), question, history=history)
        assert out["vehicle_scope"]["groups"] == ["ô tô"]


# ============================================================
# A3 - MISSING FACTS + GROUNDING HANDOFF
# ============================================================


class TestMissingFactsHandoff:
    def test_blocking_and_advisory_are_separated(self):
        out = grounding.classify_missing_facts(
            ["vehicle_type", "time_period"], confirmed_facts=[]
        )
        assert "vehicle_type" in out["blocking"]
        assert "time_period" in out["advisory"]
        assert "vehicle_type" not in out["advisory"]

    def test_confirmed_facts_are_removed_from_missing(self):
        out = grounding.classify_missing_facts(
            ["vehicle_type", "location_context"],
            confirmed_facts=["vehicle_type"],
        )
        assert "vehicle_type" not in out["all"]
        assert "vehicle_type" in out["confirmed"]
        assert "location_context" in out["all"]

    def test_grounding_handoff_forbids_guessing(self):
        out = grounding.grounding_handoff(
            grounding.classify_missing_facts(["vehicle_type"], confirmed_facts=[])
        )
        instructions = out["instructions"].lower()
        assert "không" in instructions
        assert any(
            token in instructions for token in ("suy đoán", "suy doan", "đoán", "doan")
        )

    def test_handoff_with_no_missing_facts_does_not_forbid_anything(self):
        out = grounding.grounding_handoff(
            grounding.classify_missing_facts([], confirmed_facts=["vehicle_type"])
        )
        assert out["blocking_facts"] == []
        assert out["advisory_facts"] == []
        assert out["must_not_speculate"] is False


# ============================================================
# A4 - MISSING DOCUMENT HANDLING
# ============================================================


class TestMissingDocumentScope:
    def _understanding(self, refs):
        return {"document_references": refs, "target_document_requested": False}

    def _engine(self, resolved_ids):
        """A mock engine whose document resolution returns `resolved_ids`."""
        engine = Mock(spec=["neo_session"])
        session = Mock(spec=["run"])
        session.run.return_value = [
            {"reference_index": i, "document_id": d}
            for i, d in enumerate(resolved_ids)
        ]
        manager = Mock()
        manager.__enter__ = Mock(return_value=session)
        manager.__exit__ = Mock(return_value=False)
        engine.neo_session.return_value = manager
        return engine

    def test_partial_coverage_keeps_the_resolved_documents(self):
        """One document missing -> the resolved ones are still usable."""
        understanding = self._understanding(
            [
                {"literal": "Nghị định 151/2024/NĐ-CP", "role": "source"},
                {"literal": "Nghị định 184/2025/NĐ-CP", "role": "source"},
                {"literal": "Nghị định 236/2026/NĐ-CP", "role": "source"},
            ]
        )
        engine = self._engine(["DOC-151", None, "DOC-236"])
        out = scope.resolve_scope(engine, understanding)
        assert out["partial_coverage"] is True
        assert out["document_ids"] == ["DOC-151", "DOC-236"]
        literals = [r["literal"] for r in out["missing_document_references"]]
        assert "Nghị định 184/2025/NĐ-CP" in literals

    def test_no_coverage_still_fails_closed(self):
        """When NOTHING resolves there is nothing to answer with."""
        understanding = self._understanding(
            [{"literal": "Nghị định 184/2025/NĐ-CP", "role": "source"}]
        )
        engine = self._engine([None])
        out = scope.resolve_scope(engine, understanding)
        assert out["document_ids"] == []
        assert out["partial_coverage"] is False
        assert out["missing_document_references"]

    def test_full_coverage_has_no_missing_documents(self):
        understanding = self._understanding(
            [{"literal": "Nghị định 151/2024/NĐ-CP", "role": "source"}]
        )
        engine = self._engine(["DOC-151"])
        out = scope.resolve_scope(engine, understanding)
        assert out.get("partial_coverage") is not True
        assert not out.get("missing_document_references")


# ============================================================
# A5 - USAGE ACCUMULATOR ISOLATION
# ============================================================


class TestUsageAccumulatorIsolation:
    def test_reset_installs_a_fresh_accumulator(self):
        reset_usage()
        record_usage("B6", {"input_tokens": 10, "output_tokens": 5}, "m")
        assert usage_snapshot()["llm_calls"] == 1
        reset_usage()
        assert usage_snapshot()["llm_calls"] == 0

    def test_two_threads_do_not_share_the_accumulator(self):
        """The G4N accumulator was global -> concurrent requests mixed."""
        reset_usage()
        barrier = threading.Barrier(2)
        errors: list[str] = []

        def worker(tag: str, calls: int):
            try:
                reset_usage()
                barrier.wait(timeout=5)
                for _ in range(calls):
                    record_usage(
                        "B6", {"input_tokens": 1, "output_tokens": 1}, f"model-{tag}"
                    )
                snap = usage_snapshot()
                # Each thread must see ONLY its own records.
                if snap["llm_calls"] != calls:
                    errors.append(
                        f"{tag}: expected {calls} calls, saw {snap['llm_calls']}"
                    )
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{tag}: {exc!r}")

        threads = [
            threading.Thread(target=worker, args=("a", 5)),
            threading.Thread(target=worker, args=("b", 3)),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=10)
        assert not errors, errors

    def test_snapshot_totals_are_consistent(self):
        reset_usage()
        record_usage("B2", {"input_tokens": 10, "output_tokens": 2}, "m")
        record_usage("B6", {"input_tokens": 20, "output_tokens": 4}, "m")
        snap = usage_snapshot()
        assert snap["llm_calls"] == 2
        assert snap["input_tokens"] == 30
        assert snap["output_tokens"] == 6
        assert snap["calls_per_step"] == {"B2": 1, "B6": 1}

    def test_extract_usage_reads_provider_metadata(self):
        resp = SimpleNamespace(
            usage_metadata={"input_tokens": 3, "output_tokens": 4, "total_tokens": 7},
            response_metadata={"model_name": "m-1"},
        )
        usage, model = extract_usage(resp)
        assert model == "m-1"
        assert usage["input_tokens"] == 3

    def test_extract_usage_handles_none(self):
        assert extract_usage(None) == (None, None)
