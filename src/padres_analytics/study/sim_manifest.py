"""Typed simulation manifest: one frozen schedule, event vocabulary and outcome units."""

from __future__ import annotations

from datetime import timedelta
from typing import Literal

from pydantic import Field

from padres_analytics.learn.lab import Digest, Record, Text
from padres_analytics.study import protocol

Mode = Literal["replay", "forecast", "scenario", "intervention"]
Unit = Literal["runs", "wins", "probability", "outs", "dollars"]
MAX_SCHEDULE_AGE = timedelta(days=2)


class Game(Record):
    """One scheduled game. A doubleheader is two games on one date."""

    game_pk: int
    date: str
    home: int
    away: int


class Manifest(Record):
    """Every input a simulation may read. Any change moves the digest."""

    question_id: Text
    question_revision: int = Field(ge=1)
    mode: Mode
    issued: str
    expires: str
    schedule_version: Text
    schedule_known_at: str
    schedule: list[Game] = Field(min_length=1)
    event_vocabulary: list[Text] = Field(min_length=1)
    outcome_units: dict[Text, Unit] = Field(min_length=1)
    input_digests: dict[Text, Digest]
    model_version: Text
    seed: Text
    draws: int = Field(ge=1)
    rule_vintage: Text
    assumptions: list[Text]
    unknowns: list[Text]


def validate(m: Manifest) -> None:
    """Block a duplicate game, a stale or future schedule, or a bad clock.

    Raises:
        protocol.ProtocolError: On the first rule broken.
    """
    pks = [g.game_pk for g in m.schedule]
    if len(set(pks)) != len(pks):
        raise protocol.ProtocolError("duplicate game_pk in schedule")
    if len(set(m.event_vocabulary)) != len(m.event_vocabulary):
        raise protocol.ProtocolError("duplicate event in vocabulary")
    issued = protocol.utc(m.issued)
    known = protocol.utc(m.schedule_known_at)
    expires = protocol.utc(m.expires)
    if known > issued:
        raise protocol.ProtocolError("schedule was not known at issue")
    if issued - known > MAX_SCHEDULE_AGE:
        raise protocol.ProtocolError("stale schedule")
    if expires <= issued:
        raise protocol.ProtocolError("expires must follow issue")
    if any(g.home == g.away for g in m.schedule):
        raise protocol.ProtocolError("a club cannot play itself")


def manifest_digest(m: Manifest) -> str:
    """Digest of the validated manifest."""
    validate(m)
    return protocol.digest(m.model_dump(mode="json"))
