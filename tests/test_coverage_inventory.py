from __future__ import annotations

import duckdb
import pytest

from padres_analytics.study.coverage_inventory import inventory


def test_inventory_reports_span_seasons_duplicates_and_nulls():
    c = duckdb.connect()
    c.execute("CREATE TABLE t (id INT, d DATE, club INT)")
    c.execute(
        "INSERT INTO t VALUES (1,'2025-04-01',1),(1,'2025-04-01',1),(2,'2026-04-02',2),(3,NULL,2)"
    )
    out = inventory(c, "t", "d", ["id", "d"], "club")
    assert out["rows"] == 4 and out["earliest"] == "2025-04-01" and out["latest"] == "2026-04-02"
    assert out["seasons"] == [2025, 2026] and out["distinct_days"] == 2
    assert out["duplicate_key_rows"] == 1 and out["null_dates"] == 1 and out["clubs"] == 2
    with pytest.raises(ValueError):
        inventory(c, "t; DROP TABLE t", "d", ["id"])
    c.execute("CREATE TABLE e (id INT, d DATE)")
    assert inventory(c, "e", "d", ["id"])["rows"] == 0
