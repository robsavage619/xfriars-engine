<p align="center">
  <img src="src/padres_analytics/render/templates/assets/xfriars_logo_two_ink.png" alt="xFriars" height="64"/>
</p>

<h3 align="center">The engine behind <a href="https://x.com/xFriars">@xFriars</a>, Padres analytics on X.</h3>

<p align="center">
  Every number comes from SQL. Every claim has to survive a gauntlet.<br/>
  A person signs off on every post.
</p>

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.12-blue.svg" alt="python 3.12"/></a>
  <a href="https://duckdb.org/"><img src="https://img.shields.io/badge/store-DuckDB-fff100" alt="DuckDB"/></a>
  <a href="studio/"><img src="https://img.shields.io/badge/studio-React%2018-61dafb" alt="React 18"/></a>
  <a href="src/padres_analytics/storage/schemas.py"><img src="https://img.shields.io/badge/schema-v24-informational" alt="schema v24"/></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-all%20rights%20reserved-lightgrey" alt="All rights reserved"/></a>
</p>

<p align="center">
  <img src="cards/chase_2026.png" alt="Padres chase rate before and after June 24: 32.0% against 30.7%, labeled no real difference" width="92%"/>
</p>

<p align="center"><sub>A card the engine drew, and a null result it published as one. Chase rate dipped from 32.0% to 30.7%, the test came back at z = &minus;1.55, and the card says so: chance.</sub></p>

<p align="center">
  <img src="cards/spray_machado.png" alt="Manny Machado 2026 batted-ball spray chart: 56% hit to his pull half, the left-field side, shaded gold" width="45%"/>
  &nbsp;
  <img src="cards/hotcold_machado.png" alt="Manny Machado 2026 hot and cold zones by expected wOBA on contact: .514 middle-in against an MLB average of .370" width="45%"/>
</p>

<p align="center"><sub>Machado pulled 56% of his 2026 batted balls, and his home runs lean to that side and center. His expected wOBA on contact runs .514 middle-in and .262 up and away, against an MLB average of .370.</sub></p>

<p align="center"><i>Not affiliated with the San Diego Padres or Major League Baseball.</i></p>

---

## The idea

Most baseball accounts post the biggest number they can find. This one tries to knock its numbers down first and posts what survives.

|  |  |
|---|---|
| **SQL does the math** | Detectors and a scan engine write a `facts_json` payload. Nothing downstream can change it. |
| **A model writes the voice** | It reads the facts and words them. It cannot add a digit or stretch a claim, and two gates check. |
| **A person pulls the trigger** | The app never calls a model, and posting is a command only a human runs. |

The repo is the public skeleton. The tuned model, the weights and all the data stay private.

## The gauntlet

Every claim runs this route. Most do not finish it.

<p align="center">
  <img src="cards/gauntlet.png" alt="A claim running the bases through ten stages: ingest, detect and scan, statistical gates, interest score, study and story, render, digit audit and scope guard, referee, the Board, post. Four are gates. Three claims run it: the Judge-as-a-Padre claim is out at the subject check, the luck story is out at the control, and the chase null result scores." width="100%"/>
</p>

<table>
<tr>
<td width="33%" valign="top">

**The statistical gates**

Small samples get pulled toward the league mean. Extremes are corrected within each metric family, then charged against a season-long budget of how much digging we can afford.

</td>
<td width="33%" valign="top">

**The digit audit**

The audit reads every number off the finished PNG and checks it against the payload. One mismatch kills the draft. The scope guard stops a caption from claiming more than its source covers.

</td>
<td width="33%" valign="top">

**The referee**

Five adversarial lenses attack the reasoning, not the arithmetic. Any single BLOCK stops the post.

</td>
</tr>
</table>

True and interesting are scored separately, because a finding can be one without the other. `detect/interest.py` measures a claim in bits and subtracts what the search itself explains. A top-10% mark is worth 3.3 bits. If 36 family-pairs were searched to find it, 5.2 bits belong to the search, so it ranks low.

<p align="center">
  <img src="cards/interest_ledger.png" alt="A ledger: 3.3 bits found for a top-10 percent mark against 5.2 bits that belong to the search of 36 family-pairs" width="100%"/>
</p>

## The Studio

The Studio never calls a model. It builds a prompt with the facts verbatim, the coverage windows and a JSON contract. A person runs that prompt and pastes the answer back. Pasted text is treated as data: `app/results.py` sorts it by shape and sends it down the one path that shape allows. A payload that says `"action": "approve_draft"` does nothing. ([ADR-014](DECISIONS.md))

## Four rules that shaped it

