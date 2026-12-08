# Gap plan

Written 2026-12-08, after an audit of the engine during the offseason. Each gap
lists the evidence that proves it and a check that fails today and passes when
the gap is closed. Sizes are estimates.

## What the audit found

The stored numbers are right for the day they were ingested. Fourteen of
fourteen Padres batting lines matched the MLB Stats API through July 18 to the
digit, and the stored 48-50 record matched too.

The database stops on July 18. The Padres finished 91-71. `pad coverage`
reports no problem, and `pad discover` still prints present-tense stories about
a 48-50 team. Every gate compares a card to the database. No gate compares the
database to the calendar.

A hand check of about ten July 18 calls against the rest of the season went
well. The team luck call preceded a 43-21 finish, Merrill went from a .612 OPS
to .941, and Rengifo from .529 to .796. One framing missed: the engine called
Tatis's contact decline real and he hit .975 afterwards. This is a hand check,
not a graded scorecard.

## Phase 1: make the engine true again

About half a day. Everything else depends on it.

| Gap | Evidence | Fix | Done when |
|---|---|---|---|
| Data ends July 18 | `max(game_date)` per table | Backfill July 19 to season end | Stored record is 91-71 and the fourteen hitter lines match the API full season |
| `pad sync` skips pitching, schedule, pitch events and league cohorts | `ingest/sync.py` lists six steps and none of those | Add the missing steps to `run_sync` | One sync leaves every table at the same latest date |
| Staleness is judged by season year only | `storage/coverage.py`, the STALE branch | Date-based STALE per domain | `pad coverage` reports STALE on a database that is months old |
| The engine reads the wall clock | 28 `date.today()` defaults, none anchored to `max(game_date)` | Refuse present-tense stories when data is older than a threshold | `pad discover` on stale data errors out |
| Season defaults to the current year | `cli.py`, the `season or _la_today().year` pattern | Default to the latest season with data | `pad sync` and `pad discover` work on January 1 |

## Phase 2: know who is a Padre

About half a day.

| Gap | Evidence | Fix | Done when |
|---|---|---|---|
| No transactions feed | No ingest command. 79 Padres moves since October 1 went unseen | `pad ingest transactions` into one table keyed on transaction id | The Duran trade is one row. The feed returns it four times, once per player |
| Roster is 13 players short and 17 over | Diff against the live 40-man | Roster refresh in sync | Stored roster equals the live 40-man |
| No pitching lines for other clubs | `player_season_pitching` is Padres only | League pitching ingest, at least for acquired players | Bieber, Abreu and Romero have 2026 rows |
| No contract terms | The MLB feed carries the move and no dollars | A hand-entered table for now | `dollar_per_war` can price a signing |

## Phase 3: close the loops that have never run

About a day.

| Gap | Evidence | Fix |
|---|---|---|
| Coverage gate is off the automated paths | `can_support` is called by `pad coverage --can` and one scanner check | Call it in `daily`, `discover` and `story` |
| Predictions were never logged | `predictions` has 0 rows | Log on every `daily`. Backfill the July 18 calls as the first graded set |
| Engagement was never recorded | `post_metrics` has 0 rows | Needs posts first, then a Studio form |
| Live posting is unbuilt | `tweets/post.py` raises on `--live` | Decide: build it, or keep copy and paste as the posting step |
| A changed number duplicates a card | Two Machado home run leader cards, 206 and 213 | Supersede on the same claim key |
| Scout ignores the candidate table | `detect/leads.py` never reads `stat_candidates` | Point scout at it |
| Copy is not humanized or fully audited | The paste-back path never runs the tell audit. Long-form and `daily` captions have no digit audit. The digit audit only checks that each number exists somewhere in the facts | Add the tell audit to draft ingest. Extend the digit audit to long-form and daily copy. Humanize first, audit second |
| Voice rules disagree | Five sources: `VOICE.md`, `VOICE_LONGFORM.md`, the prompt list in `app/prompts.py`, `_AI_TELLS` in `caption.py`, and the humanizer skill. `VOICE.md` says not to ask questions and the caption audit flags a post without one | Rule on each conflict, then keep one source with separate tweet and long-form sections |

