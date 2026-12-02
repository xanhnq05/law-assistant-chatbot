"""Targeted regressions from the live B2 through B6 admission replay."""

from app.rag.granular import _inside_band
from app.rag.steps.cleaner import step_clean_query
from app.rag.steps.retrieval import _direct_legal_clauses
from app.rag.steps.vehicle_scope import normalise_vehicle_scope


def _history(*turns):
    return [
        msg
        for text in turns
        for msg in ({"role": "user", "content": text}, {"role": "assistant", "content": "Hãy bổ sung dữ kiện."})
    ]


def test_affirmed_breath_reading_keeps_topic_with_bounded_history():
    history = _history("Tôi đi xe máy.", "Tôi chưa có kết quả đo.", "À tôi nhầm, tôi đi ô tô.")
    report = "Kết quả đo là 0,3 mg/l khí thở, không phải 0,5 mg/l."
    result = step_clean_query(None, report, history)
    assert result["history_dependent"]
    assert result["vehicle_scope"]["groups"] == ["ô tô"]
    assert result["retrieval_topic"] == "nồng độ cồn"
    assert result["retrieval_measurement"] == "0,3 mg/l"
    assert result["original"] == report

    other = step_clean_query(None, report, _history("Tôi đi ô tô.", "Tôi đỗ xe sai quy định."))
    assert other["vehicle_scope"]["groups"] == []
    assert not step_clean_query(None, "Hàm lượng là 0,3 mg/l.")["retrieval_topic"]
    assert not step_clean_query(None, "Bạn tôi đo được 0,3 mg/l khí thở.")["retrieval_topic"]
    hypothetical = step_clean_query(None, "Điều khiển ô tô có nồng độ cồn 0,3 mg/l khí thở bị xử phạt thế nào?")
    assert hypothetical["retrieval_measurement"] == "0,3 mg/l"


def test_vehicle_self_correction_keeps_an_available_legal_anchor():
    result = step_clean_query(
        None, "À tôi nhầm, tôi đi ô tô.",
        _history("Tôi uống bia rồi chạy xe thì sao?", "Tôi đi xe máy.", "Tôi chưa có kết quả đo."),
    )
    assert result["history_dependent"] and result["retrieval_topic"] == "nồng độ cồn"
    assert result["vehicle_scope"]["groups"] == ["ô tô"]
    assert result["missing_facts"] == ["measured_alcohol_level"]


def _clause(name, body, *, eligible=True, article_title="Xử phạt người điều khiển xe ô tô", status="active"):
    return {
        "vector_id": name, "type": "clause", "verification_state": status, "text_source": "neo4j",
        "clause_points": [{"id": name + "-point", "text": body}], "article_title": article_title,
        "applicability": {"conclusion_allowed": eligible},
    }


def test_operative_priority_prefers_supported_quantity_without_adding_candidates():
    q = "Ô tô có nồng độ cồn 0,3 mg/l khí thở bị xử phạt thế nào?"
    requests = {"retrieval_topic":"nồng độ cồn","retrieval_measurement":"0,3 mg/l","intent":"penalty_lookup"}
    low = _clause("low", "Có nồng độ cồn chưa vượt quá 0,25 miligam/1 lít khí thở.")
    band = "Có nồng độ cồn vượt quá 0,25 miligam đến 0,4 miligam/1 lít khí thở."
    passing = _clause("in-range", band)
    title_only = _clause("title-only", "Vận chuyển hàng.", article_title="Xử phạt người điều khiển xe ô tô, nồng độ cồn")
    restricted = _clause("restricted", band, eligible=False)
    inactive = _clause("inactive", band, status="inactive")
    wrong_vehicle = _clause("moto", band, article_title="Xử phạt người điều khiển xe mô tô, xe gắn máy")
    candidates = [title_only, low, restricted, inactive, wrong_vehicle, passing]

    assert _direct_legal_clauses(q, requests, normalise_vehicle_scope(q), candidates) == [passing, low]
    assert not _inside_band("0,25 mg/l", band)
    assert not _inside_band("0,3 kg", band)
    assert _inside_band("12 km/h", "Chạy quá tốc độ quy định từ 10 km/h đến 20 km/h.")


def test_same_operative_priority_can_use_existing_speed_conduct():
    q = "Tôi chạy ô tô vượt quá tốc độ 12 km/h thì bị phạt bao nhiêu?"
    narrow = _clause("speed", "Điều khiển xe chạy quá tốc độ quy định từ 10 km/h đến 20 km/h.")
    other = _clause("other", "Điều khiển xe không có gương chiếu hậu.")
    assert _direct_legal_clauses(q, {"intent": "penalty_lookup"}, normalise_vehicle_scope(q), [other, narrow]) == [narrow]
