"""Matched made-up seasons in which the Padres offense changes for one known reason.

Every world runs through the engine's own tables and entry points. The generator is for
development: passing it is not evidence, because the code was written with it in view.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import duckdb
import numpy as np

SEASON = 2031
PADRES = 135
VALUES = {"single": 0.88, "double": 1.25, "triple": 1.58, "home_run": 2.03}
WALK, HBP = 0.69, 0.72
ROSTER, ROUNDS, CUT_ROUND = 13, 54, 27
_HIT_MIX = np.array([0.75, 0.22, 0.03])  # single, double, triple among hits in the park
_HIT_VALUE = float(_HIT_MIX @ [VALUES["single"], VALUES["double"], VALUES["triple"]])

# The ingest makes these on first load, so an initialized store does not hold them yet.
_INGEST_TABLES = """
CREATE TABLE IF NOT EXISTS player_season_batting (player_id INTEGER, player_name VARCHAR,
  season INTEGER, team_id INTEGER, pa INTEGER, ab INTEGER, obp VARCHAR, slg VARCHAR,
  PRIMARY KEY (player_id, season, team_id));
CREATE TABLE IF NOT EXISTS player_game_batting (player_id INTEGER, player_name VARCHAR,
  season INTEGER, game_date DATE, game_pk INTEGER, ab INTEGER, hits INTEGER, bb INTEGER,
  hbp INTEGER, PRIMARY KEY (player_id, game_date, game_pk));
CREATE TABLE IF NOT EXISTS team_rosters (team_id INTEGER, season INTEGER, roster_type VARCHAR,
  player_id INTEGER, player_name VARCHAR, status VARCHAR);
