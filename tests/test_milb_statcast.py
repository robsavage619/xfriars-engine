from __future__ import annotations

from datetime import date

import duckdb
import pytest

from padres_analytics.ingest import milb_statcast as ms

DAY = date(2025, 6, 17)
CSV = (
    "game_pk,game_date,at_bat_number,pitch_number,launch_speed\n"
    "1,2025-06-17,1,1,\n"
    "1,2025-06-17,1,2,101.3\n"
)


def test_load_resume_and_refuse() -> None:
    conn = duckdb.connect()
    ms.create_tables(conn)
    conn.execute("INSERT INTO games VALUES (1, ?, 11, 'Triple-A', 'PCL')", [DAY])

    ms.load_season(conn, 2025, fetch=lambda _: CSV, delay_seconds=0)
    ms.load_season(conn, 2025, fetch=lambda _: pytest.fail("refetched"), delay_seconds=0)
    assert conn.execute("SELECT count(*) FROM pitches").fetchone() == (2,)

    with pytest.raises(ValueError, match="cut off"):
        ms.count_rows(CSV + "1,2025-06-17,2\n", DAY)
    row = "1,2025-06-17,1,1,\n"
    with pytest.raises(ValueError, match="cap"):
        ms.count_rows(CSV + row * ms.ROW_CAP, DAY)
    with pytest.raises(ValueError, match="columns"):
        ms.count_rows("<html>busy</html>", DAY)
