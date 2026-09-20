# Data model

Sources, what each one is allowed to claim, and the DuckDB schema behind it.

## Sources and coverage windows

Four sources form the corpus. Each is used for what it alone can support, with
cross-validation across overlapping windows.

| Source | Window | What it anchors |
|---|---|---|
| MLB Stats API | 2010 to present | Schedule, box scores, game logs, season stats, leaderboards. The official live spine. |
| Baseball Reference bWAR | 1871 to present | Historical WAR. The only source that earns "all-time" (155 seasons). |
| Baseball Savant / Statcast | 2015 to present | Percentile ranks, expected stats (xwOBA, xBA, xSLG), sprint speed, exit velocity, barrel rate. The granular physics layer. |
| Retrosheet transactions | 1880 to 2009 | Pre-API trade and transaction history, bridging back 130 years. |

## The window binds the claim

A claim is only as old as the source under it. Every superlative carries the
window that supports it:

- `since 2015` for anything Statcast-derived, full stop.
- `since 2010` for MLB API game logs.
- `since 1990` for franchise game results.
- `since 1871` only where bWAR confirms it.

"First Padre ever" requires bWAR-backed verification. The scope guard blocks
promotion across tiers, so the phrasing has to fit the window rather than the
window being stretched to fit the phrasing.

## Cross-validation

Season stats from the MLB API are validated against Statcast aggregates for the
same player-season. Disagreements surface as warnings before any candidate
reaches a draft. The renderer and the caption share one payload, so the same
number appears identically in `facts_json` and on the card by construction
rather than by checking.

## Coverage preflight

`storage/coverage.py` audits four properties per domain: season span,
granularity, freshness, and player coverage. `can_support()` gates analysis on
the result.

The rule it enforces: an empty result has two possible causes, missing data and
a genuine absence of findings, and they call for opposite responses. The
preflight makes the engine name which one it hit instead of reporting silence.

Run `pad coverage` before promising a stat exists for a date range.

## Schema

DuckDB, version 18, defined in `storage/schemas.py`. The version is bumped
whenever DDL changes. 31 tables, grouped by what they hold.

**Ingested baseball data**

| Table | Holds |
|---|---|
| `player_season_stats` | season batting and pitching lines |
| `player_game_logs` | per-game lines |
| `game_schedule`, `game_box` | schedule and box scores |
| `mlb_leaders` | league leaderboards |
| `statcast_batter_percentile_ranks` | percentile ranks |
| `statcast_batting_expected` | expected stats, 12 seasons |
| `statcast_batter_exitvelo_barrels` | exit velocity and barrel rate |
| `statcast_sprint_speed` | sprint speed |
| `statcast_batted_balls` | batted-ball events |
| `statcast_pitches`, `statcast_batter_pitches` | pitch-level events |
| `live_pitches` | in-game GUMBO pitch feed |

**Engine state**

| Table | Holds |
|---|---|
| `stat_candidates` | emitted candidates with `facts_json` |
| `board_cards`, `board_leads` | the Board: cards and scout leads |
| `tweet_drafts` | drafts through the verification pipeline |
| `study_dossiers` | frozen decomposition dossiers |
| `hypothesis_queue`, `hypothesis_log` | model-proposed metric specs and the explored-space ledger |
| `discovery_ledger` | every charged test in charge order, so season wealth replays from this table |
| `review_verdicts` | referee verdicts per lens |
| `predictions` | falsifiable calls and their grades |
| `post_metrics` | engagement by angle |
| `learned_priors`, `learning_runs` | Beta-Bernoulli editorial priors |
| `corrections` | published corrections |
| `ingest_runs` | ingest provenance |
| `studio_jobs` | named background jobs |
| `schema_version` | migration bookkeeping |

**Provenance.** Ingested tables carry `ingested_at`, and `ingest_runs` records
what ran and against which source. A detector records which source and season
window produced each fact, so a claim can be rejected when its source cannot
cover the stated scope.

## Fresh data wins automatically

`resolve_table()` (`detect/sql.py:33`) prefers `main.{table}` from a fresh
ingest over the historical attach. Running `pad ingest statcast` upgrades every
Statcast detector without a code change.

The 40-man roster (`team_rosters`) is the authoritative membership source, and
`available_roster_ids()` filters on status so players who are injured or out for
the season never reach a card.

## Configuration

The metric registry and interest weights are externalized so the tuned values
can stay private while the engine stays public.

| Public example | Private override | Loader |
|---|---|---|
| `examples/metrics.example.toml` | `private/metrics.toml` | `detect/registry.py:173` |
| `examples/interest_weights.example.toml` | `private/interest_weights.toml` | `detect/scoring.py:10` |

Each loader prefers the private file and falls back to the example with a
warning. New stats are registry rows, not new Python, unless the shape is
genuinely new.

`examples/anchors.example.toml` is a documented template with no loader. The
named-anchor resolver in `detect/conjunction.py` reads anchors from the database
instead, so that file is currently inert.

## Known gaps

- Statcast granular tables are thinner than the season aggregates imply, which
  blocks trend and inflection stories that look supportable from a leaderboard.
- No park adjustment exists. The luck lenses disclose their park share without
  recomputing the verdict ([ADR-016](../DECISIONS.md)).
- No manager data, and `game_box` / `game_schedule` coverage is incomplete, so
  team-level run differential and Pythagorean records are out of reach.
  Standings are the only team-level truth currently available.
