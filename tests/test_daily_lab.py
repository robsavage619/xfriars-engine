from __future__ import annotations

from datetime import UTC, datetime

import pytest

from padres_analytics.study import daily_lab as dl
from padres_analytics.study.export_gate import Claim

NOON = datetime(2026, 7, 1, 19, 0, tzinfo=UTC)
D = {"statcast": "a" * 64, "roster": "b" * 64}


def claim(**kw):
    base = dict(
        subject="Hitter A", verb="rose", metric="barrel rate", value=2.5, unit="points",
        denominator="batted ball", comparison="vs 2025", start="2026-04-01",
        end="2026-06-30", evidence_class="historical", synthetic=True,
    )  # fmt: skip
    return Claim(**{**base, **kw})


def test_pacific_day_not_utc_day():
    assert dl.pacific_day(datetime(2026, 7, 2, 3, 0, tzinfo=UTC)).isoformat() == "2026-07-01"
    with pytest.raises(ValueError):
        dl.pacific_day(datetime(2026, 7, 2, 3, 0))


def test_scheduled_first_one_new_per_day_and_a_dead_source_blocks_only_its_readers():
    q = [
        dl.Item("c1", 1, ("statcast",), scheduled=True),
        dl.Item("n1", 1, ("statcast",), priority=1),
        dl.Item("n2", 1, ("statcast",), priority=1, answer_changes_decision=True),
        dl.Item("n3", 1, ("roster",), priority=9),
    ]
    p = dl.plan_day(NOON, q, {"statcast": True, "roster": False})
    assert p.chosen == ["c1", "n2"]
    assert p.skipped["n3"].startswith("blocked by source roster")
    assert p.skipped["n1"] == "one new question per day"
    again = dl.plan_day(NOON, q, {"statcast": True, "roster": False}, done_today=1)
    assert again.chosen == ["c1"]
    empty = dl.plan_day(NOON, [], {})
    assert empty.chosen == [] and empty.note.startswith("no work")


def test_retry_returns_the_same_brief_at_zero_cost_and_synthetic_is_flagged():
    store: dict[str, dl.Brief] = {}
    item = dl.Item("n1", 1, ("statcast",))
    one = dl.build_brief(item, D, [claim()], ["why contact fell"], store)
    two = dl.build_brief(item, D, [claim()], ["why contact fell"], store)
    assert one is two and len(store) == 1
    assert "synthetic numbers: ineligible for export" in one.flags
    assert "independent review pending" in one.flags
    assert dl.cost_report(store) == {"briefs": 1, "usd": 0.0, "egress": False}
    changed = dl.build_brief(item, {**D, "statcast": "c" * 64}, [claim()], [], store)
    assert changed.packet_key != one.packet_key and len(store) == 2


def test_withdrawing_a_source_makes_current_descendants_stale():
    store: dict[str, dl.Brief] = {}
    a = dl.build_brief(dl.Item("n1", 1, ("statcast",)), D, [claim()], [], store)
    b = dl.build_brief(dl.Item("n2", 1, ("roster",)), D, [claim()], [], store)
    reads = {a.packet_key: {"statcast"}, b.packet_key: {"roster"}}
    assert dl.stale_briefs(store, {"statcast"}, reads) == [a.packet_key]
