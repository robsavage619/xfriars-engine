from __future__ import annotations

import duckdb

from padres_analytics.study.ops import fingerprint


def test_a_zero_that_lost_its_sign_in_storage_is_the_same_data() -> None:
    conn = duckdb.connect()
    for table, zero in (("a", "-0.0"), ("b", "0.0")):
        conn.execute(f"CREATE TABLE {table} (x DOUBLE, y FLOAT, n VARCHAR)")
        conn.execute(f"INSERT INTO {table} VALUES ('{zero}', '{zero}', 'p'), (1.5, NULL, 'q')")
    assert fingerprint(conn, "a") == fingerprint(conn, "b")
    conn.execute("UPDATE b SET x = 0.1 WHERE n = 'p'")
    assert fingerprint(conn, "a") != fingerprint(conn, "b")
