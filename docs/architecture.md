# Architecture

How a number becomes a post, and which module owns each step.
See [README](../README.md) for why the shape is what it is.

## Module map

```
src/padres_analytics/
  app/         FastAPI Studio + Board backend (6 files, 2,313 lines)
               prompts.py   prompt assembly, the handoff to a human
               results.py   paste-back door into the deterministic gates
               jobs.py      named background jobs (sync, discovery)
  detect/      detectors, scan engine, scout, story, discovery (43 files, 14,790 lines)
               base.py      detector protocol, registry, emit(), subject gate
               registry.py  loads the TOML metric registry
               lenses.py    extremeness, rank, pace, milestone_proximity
               scanner.py   registry to lenses to FDR to top-K candidates
               investing.py season-long alpha-wealth budget
               interest.py  surprisal minus search, in bits
  ingest/      MLB API, Baseball Savant, live GUMBO poller (8 files, 3,153 lines)
  render/      Playwright PNG renderer, templates, D3 bundle (8 files, 2,004 lines)
  storage/     DuckDB schema v24, coverage preflight, connections (4 files, 998 lines)
  review/      the referee, five adversarial lenses (6 files, 883 lines)
  study/       frozen decomposition dossiers (5 files, 935 lines)
  learn/       Beta-Bernoulli editorial priors (5 files, 726 lines)
  longform/    article scaffolding and rendering (5 files, 669 lines)
  tweets/      draft pipeline, digit audit, scope guard (7 files, 1,107 lines)
  board.py     the Board: store and API where candidates and leads land
  live*.py     in-game path: GUMBO reads, moments, ask intents, pitcher card
studio/        React 18 + TypeScript + Vite SPA (16 files, 1,615 lines)
tests/         pytest suite (113 files, 19,352 lines, 1,151 tests)
examples/      public metric registry and anchor bank; private/ overrides
```

## Detectors

38 detectors register at import time through `detect/base.py`. Each wraps
deterministic SQL, validates provenance, and emits a `StatCandidate`. The
`scan` entry is the generic engine, driven by the TOML metric registry rather
than by per-stat Python.

| Detector | Module | Fires on |
|---|---|---|
| `scan` | scanner | any registry metric clearing its lenses and gates |
| `leaderboard` | leaderboards | a Padre on a current-season MLB leaderboard |
| `on_this_day` | historical | franchise history matching today's calendar date |
| `career_chase` | gems | an active Padre closing on a franchise hitting record |
| `pitcher_career_chase` | gems | the same, for pitching |
| `career_conjunction` | gems | a rare career club defined by two conditions at once |
| `milestone_club` | gems | "Nth Padre ever to reach" a round milestone |
| `milestone_watch` | milestones | an active Padre closing on a franchise all-time WAR rank |
| `franchise_war_rank` | milestones | an active Padre inside the franchise all-time WAR top N |
| `first_since` | first_since | a season WAR crossing a historically rare threshold |
| `hit_streak` | gems | an active hit streak in current-season game logs |
| `cold_streak` | struggles | an active hitless skid for a regular |
| `weakness` | struggles | a bottom-percentile tool for a regular, league-relative |
| `statcast_profile` | statcast | a notable Padre hitter with enough non-null percentiles |
| `barrel_rate` | statcast | a Padre in the MLB top 10 for barrel rate |
| `sprint_speed` | statcast | a Padre in the MLB top 10 for sprint speed |
| `power_cluster` | statcast | league-wide exit velo against barrel rate, Padres highlighted |
| `nl_west_race` | standings | the NL West standings, Padres highlighted |
| `farm_performance` | prospects | top farm-system hitters by OPS |
| `dollar_per_war` | crossjoin | San Diego payroll efficiency against MLB |
| `trade_war_balance` | crossjoin | net WAR returned by trades through 2021, per GM era, split into playing time and play |
| `deadline_history` | trades | July deadline acquisition activity by year |
| `hypothesis` | detector | the queue of model-proposed hypotheses, run through the scan engine's gates |
| `age_ghost` | ghosts | a current Padre's franchise bWAR through his age, against the Padres before him |
| `batting_order_second` | batting_order | starts in the second batting slot before and after a cutoff |
| `rotation_starts` | rotation_starts | starts, innings per start and rest, before and after a cutoff |
| `left_field_platoon` | left_field | the shape of the left-field platoon from stored lineups |
| `one_run_history` | drought | this season's one-run record against every complete Padres season since 1990 |
| `percentile_outcome_gap` | percentile_gap | hard-hit-rate percentile against home-run-rate rank, where they disagree |
| `weak_contact_hits` | weak_contact | a Padre whose hits on weak contact stand out against similar workloads |
| `fastball_velo_change` | pitching_change | a pitcher's latest stretch of at least five outings against his earlier fastball velocity |
| `pitch_mix_change` | pitching_change | the pitch whose usage moved most over a pitcher's latest stretch of at least five outings |
| `new_pitch` | pitching_change | a pitch type absent from earlier outings that shows up in the latest stretch of at least five |
| `nl_west_history` | standings | the Padres' NL West rank on every game date |
| `season_review` | offseason | the finished season: record, rank among the 30 clubs, best year since |
| `dodgers_gap` | offseason | how far behind Los Angeles the Padres finished |
| `offseason_acquisitions` | offseason | additions since November 1 against the club's recent winters |
| `franchise_history` | offseason | the finished season against every full Padres season in the standings window |

`pad detect list` shows candidates on the board, not this roster.

