"""The exporter writes only allow-listed fields and runs the gates before it writes."""

from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path

import duckdb
import pytest
from typer.testing import CliRunner

from padres_analytics import cli
from padres_analytics.export import (
    ExportError,
    build_depths,
    check_dir,
    export_story,
    gate,
    validate_record,
)

_PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64
_FACTS = {
    "kind": "dataset",
    "title": "Tatis barrel rate",
    "as_of": "2026-06-09",
    "columns": [{"key": "brl", "label": "Barrel %", "role": "measure"}],
    "rows": [[18.2]],
    "hero": {"value": "18.2%", "label": "Barrel Rate", "context": "4th in MLB"},
    "framing": "4th-best in MLB (Statcast era)",
    "source": "Baseball Savant",
    "headline": "Tatis barrel rate is 18.2%",
    "claim_scope": "since_2015",
    "facts": {"padre_value": 18.2, "padre_rank": 4},
}


def _seed(
    conn: duckdb.DuckDBPyConnection, tmp_path: Path, caption: str, status: str = "approved"
) -> None:
    card = tmp_path / "src.png"
    card.write_bytes(_PNG)
    conn.execute(
        "INSERT INTO stat_candidates (candidate_id, detector, subject, as_of, payload_kind,"
        " facts_json, provenance_json, coverage_window, claim_scope, novelty_score)"
        " VALUES ('c1', 'd', 'Tatis', '2026-06-09', 'dataset', ?, '[]', 'Statcast 2015+',"
        " 'since_2015', 1.0)",
        [json.dumps(_FACTS)],
    )
    conn.execute(
        "INSERT INTO tweet_drafts (draft_id, candidate_id, text, media_path, status)"
        " VALUES ('d1', 'c1', ?, ?, ?)",
        [caption, str(card), status],
    )


