"""A real move is caught on time, never early, and not from noise or relabeling."""

from __future__ import annotations

import numpy as np

from padres_analytics.study.process_change import (
    Table,
    filed_too,
    first_lookalike,
    looks,
    others_shift,
    pitcher_table,
)


def _pitches(outings: int = 30, moved_from: int = 99, by: float = 0.0, seed: int = 1):
    """Forty pitches an outing, two types; release side moves ``by`` inches from one outing on."""
    rng = np.random.default_rng(seed)
    outing = np.repeat(np.arange(outings), 40)
    kind = np.where(rng.random(len(outing)) < 0.6, "FF", "SL")
    fast = (kind == "FF")[:, None]
    shape = np.where(fast, [94.0, 6.0, 15.0], [85.0, -4.0, 2.0])
    shape = shape + rng.normal(0, 1, shape.shape) + rng.normal(0, 0.4, (outings, 3))[outing]
    release = rng.normal(0, 1, (len(outing), 2)) + rng.normal(0, 0.8, (outings, 2))[outing]
    release[:, 0] += np.where(outing >= moved_from, by, 0.0)
    return outing, kind, shape, release


def _feature(t: Table, what: str) -> int:
    return [name for _, name in t.names].index(what)


def test_a_moved_release_point_is_dated_and_nothing_else_is_blamed() -> None:
    t = pitcher_table(*_pitches(moved_from=18, by=-8.0))
    found = looks(t, 5, 3)
    f = _feature(t, "release side")
    assert abs(found.z[-1, f]) > 8 and found.shift[-1, f] < -6
    assert abs(int(found.first_new[-1, f]) - 18) <= 1
    others = np.delete(np.abs(found.z[-1]), f)
    assert np.nanmax(others) < 5


def test_a_later_game_cannot_change_an_earlier_answer() -> None:
    outing, kind, shape, release = _pitches(moved_from=18, by=-8.0)
    whole = pitcher_table(outing, kind, shape, release)
    early = outing < 20
    part = pitcher_table(outing[early], kind[early], shape[early], release[early])
    a, b = looks(whole, 5, 3), looks(part, 5, 3)
    np.testing.assert_allclose(a.z[:20], b.z, equal_nan=True)
    np.testing.assert_allclose(a.shift[:20], b.shift, equal_nan=True)


def test_steady_pitchers_stay_under_the_bar() -> None:
    top = [np.nanmax(np.abs(looks(pitcher_table(*_pitches(seed=s)), 5, 3).z)) for s in range(40)]
    assert np.quantile(top, 0.9) < 5


def test_renaming_a_pitch_does_not_make_a_new_one() -> None:
    outing, _, shape, _ = _pitches()
    first = first_lookalike(shape, outing)
    assert (first[outing > 5] <= outing[outing > 5]).mean() > 0.95
    shape[outing >= 20] += [0.0, 0.0, 30.0]
    assert (first_lookalike(shape, outing)[outing >= 20] >= 20).all()


def test_renaming_a_pitch_is_not_a_change_in_what_he_throws() -> None:
    outing, kind, shape, release = _pitches()
    named = kind.astype("<U3")
    named[(outing >= 18) & (kind == "SL")] = "ST"
    same = looks(pitcher_table(outing, kind, shape, release), 5, 3)
    renamed = looks(pitcher_table(outing, named, shape, release), 5, 3)
    np.testing.assert_allclose(same.z, renamed.z, equal_nan=True)


def test_a_pitch_he_had_never_thrown_shows_as_new_whatever_it_is_called() -> None:
    outing, kind, shape, release = _pitches()
    late = np.flatnonzero((outing >= 18) & (kind == "SL"))[::2]
    shape[late] += [-6.0, 10.0, -14.0]
    t = pitcher_table(outing, kind, shape, release)
    f = t.names.index(("new", "usage"))
    assert looks(t, 5, 3).z[-1, f] > 8


def test_a_rare_pitch_is_not_read_before_he_has_thrown_enough_of_it() -> None:
    outing, kind, shape, release = _pitches()
    rare = np.flatnonzero(kind == "SL")
    keep = np.ones(len(kind), bool)
    keep[rare[outing[rare] < 20]] = False
    keep[rare[outing[rare] < 12][::20]] = True
    outing, kind, shape, release = outing[keep], kind[keep], shape[keep], release[keep]
    whole = looks(pitcher_table(outing, kind, shape, release), 5, 3)
    cut = outing < 20
    t = pitcher_table(outing[cut], kind[cut], shape[cut], release[cut])
    assert not any(k == "SL" for k, _ in t.names)
    full = pitcher_table(outing, kind, shape, release)
    mine = [i for i, (k, _) in enumerate(full.names) if k == "SL"]
    assert mine and np.isnan(whole.z[:20, mine]).all()


def test_what_moved_for_everyone_is_measured_from_the_others() -> None:
    others = []
    for s in range(10):
        outing, kind, shape, release = _pitches(moved_from=15, by=3.0, seed=50 + s)
        others.append((np.arange(30), pitcher_table(outing, kind, shape, release)))
    shift, variance, n = others_shift(others, "release side", 15, 29)
    assert n == 10 and abs(shift - 3.0) < 0.6 and variance > 0
    assert others_shift(others[:3], "release side", 15, 29) == (0.0, 0.0, 3)


def test_a_rare_curve_taken_for_a_sweeper_is_not_a_slower_sweeper() -> None:
    rng = np.random.default_rng(4)
    outing = np.repeat(np.arange(24), 40)
    late = outing >= 8
    kind = np.where(rng.random(len(outing)) < 0.6, "SI", np.where(late, "KC", "ST"))
    kind[np.isin(np.arange(len(outing)), np.flatnonzero((kind == "ST") & ~late)[::20])] = "KC"
    center = {"SI": (94.0, 14.0, 8.0), "ST": (86.0, -12.0, 0.0), "KC": (82.0, -9.0, -5.0)}
    shape = np.array([center[k] for k in kind]) + rng.normal(0, 1, (len(kind), 3))
    t = pitcher_table(outing, kind, shape, np.zeros((len(kind), 2)))
    f, found = t.names.index(("ST", "speed")), looks(t, 5, 3)
    assert found.shift[-1, f] < -2 and abs(found.z[-1, f]) > 8
    args = (("ST", "speed"), int(found.first_new[-1, f]), 23, float(found.shift[-1, f]))
    assert not filed_too(kind, shape, outing, *args)


def test_a_real_change_shows_under_both_namings_and_a_later_game_is_not_read() -> None:
    outing, kind, shape, _ = _pitches()
    shape[(kind == "SL") & (outing >= 18), 0] -= 2.5
    args = (kind, shape, outing, ("SL", "speed"), 18, 22, -2.5)
    assert filed_too(*args)
    shape[outing > 22, 0] += 50
    assert filed_too(*args)


def test_a_change_of_shape_in_the_shared_new_name_is_not_trusted() -> None:
    outing, kind, shape, _ = _pitches()
    assert not filed_too(kind, shape, outing, ("new", "speed"), 18, 22, -4.0)
    assert filed_too(kind, shape, outing, ("new", "usage"), 18, 22, 0.3)