## Two bugs worth reading the code for

### Candidate identity was a function of the calendar

`make_candidate_id` hashed the entire payload. Two fields in it move every day:
`as_of`, and a subtitle derived from `as_of` ("Career WAR as a Padre, through
2026-07-19"). An unchanged baseball fact therefore minted a new id on every
run. Tatis sat 0.1 WAR from third all-time for five weeks and reached the board
twice with byte-identical facts.

Two unstable sorts compounded it. Leaderboard queries ordered by value alone,
and Adrian Gonzalez and Ryan Klesko are tied at 176 franchise doubles, so their
row order flipped between runs and changed the hash. `on_this_day` had the same
problem with three players from a single 2018 trade sharing a date.

`_VOLATILE_RENDER_FIELDS = ("as_of", "subtitle")` now drops those from the hash.
`metric_year` deliberately stays, because a 2025 mark and a 2026 mark are
different claims. With deterministic tiebreakers added, back-to-back runs went
from 25 new candidates to 0. (`detect/candidates.py`, commit `f6747c0`)

### A missing team filter claimed Aaron Judge for the Padres

A franchise leaderboard query without a team predicate produced "Aaron Judge is
the Padres' all-time home run leader (302 HR)". The query was fixed, but the
class of bug is a one-line omission that produces a confident, well-formatted,
completely false card.

`_check_subject` in `detect/base.py` is the structural answer. Any candidate
whose `claim_scope` is franchise-level is checked against the set of players
with a San Diego season, and raises `SubjectNotAPadreError` if the subject is
identifiable and absent. Three details matter:

- It gates on franchise history (~1,199 players), not the 40-man, so a Nate
  Colbert claim still passes.
- It falls back to name matching when facts carry no id, because `career_chase`
  writes only `player_name`, and that is the detector that produced the bug.
- An empty franchise set skips the check rather than failing every candidate,
  since a missing source table must not look like universal fraud.

Twelve false candidates already on the board were marked rejected. Covered by
`tests/test_gems.py`.

## Pipeline

```
pad ingest      MLB Stats API, Baseball Savant, Retrosheet -> padres.db
pad coverage    audit span, granularity, freshness, player coverage
pad detect run  38 detectors -> stat_candidates
pad scan run    TOML registry -> lenses -> FDR -> alpha budget -> top-K
pad scout       broad ranked leads, explicitly not stories
pad study run   decompose one finding into a frozen dossier
pad story       compose the strongest defensible infographic
pad render      Jinja2 + D3 v7 -> Playwright -> PNG
pad draft ingest  validate -> digit audit -> scope guard -> verify
pad review      the referee, five adversarial lenses (drafts and story cards)
pad queue       pending and verified drafts
pad draft approve / pad post --live
```

`pad daily` chains grade, discover, verify, render, caption, log, and queue to
the Board, stopping at the human gate. Only detectors in `NOISE_TESTED` can queue
a story card, and that list is empty until one passes (ADR-018).

## Cards

All cards render to PNG through Playwright with Jinja2 templates and D3 v7.
Design is [xFriars brand v3](../src/padres_analytics/render/tokens.py),
editorial-light: warm paper canvas, near-black ink carrying hierarchy, gold
demoted to a single hairline accent, no glows.

| Family | Command | What it shows |
|---|---|---|
| Table | `pad render` | leaderboard or franchise results, Padre row highlighted |
| Bar | `pad render` | D3 horizontal bars with hairline rules; powers `statcast_profile` |
| Story | `pad story` | hero hook, percentile panels, narrative separating skill from luck |
| Spray | `pad spray`, `pad hr-spray` | batted-ball landing spots and true distance |
| Zone | `pad zone`, `pad hotcold` | pitch-location density, xwOBA on contact by zone |
| Arsenal | `pad arsenal` | pitch movement |
| Release | `pad release` | release point and arm slot |
| Form | `pad rolling` | rolling xwOBA |
| Decision | `pad swingtake` | swing and take run value |
| Bat tracking | `pad batspeed` | bat-speed distribution |
| Launch | `pad launch` | launch angle against exit velocity |
| Live pitcher | `pad live card` | CSW% hero, whiff-colored mix, velo trend |

Every card embeds the real logo asset through `xfriars_logo_uri()` and raises if
it is missing.

## Live path

`pad live` reads the MLB GUMBO feed for pitch-level in-game analysis,
unofficial and read-only. `live_moments.py` gates and ranks moments so only
ones clearing a significance threshold surface a card.

| Command | What it does |
|---|---|
| `pad live now` | current pitch-level read of the active game |
| `pad live watch` | stream updates as they land |
| `pad live serve` | poller daemon |
| `pad live ask` | plain-language question about game state |
| `pad live card` | analytical live pitcher card |

## Design principles

- **One payload, two outputs.** The same `facts_json` drives the caption and
  the PNG, so text and image cannot diverge.
- **Fail visibly.** A detector with stale or incomplete inputs emits nothing and
  logs why. "Completed" only means nothing was quietly skipped.
- **Coverage-bounded superlatives.** Only bWAR (1871 onward) earns "all-time".
- **The engine chooses scope; the writer cannot upgrade it.**
- **Padres-anchored, league-aware.** The Padre is the protagonist, the table is
  league-wide. Padres-only context starves.
- **Fresh data, automatically.** `resolve_table()` (`detect/sql.py:33`) prefers
  `main.{table}` over the historical attach, so `pad ingest statcast` upgrades
  every Statcast detector without a code change.
