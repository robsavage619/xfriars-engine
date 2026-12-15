from __future__ import annotations

import pytest

from padres_analytics.study import protocol
from padres_analytics.study.sim_manifest import Game, Manifest, manifest_digest


def manifest(**over) -> Manifest:
    base = dict(
        question_id="q", question_revision=1, mode="scenario",
        issued="2026-06-01T12:00:00Z", expires="2026-06-02T12:00:00Z",
        schedule_version="s1", schedule_known_at="2026-06-01T06:00:00Z",
        schedule=[Game(game_pk=1, date="2026-06-02", home=135, away=137),
                  Game(game_pk=2, date="2026-06-02", home=135, away=137)],
        event_vocabulary=["K", "BB"], outcome_units={"runs": "runs"},
        input_digests={"packet": "a" * 64}, model_version="m1", seed="s", draws=10,
        rule_vintage="2026", assumptions=[], unknowns=[],
    )  # fmt: skip
    return Manifest(**{**base, **over})


def test_digest_changes_on_any_evidence_change_and_not_on_rebuild():
    base = manifest_digest(manifest())
    assert manifest_digest(manifest()) == base
    for over in (
        {"seed": "t"},
        {"draws": 11},
        {"input_digests": {"packet": "b" * 64}},
        {"unknowns": ["closer health"]},
        {"schedule_version": "s2"},
    ):
        assert manifest_digest(manifest(**over)) != base


def test_blocks_duplicate_games_stale_and_future_schedules():
    g = Game(game_pk=1, date="2026-06-02", home=1, away=2)
    for over, word in (
        ({"schedule": [g, g]}, "duplicate game"),
        ({"schedule_known_at": "2026-05-28T00:00:00Z"}, "stale"),
        ({"schedule_known_at": "2026-06-01T13:00:00Z"}, "not known"),
        ({"expires": "2026-06-01T12:00:00Z"}, "expires"),
        ({"schedule": [Game(game_pk=1, date="2026-06-02", home=1, away=1)]}, "itself"),
    ):
        with pytest.raises(protocol.ProtocolError, match=word):
            manifest_digest(manifest(**over))