<details open>
<summary><b>A wrong number is the whole failure</b></summary>

<br/>

The audience checks. One made-up superlative costs more than a month of silence, so correctness beats cadence every time the two collide. The model stays out of arithmetic. A digit audit and a scope guard enforce that in code, not in a prompt.

</details>

<details open>
<summary><b>The search space dwarfs the real findings</b></summary>

<br/>

Dozens of metrics, a full roster, a new run every morning of a 162-game season. Most of what looks extreme is noise. So most of the statistics here subtract: shrinkage for small samples, Benjamini-Hochberg within metric families, and an alpha-investing budget across the whole season. The budget took two rewrites to get honest.

</details>

<details open>
<summary><b>Four sources, four coverage windows</b></summary>

<br/>

<p align="center">
  <img src="cards/coverage.png" alt="Four sources on one year axis: bWAR from 1871, Retrosheet transactions from 1880 to 2009, the MLB Stats API from 2010, Statcast and Savant from 2015" width="100%"/>
</p>

"First Padre ever" needs bWAR. Anything from Statcast is "since 2015", full stop. `storage/coverage.py` audits span, granularity, freshness and player coverage, and `can_support()` gates the work.

</details>

<details open>
<summary><b>One operator, no budget, no server</b></summary>

<br/>

One person runs the account, so there is no API spend, no latency target and no second tenant. The store is embedded DuckDB and the pipeline runs in batches. The live in-game path is the lone exception, and it polls.

</details>

## Five bugs and what fixed them

<details>
<summary><b>The same stat showed up as a new candidate every morning</b></summary>

<br/>

`make_candidate_id` hashed the whole payload, including `as_of` and a subtitle built from it. An unchanged stat got a fresh id each run. Tatis sat 0.1 WAR from third all-time for five weeks and landed on the board twice with identical baseball facts.

