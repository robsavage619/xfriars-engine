# Minor-league feed

## Why

Step D3 of the [plan](../../../docs/RESEARCH_LAB_PLAN.md). The charter's "Who could the Padres call up tonight?" and development rows need every affiliated organization's hitting and pitching by day, with season-specific club and level membership, and a way to check promotions against transaction dates. Today the repo holds season totals for the Padres' own affiliates only (`milb_batting`), and the Trade Lab copy stops at season rows.

The charter warns that selecting by sport ID alone contaminates the data: the 2019 Triple-A sport includes 16 Mexican League clubs. The probe on 2026-12-14 confirmed it (46 teams, 30 affiliated), and that the Mexican clubs carry a parent organization ID of 11, which is the sport ID, not a club.

## What Changes

- Schema v37: `milb_clubs` (season-specific membership), `milb_hitting_days`, `milb_pitching_days` and `milb_loads`.
- `ingest/milb_daily.py`: `capture_clubs`, `load_range` (one request set per day, sport and group, paginated), `reconcile`, `check`, `moves`.
- `MlbStatsClient.milb_clubs(season)`, `milb_day_lines(group, sport_id, day)` and `milb_season_totals(group, sport_id, season)`.
- `pad lab load-milb --season N | --start --end | --days N`, `pad lab milb-check --season N`, and a daily iMac job loading the last three days.
- Provenance runs `lab/milb-load`, each with checks.

## Impact

One module, four tables, three client methods, two CLI verbs, one schedule. Regular season only (`gameType=R`). Playoff and exhibition games are out of scope. Rehab flags come from D4 episodes and are not copied into the lines.
