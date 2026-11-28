from app.rag.steps.normalisation import normalise_colloquial


def test_excess_speed_shorthand_keeps_quantity_and_negation():
    assert normalise_colloquial("xe tải chay qua toc 17,5 km/h") == "xe tải chạy quá tốc độ 17,5 km/h"
    assert normalise_colloquial("không vuot qua toc 8 km / h") == "không vượt quá tốc độ 8 km / h"


def test_shorthand_does_not_turn_an_absolute_speed_into_excess():
    assert normalise_colloquial("xe khách chạy 52 km/h") == "xe khách chạy 52 km/h"
    assert "chay qua" in normalise_colloquial("chay qua toc kế")


def test_excess_speed_shorthand_is_idempotent():
    once = normalise_colloquial("xe tải chay qua toc 18km/h")
    assert normalise_colloquial(once) == once