Two unstable `ORDER BY` clauses made it worse. Adrian Gonzalez and Ryan Klesko tie at 176 franchise doubles, and their order flipped between runs. Dropping the volatile fields and adding tiebreakers took back-to-back runs from **25 new candidates to 0**. ([f6747c0](https://github.com/robsavage619/xfriars-engine/commit/f6747c0), [docs/architecture.md](docs/architecture.md))

</details>

<details>
<summary><b>A missing team filter made Aaron Judge a Padre</b></summary>

<br/>

A leaderboard query with no team predicate announced "Aaron Judge is the Padres' all-time home run leader (302 HR)". Fixing the SQL was the easy half.

The lasting fix is `_check_subject` in `detect/base.py`. It raises on any franchise claim whose subject has no San Diego season, checked against about 1,199 players of franchise history instead of the 40-man. It falls back to name matching, because `career_chase` writes no player id, which is the detector that caused the bug. Twelve false candidates already on the board were rejected. ([docs/architecture.md](docs/architecture.md))

</details>

<details>
<summary><b>Benjamini-Hochberg could never let the best hitter in baseball through</b></summary>

<br/>

An ECDF over *n* players cannot resolve finer than `1/n`, and BH wants the strongest result to clear `alpha/m`. With 135 players and a 46-comparison battery, that is 0.0074 against a 0.0011 bar. Flipping the gate to strict would have emptied the feed and looked like a run of quiet days.

Strict mode now refuses to enforce when it can prove the test is infeasible, and reports expected false discoveries instead (about 7 of 46 at a 0.85 floor). ([ADR-007](DECISIONS.md), [docs/evaluation.md](docs/evaluation.md))

</details>

<details>
<summary><b>Correcting today against today is the wrong family</b></summary>

<br/>

The set that produces posted claims is the whole season's exploration. BH needs a complete hypothesis set, and tomorrow's tests could revoke today's survivor, which would mean retracting a published card.

Alpha-investing (Foster and Stine) never revokes. It buys marginal FDR rather than FDR, and it charges per claim that reaches the pipeline, since charging every comparison bankrupts a season by the first morning. The uncovered multiplicity is printed next to the wealth as an undercharge ratio. ([ADR-015](DECISIONS.md), [docs/evaluation.md](docs/evaluation.md))

</details>

<details>
<summary><b>A threshold that admits nothing looks exactly like a quiet day</b></summary>

<br/>

`detect/changepoint.py` compares a player to his own multi-year baseline and refuses to score under `MIN_COHORT = 30`. It shipped silent: the cohort that sets "how much do players normally move" held three players, all teammates of the subject. That is a manufactured z-score, the very self-comparison the league-control rule exists to stop.

A 30-team season ingest lifted the cohort to 174 and the detector woke up, then surfaced nothing. A linear z mapping left every shift below about z = 2.8 under the emit floor. Ranking against the cohort's own distribution fixed it. ([ADR-008](DECISIONS.md), [ADR-013](DECISIONS.md))

</details>

## How it is checked

| Check | What it does |
|---|---|
| **1,155 tests** | 19,420 test lines against 46,119 source lines, about 1:2.4. Run `uv run pytest tests/`. |
| **Digit audit** | Reads every digit off the rendered PNG and reconciles it with `facts_json`. |
| **Scope guard** | Blocks a caption from claiming a tier its source cannot support. |
| **Coverage preflight** | `pad coverage` audits span, granularity, freshness and players before analysis. |
| **Referee** | `pad review` runs five adversarial lenses over the argument. |
| **Prompt contract** | 18 tests in `tests/test_prompts.py` keep facts, windows, voice rules and the JSON contract in every prompt. |
| **Paste-back inertness** | `tests/test_results.py` proves pasted instructions do nothing. |
| **Self-grading** | `pad predictions` logs falsifiable luck calls, grades them, and keeps a public scorecard. |

## Where it got humbled

<p align="center">
  <img src="cards/luck_reversal.png" alt="Next-season wOBA change: the gap cohort rose +.024, its matched control +.022, so the real edge is +.002; a story needs more than +.010" width="100%"/>
</p>

<details>
<summary><b>The engine's best luck story did not survive its own control</b></summary>

<br/>

With 12 seasons of expected stats backfilled, the comps node reported that 291 hitters with a similar xwOBA gap were followed by a wOBA rise in 210 cases (72%), an average move of +0.024. One query checked it. A big positive gap means a bad results year by construction, and bad years are followed by better ones whatever the luck.

A control matched on wOBA with no real gap improved 75% of the time, +0.022. The gap cohort's true edge is **+0.002**. The node now runs the control by default, returns `quiet` on current data, and reports a story only above +0.010. ([ADR-012](DECISIONS.md))

</details>

**Still open:**

- The alpha budget runs advisory. It charges claims, not the thousands of comparisons behind them, so it guarantees less than a strict reading suggests.
- Coverage thins below the aggregate. Statcast granular data is sparser than season totals imply, which quietly blocks trend stories. Park factors come from the stored schedule and are opt-in per metric. Manager data is one hand-checked list, so other manager questions are out of coverage.
- Not turn-key. Tuned detectors, the historical corpus, the voice model and the interest weights are private. Without `private/metrics.toml` the scan engine falls back to `examples/metrics.example.toml` and warns. No data ships here.

## Run it

The tests need no data and no network. The render tests launch Chromium.

```bash
uv sync
uv run playwright install chromium
uv run pytest tests/
```

Beyond that you build your own database: `uv run pad init` creates `padres.db`, `uv run pad ingest` fills it from the public sources, and `uv run pad coverage` shows what the engine can support. `uv run pad --help` lists the rest.

## Read more

| Start here | For |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Module map, the detector roster, pipeline stages, the Board |
| [docs/evaluation.md](docs/evaluation.md) | Multiplicity control, the gates, the referee, self-grading |
| [docs/data-model.md](docs/data-model.md) | Sources, coverage windows, schema, provenance |
| [docs/METHODOLOGY.md](docs/METHODOLOGY.md) | The statistics in full |
| [docs/GLOSSARY.md](docs/GLOSSARY.md) | Plain-language stat definitions |
| [docs/ART_DIRECTION.md](docs/ART_DIRECTION.md) | Start here for new visual work, creative choices, eras and motion |
| [docs/VISUAL_LIBRARY.md](docs/VISUAL_LIBRARY.md) | Card families and panel specs |
| [docs/CAPTIONS.md](docs/CAPTIONS.md) | Caption structure and engagement |
| [DECISIONS.md](DECISIONS.md) | 17 ADRs, the reasoning behind all of it |
| [VOICE.md](VOICE.md) | Editorial voice, tweet and long-form, and the banned tells |

Full index: [docs/README.md](docs/README.md).

## Credits

**Retrosheet:** The information used here was obtained free of charge from and is
copyrighted by Retrosheet. Interested parties may contact Retrosheet at
20 Sunset Rd., Newark, DE 19711.

Data also comes from the MLB Stats API, Baseball Savant, Baseball-Reference and
Spotrac. Player headshots and team logos are MLB's. [CREDITS.md](CREDITS.md)
lists every source, method, font and library. None of these sources endorse this
project, and no data files are included in this repository.

All rights reserved. Published for portfolio and evaluation only; see [LICENSE](LICENSE).
