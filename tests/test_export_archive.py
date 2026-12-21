"""Check the pinstripe unit before drawing it."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from padres_analytics.export import ExportError
from padres_analytics.export.archive import export_archive

if TYPE_CHECKING:
    from pathlib import Path

    import duckdb


def test_archive_combines_roles_before_ranking(
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    """Preserve ties, negative values and the original export on incomplete data."""
    padres_db.execute("CREATE SCHEMA hist")
    padres_db.execute("""
        CREATE TABLE hist.bwar_player_seasons AS SELECT * FROM (VALUES
            ('a', 'A', 1989, 'SDP', 2.0, 1, 10.0, -4.0, 'P'),
            ('a', 'A', 1989, 'SDP', -0.5, 1, NULL, NULL, 'B'),
            ('b', 'B', 1989, 'SDP', 1.5, 2, 3.0, 1.0, 'B'),
            ('b', 'B', 1989, 'SF', 1.0, 2, 1.0, 1.0, 'P'),
            ('c', 'C', 1989, 'SDP', -0.2, 3, NULL, NULL, 'P'),
            ('d', 'D', 1989, 'SF', 4.0, 4, 1.0, 1.0, 'B'),
            ('a', 'A', 1990, 'SDP', 3.0, 1, 1.0, 1.0, 'B')
        ) AS t(bref_id, name_common, year_id, team_id, war, mlb_id, runs_above_avg_off,
               runs_above_avg_def, role)
    """)
    padres_db.execute("DROP TABLE IF EXISTS main.player_season_batting")
    padres_db.execute(
        "CREATE TABLE main.player_season_batting AS SELECT 1 AS player_id, 1989 AS season, "
        "135 AS team_id, '.300' AS avg"
    )
    padres_db.execute("DROP TABLE IF EXISTS main.lahman_teams")
    padres_db.execute(
        """
        CREATE TABLE main.lahman_teams AS SELECT * FROM (VALUES
            (1989, 'NL', 'W', 'SFG', 'San Francisco Giants', 1, 92, 70),
            (1989, 'NL', 'W', 'SDP', 'San Diego Padres', 2, 89, 73),
            (1989, 'NL', 'W', 'HOU', 'Houston Astros', 3, 86, 76),
            (1989, 'NL', 'W', 'LAD', 'Los Angeles Dodgers', 4, 77, 83),
            (1989, 'NL', 'W', 'CIN', 'Cincinnati Reds', 5, 75, 87),
            (1989, 'NL', 'W', 'ATL', 'Atlanta Braves', 6, 63, 97),
            (1989, 'NL', 'E', 'CHC', 'Chicago Cubs', 1, 93, 69)
        ) AS t(yearID, lgID, divID, franchID, name, Rank, W, L)
        """
    )
    padres_db.execute("DROP TABLE IF EXISTS main.lahman_people")
    padres_db.execute(
        "CREATE TABLE main.lahman_people AS SELECT * FROM (VALUES ('bp', 'b'), "
        "('nobref', NULL)) AS t(playerID, bbrefID)"
    )
    padres_db.execute("DROP TABLE IF EXISTS main.lahman_awards_players")
    padres_db.execute(
        "CREATE TABLE main.lahman_awards_players AS SELECT * FROM (VALUES "
        "('bp', 'Silver Slugger', 1989), ('bp', 'Gold Glove', 1989), "
        "('bp', 'Gold Glove', 1990), ('nobref', 'Gold Glove', 1989)"
        ") AS t(playerID, awardID, yearID)"
    )
    with caplog.at_level("WARNING"):
        card = export_archive(padres_db, 1989, tmp_path)
    assert "nobref" in caplog.text
    # awards belong to the player-season, so one won with another club still lands on his stripe
    assert [p.awards for p in card.roster] == [[], ["Gold Glove", "Silver Slugger"], []]
    assert (card.standing.wins, card.standing.losses, card.standing.games_behind) == (89, 73, 3.0)
    assert card.standing.leader == "San Francisco Giants"
    assert [(p.war, p.rank) for p in card.roster] == [(1.5, 1), (1.5, 1), (-0.2, 3)]
    assert card.team_total_war == 2.8
    assert [(p.war_bat, p.war_pitch) for p in card.roster] == [
        (1.5, None),
        (-0.5, 2.0),
        (None, -0.2),
    ]
    assert [(p.runs_off, p.runs_def, p.avg) for p in card.roster] == [
        (10.0, -4.0, 0.3),
        (3.0, 1.0, None),
        (None, None, None),
    ]
    padres_db.execute("UPDATE hist.bwar_player_seasons SET war = NULL WHERE bref_id = 'a'")
    with pytest.raises(ExportError):
        export_archive(padres_db, 1989, tmp_path)
    assert (tmp_path / "padres-1989.json").read_text() == card.model_dump_json(indent=1)