## Phase 4: offseason and workflow

Sized as content needs it.

- Detectors speak in "recent stretch" and "live streak". Winter needs season
  review, acquisition and history lenses.
- The Studio has sync, discover and scout. Event ingest, posting and metrics
  still need a terminal.
- The README says there is no manager data and no park adjustment. Both exist
  now.
- The one rendered article dates from June 21 and is stale. The first piece on
  a new site should be new.
- Moving article links to a custom domain is one setting here plus a re-render.
  It also means moving the portfolio site that owns the domain.

## Phase 5: automation on the always-on machine

About half a day, after phases 1 and 2.

The Studio server opens the database read-write on every request, and DuckDB
allows one writer per file. So the server is the only writer, and scheduled
jobs call its API with `curl`. This is the pattern the health project already
uses.

| Piece | What it does | Done when |
|---|---|---|
| `pad serve` as a kept-alive service | The single writer | The Studio answers after a reboot |
| Sync job | In season, a full sync nightly after the last West Coast game. In the offseason, transactions and roster daily and the rest weekly. Calls `POST /api/actions/sync` | Every table's latest date is yesterday on a game day |
| Daily job | Grades due predictions, finds the story, renders and queues it. Needs a new API action | A card is on the Board each morning |
| Tunnel from the laptop | Forwards the Studio port | The Studio opens on the laptop with live data |
| Loud failure | A failed or stale run exits non-zero and shows in the coverage panel | One night without network produces a visible STALE |

Posting stays manual. The Studio front end has to be built on that machine,
because `studio/dist/` is not in git. CLI commands that touch the database run
there too. The laptop keeps a copied snapshot for development.

Not yet checked: whether that machine has the repo, `uv` and Chromium, and
whether it is set never to sleep.

## Phase 6: pitching lane and a per-game card

About two days, after phases 1 and 2.

The outlets that break through are built on pitching and on one repeatable
format. The engine is strongest on hitters and picks a different story each
day. `statcast_pitches` holds 14 pitchers, all Padres, with no spin, no
extension and no league population.

| Piece | What it is | Done when |
|---|---|---|
| 6a. Wider pitch data | Pitches for the whole staff, including new arrivals, plus a league sample for benchmarks | Every pitcher has a league percentile for velocity and whiff rate |
| 6b. Start summary card | One page per start: line, pitch mix, velocity against the pitcher's season, whiffs by pitch, location. Composed from `build_arsenal`, `build_zone` and `build_release` | A card renders for any 2026 Padres start and passes the digit audit |
| 6c. Per-game card | One fixed format after every final: score, turning point, one hitter note, one pitcher note | Replaying the 2026 schedule gives 162 cards with none skipped silently |
| 6d. Automation | The scheduled job renders 6b and 6c after each final and queues them | A card is on the Board the morning after a game |
| 6e. Pitching detectors | Velocity change, pitch-mix change and new-pitch detection, as registry rows where the shape allows | Each emits rarity evidence and follows the same FDR family rules as hitting |

No pitch-quality model yet. A Stuff+ equivalent needs spin, extension and a
league training set. Add one only if the cards show the need.

ABS challenges and swing path are real gaps too. They are new data sources and
belong in a later phase.

## Other gaps from the outlet survey

- No email channel or feed.
- Static images only. Video carries copyright risk.
- No projections, and thin prospect data. Ethan Salas is on the 40-man with no
  rows in the database.

## Order of work

1. Phase 1
2. Phase 2
3. Phase 3
4. Phase 5
5. Phase 6

Phase 4 runs alongside.

## Open questions

- `private/metrics.toml` is absent on the audit machine, so the scan engine
  runs on the public example registry. Is there a tuned file elsewhere?
- Which paths still skip the referee and the digit gates has not been
  re-audited since July.