def test_export_writes_record_and_card(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    out = tmp_path / "out"
    path = export_story(padres_db, "c1", out)
    rec = json.loads(path.read_text())
    assert rec["card"]["file"] == "og/c1.png" and rec["card"]["alt"]
    assert (out / "og" / "c1.png").read_bytes() == _PNG
    assert rec["sources"] == ["Baseball Savant"] and rec["through"] == "2026-06-09"
    assert check_dir(out) == 1


def test_digit_audit_blocks_a_number_the_facts_lack(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 19.9%.")
    with pytest.raises(ExportError, match="digit audit"):
        export_story(padres_db, "c1", tmp_path / "out")
    assert not (tmp_path / "out" / "c1.json").exists()


def test_scope_guard_blocks_a_statcast_claim_that_reaches_back(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, best ever.")
    with pytest.raises(ExportError, match="Scope upgrade"):
        export_story(padres_db, "c1", tmp_path / "out")


def test_pending_draft_is_not_exported(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%.", status="pending")
    with pytest.raises(ExportError, match="no verified"):
        export_story(padres_db, "c1", tmp_path / "out")


def test_field_outside_the_allow_list_fails_the_build_and_is_named(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%.")
    out = tmp_path / "out"
    path = export_story(padres_db, "c1", out)
    rec = json.loads(path.read_text())
    rec["provenance_sql"] = "SELECT * FROM private"
    path.write_text(json.dumps(rec))
    with pytest.raises(ExportError, match="provenance_sql"):
        check_dir(out)


def test_likeness_flag_rerenders_instead_of_reusing_the_stored_card(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%.")
    monkeypatch.setenv("PADRES_NO_LIKENESS", "1")
    seen: list[str] = []

    def fake_render(dataset: object, out_dir: Path, stem: str) -> Path:
        seen.append(stem)
        p = out_dir / f"{stem}.png"
        p.write_bytes(_PNG)
        return p

    export_story(padres_db, "c1", tmp_path / "out", render_fn=fake_render)
    assert seen == ["c1"]


def test_record_carries_verdict_gloss_and_proof(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    padres_db.execute(
        "UPDATE stat_candidates SET provenance_json = ? WHERE candidate_id = 'c1'",
        [json.dumps([{"source_table": "statcast_batter_percentile_ranks"}])],
    )
    rec = json.loads(export_story(padres_db, "c1", tmp_path / "out").read_text())
    assert rec["verdict"] == "Barrel Rate 18.2%, 4th in MLB"
    assert rec["gloss"]["text"].startswith("Barrel% is") and rec["gloss"]["league_average"] is None
    assert rec["proof"] == {
        "sample_size": None,
        "control": None,
        "source": "Baseball Savant",
        "query": "statcast_batter_percentile_ranks",
    }


def test_unglossed_stat_exports_without_a_gloss(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    facts = {**_FACTS, "hero": {"value": "18.2%", "label": "Zorp", "context": "4th in MLB"}}
    padres_db.execute("UPDATE stat_candidates SET facts_json = ?", [json.dumps(facts)])
    rec = json.loads(export_story(padres_db, "c1", tmp_path / "out").read_text())
    assert rec["gloss"] is None


def test_gate_audits_the_verdict_and_gloss(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    rec = json.loads(export_story(padres_db, "c1", tmp_path / "out").read_text())
    rec["verdict"] = "Barrel Rate 19.9%, 4th in MLB"
    with pytest.raises(ExportError, match="digit audit"):
        gate(validate_record(rec), _FACTS)


def test_xwoba_gloss_prints_the_engine_league_value_never_the_typed_anchor(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """The league reference is the PA-weighted 300+ PA value for the as-of season, or none."""
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    facts = {**_FACTS, "hero": {"value": ".400", "label": "xwOBA", "context": "4th in MLB"}}
    padres_db.execute("UPDATE stat_candidates SET facts_json = ?", [json.dumps(facts)])
    rec = json.loads(export_story(padres_db, "c1", tmp_path / "a").read_text())
    assert rec["gloss"]["text"].startswith("xwOBA is") and rec["gloss"]["league_average"] is None
    for pid, pa, xw in [(1, 600, 0.400), (2, 300, 0.250), (3, 299, 0.900)]:
        padres_db.execute(
            "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, est_woba)"
            " VALUES (?, 'P, Q', 2026, ?, ?)",
            [pid, pa, xw],
        )
    rec = json.loads(export_story(padres_db, "c1", tmp_path / "b").read_text())
    assert rec["gloss"]["league_average"] == ".350 (2026, PA-weighted, hitters with 300+ PA)"


def test_gate_audits_the_league_average_against_its_source() -> None:
    """A league reference digit its source does not hold fails the export."""
    rec = validate_record(
        {
            "record_id": "c1",
            "headline": "Tatis xwOBA",
            "verdict": "xwOBA",
            "gloss": {"text": "xwOBA is", "league_average": ".351 (2026, PA-weighted, 300+ PA)"},
            "proof": {"source": "Baseball Savant"},
            "caption": "Tatis",
            "framing": "",
            "claim_scope": "since_2015",
            "coverage_window": "Statcast 2015+",
            "sources": ["Baseball Savant"],
            "through": "2026-06-09",
        }
    )
    source = {"value": ".350", "season": 2026, "min_pa": 300}
    with pytest.raises(ExportError, match=r"digit audit failed on \['.351'\]"):
        gate(rec, {}, source)
    assert rec.gloss is not None
    gloss = rec.gloss.model_copy(update={"league_average": ".350 (2026, PA-weighted, 300+ PA)"})
    gate(rec.model_copy(update={"gloss": gloss}), {}, source)


def test_barrel_gloss_prints_the_engine_league_rate_never_the_typed_anchor(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """The typed 8% never prints; the 2026 per-batted-ball rate over 300+ PA hitters does."""
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    padres_db.execute(
        "INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, est_woba)"
        " VALUES (1, 'P, Q', 2026, 500, .320)"
    )
    padres_db.execute(
        "INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, attempts,"
        " barrels) VALUES (1, 'P, Q', 2026, 400, 30)"
    )
    rec = json.loads(export_story(padres_db, "c1", tmp_path / "out").read_text())
    assert rec["gloss"]["league_average"] == "7.5% (2026, per batted ball, hitters with 300+ PA)"


@pytest.mark.parametrize(
    ("label", "table", "printed"),
    [
        ("xwOBA", "statcast_batting_expected", True),
        ("xwOBA", "statcast_pitcher_percentile_ranks", False),
        ("xwOBA", "statcast_pitching_expected", False),
        ("ERA", "player_season_pitching", True),
        ("ERA", "player_season_batting", False),
    ],
)
def test_league_reference_prints_only_for_its_own_side(
    label: str, table: str, printed: bool
) -> None:
    """Hitter cohorts never print beside a pitcher story, nor league ERA beside a hitter's."""
    facts = {"hero": {"value": "1", "label": label, "context": "c"}}
    league = {"xwoba": ("hitters", {}), "era": ("pitchers", {})}
    depths = build_depths(facts, [{"source_table": table}], "h", league)
    assert (depths["gloss"]["league_average"] is not None) is printed
    assert (depths["league_source"] is not None) is printed


def test_export_story_command_writes_the_record_and_refuses_an_unreviewed_draft(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("padres_analytics.storage.db.connect", lambda **k: nullcontext(padres_db))
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    out = tmp_path / "site"
    ok = CliRunner().invoke(cli.app, ["export-story", "c1", "--out", str(out)])
    assert ok.exit_code == 0 and (out / "c1.json").is_file() and (out / "og" / "c1.png").is_file()
    padres_db.execute("UPDATE tweet_drafts SET status = 'pending'")
    refused = CliRunner().invoke(cli.app, ["export-story", "c1", "--out", str(tmp_path / "x")])
    assert refused.exit_code == 1 and "no verified, approved or posted feed draft" in refused.output


def test_card_override_replaces_a_stored_path_from_another_machine(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    _seed(padres_db, tmp_path, "Tatis barrels 18.2%, 4th in MLB in the Statcast era.")
    padres_db.execute("UPDATE tweet_drafts SET media_path = '/Users/elsewhere/cards/c1.png'")
    with pytest.raises(ExportError, match="no rendered PNG card"):
        export_story(padres_db, "c1", tmp_path / "a")
    here = tmp_path / "here.png"
    here.write_bytes(_PNG)
    export_story(padres_db, "c1", tmp_path / "b", card=here)
    assert (tmp_path / "b" / "og" / "c1.png").read_bytes() == _PNG


_SPLIT = _FACTS | {
    "title": "MANNY MACHADO",
    "columns": [
        {"key": "split", "label": "Split"},
        {"key": "value", "label": "Swing Rate", "unit": "%"},
    ],
    "rows": [["at home", 31.4], ["on the road", 56.1]],
    "hero": None,
    "framing": "2026",
    "headline": "Manny Machado's swing rate is 31.4% at home against 56.1% on the road",
    "facts": {"player_name": "Manny Machado", "season": 2026},
}


@pytest.mark.parametrize(
    ("caption", "true"),
    [
        ("Manny Machado swings 31.4% of the time at home.", True),
        ("On the road, Manny Machado swings 31.4% of the time.", False),
    ],
)
def test_a_home_rate_told_as_a_road_rate_stops_at_every_door(
    padres_db: duckdb.DuckDBPyConnection,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caption: str,
    true: bool,
) -> None:
    """A5-04: the Studio edit box, the referee's packet and the site export."""
    from fastapi.testclient import TestClient

    from padres_analytics.app import api
    from padres_analytics.review.models import CLAIM_REFUSED
    from padres_analytics.review.packet import packet_for

    _seed(padres_db, tmp_path, caption)
    padres_db.execute("UPDATE stat_candidates SET facts_json = ?", [json.dumps(_SPLIT)])
    monkeypatch.setattr(api, "_ro", lambda: padres_db.cursor())
    monkeypatch.setattr(api, "_rw", lambda: padres_db.cursor())

    edit = TestClient(api.app).patch("/api/drafts/d1", json={"text": caption})
    assert edit.status_code == (200 if true else 422), edit.text
    gaps = packet_for(padres_db, "draft", "d1").not_checked
    assert any(g.startswith(CLAIM_REFUSED) for g in gaps) != true
    if true:
        assert export_story(padres_db, "c1", tmp_path / "out").exists()
    else:
        with pytest.raises(ExportError, match="kept for"):
            export_story(padres_db, "c1", tmp_path / "out")