"""

KINDS = (
    "null", "skill", "new_hitters", "opponent", "park", "exposed_hitter", "results",
    "sequencing", "definition", "opposed", "twin_skill", "twin_soft_pitching",
)  # fmt: skip


@dataclass(frozen=True)
class Truth:
    """What was planted. ``players`` maps a hitter to the change in his own contact value."""

    kind: str
    last_before: date
    players: dict[int, float]


def _schedule(rng: np.random.Generator, kind: str, teams: np.ndarray) -> list[tuple]:
    """Series as (round, home, away); easy or friendly opponents fall after the cut on purpose."""
    late, out = set(teams[16:]), []
    steered = kind in ("opponent", "park", "opposed")
    for rnd in range(ROUNDS):
        order = rng.permutation(teams)
        if steered:
            want_late = (rnd >= CUT_ROUND) != (kind == "opposed")
            pool = [t for t in order if t != PADRES and (t in late) == want_late]
            i, j = int(np.flatnonzero(order == PADRES)[0]), int(np.flatnonzero(order == pool[0])[0])
            mate = i ^ 1
            order[mate], order[j] = order[j], order[mate]
        for a, b in order.reshape(-1, 2):
            if kind == "park" and PADRES in (a, b) and rnd >= CUT_ROUND and rng.random() < 0.6:
                a, b = (b, a) if a == PADRES else (a, b)
            out.append((rnd, int(a), int(b)))
    return out


def build_world(
    conn: duckdb.DuckDBPyConnection, kind: str, seed: int, *, bat_speed: bool = False
) -> Truth:
    """Fill an initialized store with one season and return what was planted in it.

    Args:
        conn: Connection to a store with the engine's schema and no rows.
        kind: One of :data:`KINDS`.
        seed: Generator seed. The two ``twin`` kinds give identical rows for one seed.
        bat_speed: Store bat speed, which rises only where the hitter himself changed.
    """
    conn.execute(_INGEST_TABLES)
    rng = np.random.default_rng(seed)
    teams = np.concatenate([[PADRES], np.arange(200, 229)])
    index = {int(t): i for i, t in enumerate(teams)}
    series = _schedule(rng, kind, teams)
    day0, starts, d = date(SEASON, 3, 28), [], 0
    for r in range(ROUNDS):
        starts.append(d)
        d += 3 + (r % 2)
    games = [(r, h, a, day0 + timedelta(starts[r] + g)) for r, h, a in series for g in range(3)]
    n = len(games)
    late = np.array([g[0] >= CUT_ROUND for g in games])
    home = np.array([index[g[1]] for g in games])
    away = np.array([index[g[2]] for g in games])
    days = np.array([(g[3] - date(1970, 1, 1)).days for g in games])
    last_before = max(g[3] for g in games if g[0] < CUT_ROUND)

    # Talent: strikeout and walk rates and mean expected value on contact.
    k = rng.normal(0.222, 0.035, (30, ROSTER)).clip(0.10, 0.36)
    bb = rng.normal(0.085, 0.018, (30, ROSTER)).clip(0.03, 0.16)
    q = rng.normal(0.365, 0.030, (30, ROSTER)).clip(0.27, 0.50)
    pitching = rng.normal(0, 0.012, 30)
    park = rng.normal(0, 0.012, 30)
    group = np.arange(30) >= 16
    if kind == "opponent":
        pitching = np.where(group, 0.035, -0.035) + rng.normal(0, 0.005, 30)
    if kind == "park":
        park = np.where(group, 0.055, -0.045) + rng.normal(0, 0.005, 30)
    if kind == "exposed_hitter":
        pitching = np.where(group, 0.035, -0.035) + rng.normal(0, 0.005, 30)
    if kind == "opposed":
        pitching = np.where(group, 0.0105, -0.0105) + rng.normal(0, 0.003, 30)
    park[0] = 0.0
    lift = np.zeros(ROSTER)
    if kind in ("skill", "twin_skill", "twin_soft_pitching"):
        lift[:6] = 0.075
    if kind == "opposed":
        lift[0] = 0.20
    if kind == "new_hitters":
        q[0, 9:] = 0.47
        q[0, 5:9] = 0.31

    # Who plays: the first nine are regulars, the rest fill in.
    weight = np.where(np.arange(ROSTER) < 9, 6.0, 1.0)
    lineup = np.empty((n, 2, 9), dtype=int)
    for g in range(n):
        for s, t in enumerate((away[g], home[g])):
            w = weight.copy()
            if t == 0 and kind == "new_hitters":
                w[9:] = 40.0 if late[g] else 0.0
                w[5:9] = 0.0001 if late[g] else 6.0
            if t == 0 and kind == "exposed_hitter":
                soft = group[home[g] if s == 0 else away[g]]
                w[0] = 1e4 if soft == late[g] else 0.0
            pick = rng.choice(ROSTER, 9, replace=False, p=w / w.sum()) if w[9:].any() else (
                rng.permutation(9))  # fmt: skip
            lineup[g, s] = pick

    rows: list[np.ndarray] = []
    slot, runs, ab_no = np.zeros((n, 2), int), np.zeros((n, 2), int), np.zeros(n, int)
    for _inning in range(9):
        for s in range(2):
            bat, field = (away, home) if s == 0 else (home, away)
            outs, base = np.zeros(n, int), np.zeros((n, 3), bool)
            live = np.arange(n)
            while len(live):
                t = bat[live]
                p = lineup[live, s, slot[live, s] % 9]
                slot[live, s] += 1
                ab_no[live] += 1
                pad = (t == 0) & late[live]
                mean = q[t, p] + pitching[field[live]] + park[home[live]] + pad * lift[p]
                u, m = rng.random(len(live)), len(live)
                kk, ww = k[t, p], bb[t, p]
                res = np.select([u < kk, u < kk + ww, u < kk + ww + 0.011], [0, 1, 2], 3)
                x = np.minimum(rng.gamma(1.2, mean / 1.2), 1.9)
                hr = (x / 2) ** 2
                hit = (x - VALUES["home_run"] * hr) / _HIT_VALUE
                if kind == "results":
                    hit = np.where(pad, hit * 1.26, hit)
                v = rng.random(m)
                kind_of_hit = rng.choice(3, m, p=_HIT_MIX)
                ev = np.where(v < hr, 4, np.where(v < hr + hit, 1 + kind_of_hit, 0))
                ev = np.where(res == 3, ev, -1)
                rows.append(np.column_stack(
                    [live, t, p, ab_no[live], res, ev, np.where(res == 3, x, 0.0)]))  # fmt: skip
                # Runners: a walk forces; an extra base is taken at random.
                b = base[live]
                walk = (res == 1) | (res == 2)
                full = b.all(1)
                scored = (walk & full).astype(int)
                nb = b.copy()
                nb[walk, 2] = b[walk, 2] | (b[walk, 0] & b[walk, 1])
                nb[walk, 1] = b[walk, 1] | b[walk, 0]
                nb[walk, 0] = True
                extra = rng.random(m) < np.where(pad & (kind == "sequencing"), 1.0, 0.35)
                one = ev == 1
                scored += one * (b[:, 2].astype(int) + (b[:, 1] & extra))
                nb[one] = np.column_stack(
                    [np.ones(m, bool), b[:, 0] & ~extra, (b[:, 1] & ~extra) | (b[:, 0] & extra)]
                )[one]
                two = ev == 2
                scored += two * (b[:, 2].astype(int) + b[:, 1] + (b[:, 0] & extra))
                nb[two] = np.column_stack([np.zeros(m, bool), np.ones(m, bool), b[:, 0] & ~extra])[
                    two
                ]
                big = ev >= 3
                scored += big * b.sum(1) + (ev == 4)
                nb[ev == 3] = [False, False, True]
                nb[ev == 4] = False
                out = (res == 0) | (ev == 0)
                outs[live] += out
                fly = (ev == 0) & (outs[live] < 3) & b[:, 2]
                sac = fly & (rng.random(m) < np.where(pad & (kind == "sequencing"), 1.0, 0.2))
                scored += sac
                nb[sac, 2] = False
                base[live] = nb
                runs[live, s] += scored
                live = live[outs[live] < 3]

    a = np.concatenate(rows)
    g, t, p, ab = (a[:, i].astype(int) for i in range(4))
    res, ev, x = a[:, 4].astype(int), a[:, 5].astype(int), a[:, 6]
    pid = 1000 * (t + 1) + p
    pk = 1 + rng.permutation(n)
    stored = x.copy()
    if kind == "definition":
        # The model revision moves value from the league to parks where the Padres play.
        moved = late[g] & (res == 3)
        ours = moved & ((home[g] == 0) | (away[g] == 0))
        stored[ours] += 0.05
        stored[moved & ~ours] -= 0.05 * ours.sum() / (moved & ~ours).sum()
    swing = rng.normal(71.5, 4.0, len(a)) + rng.normal(0, 1.5, 30 * ROSTER)[t * ROSTER + p]
    changed = kind in ("skill", "twin_skill", "opposed")
    swing += np.where((t == 0) & late[g] & changed, 20.0 * lift[p], 0.0)

    name = np.array(["field_out", *VALUES])
    contact, struck = res == 3, res == 0
    est = np.select([res == 1, res == 2, contact], [WALK, HBP, stored], 0.0)
    desc = np.array(["swinging_strike", "ball", "hit_by_pitch", "hit_into_play"])[res]
    typ = np.array(["S", "B", "B", "X"])[res]
    pitch = {"pid": pid, "day": days[g], "pk": pk[g], "ab": ab}
    last = pitch | {
        "no": np.where(struck, 3, 1), "descr": desc, "typ": typ, "est": est,
        "speed": np.where(contact & bat_speed, swing, np.nan),
    }  # fmt: skip
    strikes = {key: np.repeat(v[struck], 2) for key, v in pitch.items()} | {
        "no": np.tile([1, 2], int(struck.sum()))
    }
    day = "DATE '1970-01-01' + day::INTEGER"
    conn.register("w_last", last)
    conn.register("w_strikes", strikes)
    conn.execute(
        f"""INSERT INTO statcast_batter_pitches (batter_id, batter_name, season, game_type,
          game_date, game_pk, at_bat_number, pitch_number, description, type, estimated_woba,
          bat_speed)
        SELECT pid, 'Hitter ' || pid, {SEASON}, 'R', {day}, pk, ab, no, descr, typ, est,
          CASE WHEN isnan(speed) THEN NULL ELSE speed END FROM w_last
        UNION ALL SELECT pid, 'Hitter ' || pid, {SEASON}, 'R', {day}, pk, ab, no,
          'called_strike', 'S', NULL, NULL FROM w_strikes"""
    )
    balls = {key: v[contact] for key, v in pitch.items()} | {
        "ev": name[ev[contact]], "est": stored[contact], "ls": 78 + 20 * np.sqrt(x[contact]),
        "la": 4 + 16 * np.sqrt(x[contact]),
    }  # fmt: skip
    conn.register("w_balls", balls)
    conn.execute(
        f"""INSERT INTO statcast_batted_balls (player_id, player_name, season, game_type,
          game_date, game_pk, at_bat_number, pitch_number, events, estimated_woba, launch_speed,
          launch_angle)
        SELECT pid, 'Hitter ' || pid, {SEASON}, 'R', {day}, pk, ab, 1,
          ev, est, ls, la
        FROM w_balls"""
    )
    sched = {
        "pk": pk, "day": days, "h": teams[home], "a": teams[away],
        "hs": runs[:, 1], "vs": runs[:, 0],
    }  # fmt: skip
    conn.register("w_sched", sched)
    conn.execute(
        f"""INSERT INTO game_schedule (game_pk, season, game_date, game_type, status,
          home_team_id, away_team_id, home_team_abbr, away_team_abbr, venue_id, venue_name,
          home_score, away_score)
        SELECT pk, {SEASON}, {day}, 'R', 'Final', h, a, 'T' || h, 'T' || a, h,
          'Park ' || h, hs, vs FROM w_sched"""
    )
    conn.execute(
        """CREATE TEMP TABLE w_pa AS SELECT p.batter_id AS pid, p.game_pk AS pk,
          p.game_date AS day, p.description AS d, b.events AS e, p.estimated_woba AS x
        FROM statcast_batter_pitches p LEFT JOIN statcast_batted_balls b
          ON b.game_pk = p.game_pk AND b.at_bat_number = p.at_bat_number
        WHERE p.estimated_woba IS NOT NULL"""
    )
    team_of = "CASE WHEN pid < 2000 THEN 135 ELSE 199 + pid // 1000 - 1 END"
    val = " ".join(f"WHEN '{e}' THEN {v}" for e, v in VALUES.items())
    woba = (
        f"CASE WHEN d = 'ball' THEN {WALK} WHEN d = 'hit_by_pitch' THEN {HBP} "
        f"WHEN e IS NULL THEN 0 ELSE CASE e {val} ELSE 0 END END"
    )
    conn.execute(
        f"""INSERT INTO player_season_batting (player_id, player_name, season, team_id, pa)
        SELECT pid, 'Hitter ' || pid, {SEASON}, {team_of}, count(*) FROM w_pa GROUP BY pid"""
    )
    conn.execute(
        f"""INSERT INTO statcast_batting_expected (player_id, player_name, year, pa, bip, woba,
          est_woba) SELECT pid, 'Hitter ' || pid, {SEASON}, count(*), count(e), avg({woba}),
          avg(x) FROM w_pa GROUP BY pid"""
    )
    conn.execute(
        f"""INSERT INTO statcast_batter_exitvelo_barrels (player_id, player_name, year, attempts,
          avg_hit_speed) SELECT player_id, player_name, {SEASON}, count(*), avg(launch_speed)
          FROM statcast_batted_balls GROUP BY 1, 2"""
    )
    conn.execute(
        f"""INSERT INTO player_game_batting (player_id, player_name, season, game_date, game_pk,
          ab, hits, bb, hbp)
        SELECT pid, 'Hitter ' || pid, {SEASON}, day, pk,
          count(*) FILTER (WHERE d NOT IN ('ball', 'hit_by_pitch')),
          count(*) FILTER (WHERE e IS NOT NULL AND e <> 'field_out'),
          count(*) FILTER (WHERE d = 'ball'), count(*) FILTER (WHERE d = 'hit_by_pitch')
        FROM w_pa WHERE pid < 2000 GROUP BY pid, day, pk"""
    )
    conn.execute(
        f"""INSERT INTO team_rosters (team_id, season, roster_type, player_id, player_name, status)
        SELECT DISTINCT {PADRES}, {SEASON}, 'active', pid, 'Hitter ' || pid, 'Active'
        FROM w_pa WHERE pid < 2000"""
    )
    conn.execute("DROP TABLE w_pa")
    for view in ("w_last", "w_strikes", "w_balls", "w_sched"):
        conn.unregister(view)
    moved_players = {1000 + i: float(v) for i, v in enumerate(lift) if v and changed}
    return Truth(kind, last_before, moved_players)
