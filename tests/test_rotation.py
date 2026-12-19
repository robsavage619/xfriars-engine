from __future__ import annotations

import pytest

from padres_analytics.study.rotation import Arm, allocate, runs_allowed, runs_saved

INTERNAL = [Arm("internal", 5.4, 60.0)]


def test_sixty_innings_at_point_nine_is_six_runs() -> None:
    target = Arm("rental", 4.5, 60.0)
    assert runs_saved(60.0, INTERNAL, target, 6.0) == pytest.approx(6.0)


def test_identical_swap_saves_nothing() -> None:
    assert runs_saved(60.0, INTERNAL, Arm("same", 5.4, 60.0), 6.0) == pytest.approx(0.0)


def test_zero_available_work_adds_nothing() -> None:
    assert runs_saved(60.0, INTERNAL, Arm("hurt", 3.0, 0.0), 6.0) == pytest.approx(0.0)


def test_each_inning_allocated_once() -> None:
    arms = [*INTERNAL, Arm("rental", 4.5, 40.0)]
    given, rest = allocate(100.0, arms, 6.0)
    assert sum(given) + rest == pytest.approx(100.0)
    assert given == [60.0, 40.0] and rest == 0.0


def test_duplicate_names_do_not_drop_innings() -> None:
    given, rest = allocate(60.0, [Arm("a", 5, 30), Arm("a", 5.5, 30)], 6.0)
    assert sum(given) + rest == pytest.approx(60.0)
    assert given == [30.0, 30.0]


def test_target_sharing_a_name_does_not_erase_the_base_arm() -> None:
    assert runs_saved(60.0, INTERNAL, Arm("internal", 4.5, 60.0), 6.0) == pytest.approx(6.0)


def test_arm_worse_than_fallback_takes_no_innings() -> None:
    assert runs_allowed(60.0, [Arm("bad", 7.2, 60.0)], 6.0) == pytest.approx(40.0)
    assert runs_saved(60.0, [Arm("x", 7.0, 60.0)], Arm("t", 3.0, 60.0), 6.0) == pytest.approx(20.0)


@pytest.mark.parametrize(
    "arm", [Arm("n", 5.0, float("nan")), Arm("n", float("nan"), 5.0), Arm("n", -3.0, 9.0)]
)
def test_bad_inputs_raise(arm: Arm) -> None:
    with pytest.raises(ValueError):
        allocate(9.0, [arm], 6.0)
