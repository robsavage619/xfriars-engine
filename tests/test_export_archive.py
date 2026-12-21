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
    padres_db: duckdb.DuckDBPyConnection, tmp_path: Path
) -> None:
    """Preserve ties, negative values and the original export on incomplete data."""
    padres_db.execute("CREATE SCHEMA hist")
    padres_db.execute("""
        CREATE TABLE hist.bwar_player_seasons AS SELECT * FROM (VALUES
            ('a', 'A', 1989, 'SDP', 2.0, 1, 10.0, -4.0),
            ('a', 'A', 1989, 'SDP', -0.5, 1, NULL, NULL),
            ('b', 'B', 1989, 'SDP', 1.5, 2, 3.0, 1.0), ('c', 'C', 1989, 'SDP', -0.2, 3, NULL, NULL),
            ('d', 'D', 1989, 'SF', 4.0, 4, 1.0, 1.0), ('a', 'A', 1990, 'SDP', 3.0, 1, 1.0, 1.0)
        ) AS t(bref_id, name_common, year_id, team_id, war, mlb_id, runs_above_avg_off,
               runs_above_avg_def)
    """)
    padres_db.execute("DROP TABLE IF EXISTS main.player_season_batting")
    padres_db.execute(
        "CREATE TABLE main.player_season_batting AS SELECT 1 AS player_id, 1989 AS season, "
        "135 AS team_id, '.300' AS avg"
    )
    card = export_archive(padres_db, 1989, tmp_path)
    assert [(p.war, p.rank) for p in card.roster] == [(1.5, 1), (1.5, 1), (-0.2, 3)]
    assert card.team_total_war == 2.8
    assert [(p.runs_off, p.runs_def, p.avg) for p in card.roster] == [
        (10.0, -4.0, 0.3),
        (3.0, 1.0, None),
        (None, None, None),
    ]
    padres_db.execute("UPDATE hist.bwar_player_seasons SET war = NULL WHERE bref_id = 'a'")
    with pytest.raises(ExportError):
        export_archive(padres_db, 1989, tmp_path)
    assert (tmp_path / "padres-1989.json").read_text() == card.model_dump_json(indent=1)
