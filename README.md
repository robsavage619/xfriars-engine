<p align="center">
  <img src="src/padres_analytics/render/templates/assets/xfriars_logo_two_ink.png" alt="xFriars" height="64"/>
</p>

<p align="center">
  <b>Engine behind <a href="https://x.com/xFriars">@xFriars</a>, San Diego Padres analytics on X.</b><br/>
  Deterministic SQL detection, statistical gating, rendered infographics.
</p>

<p align="center">
  <a href="https://www.python.org/"><img src="https://img.shields.io/badge/python-3.12-blue.svg" alt="python 3.12"/></a>
  <a href="https://duckdb.org/"><img src="https://img.shields.io/badge/store-DuckDB-fff100" alt="DuckDB"/></a>
  <a href="studio/"><img src="https://img.shields.io/badge/studio-React%2018-61dafb" alt="React 18"/></a>
  <a href="src/padres_analytics/storage/schemas.py"><img src="https://img.shields.io/badge/schema-v22-informational" alt="schema v22"/></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-lightgrey" alt="MIT"/></a>
</p>

<p align="center">
  <img src="cards/chase_2026.png" alt="Padres chase rate before and after June 24: 32.0% against 30.7%, labeled no real difference" width="92%"/>
</p>

<p align="center"><sub>A card the engine rendered, and a null result published as one. Padres hitters chased 32.0% of out-of-zone pitches before June 24 and 30.7% after. The z of &minus;1.55 is a two-proportion test; the usual cutoff for a real difference is about 2, so the card calls the gap chance. The dashed line is the league rate, for context. Every digit on the card was reconciled against the SQL payload before the file was written.</sub></p>

<p align="center">
  <img src="cards/spray_machado.png" alt="Manny Machado 2026 batted-ball spray chart: 56% hit to his pull half, the left-field side, shaded gold" width="45%"/>
  &nbsp;
  <img src="cards/hotcold_machado.png" alt="Manny Machado 2026 hot and cold zones by expected wOBA on contact: .514 middle-in against an MLB average of .370" width="45%"/>
</p>

<p align="center"><sub>Two more from the same renderer. Machado hit 56% of his 2026 batted balls to his pull half of the field, and his home runs lean to that side and center. Against an MLB average of .370, his expected wOBA on contact runs .514 middle-in and .262 up and away.</sub></p>

<p align="center"><i>Not affiliated with the San Diego Padres or Major League Baseball.</i></p>

---

This engine finds statistical claims about the Padres that are true, surprising,
and defensible, then renders them as infographics with captions.

- **SQL computes every number.** Detectors and a registry-driven scan engine
  write a `facts_json` payload that nothing downstream may alter.
- **A language model writes only prose** over those facts. It cannot add a
  digit or widen a claim, and two structural gates check that it did not.
- **A person approves every post.** The app itself never calls a model.

The repository is the public skeleton. The editorial model, tuned weights, and
all data are private.

## What a claim has to survive

```
ingest        MLB Stats API, Baseball Savant, Retrosheet  ->  padres.db (DuckDB)
   |
detect/scan   38 registered detectors + TOML-driven scan engine + hypothesis lane
   |          ECDF extremeness -> shrinkage -> BH within families -> alpha budget
   v
interest      is it worth posting? bits of surprisal, minus the bits the search explains
   |
scout         broad ranked leads (starting points, never posts)
   |
study/story   decompose a lead; only survivors advance
   |
render        Jinja2 + D3 v7 -> Playwright -> PNG
   |
verify        digit audit + scope guard   (a single mismatch aborts)
   |
referee       five adversarial lenses; any one BLOCK blocks
   |
Board         candidates + drafts, FastAPI, React Studio over it
   |
post          CLI only, human-approved
```

Validity and interest are scored separately because they disagree constantly: a
solid finding can be true and dull. `detect/interest.py` scores a claim in bits
off its own facts and subtracts what the size of the search explains. A top-10%
mark is 3.3 bits, and if 36 family-pairs were searched to find it, 5.2 of those
bits belong to the search. The same scorer ranks candidates, story angles, and
scout leads, charges for jargon, and keeps a card whose only reason is the date
off the ranked board.

The Studio never calls a model. It builds a prompt carrying the facts verbatim,
the coverage windows, and a JSON contract, and a human runs it. Returned text is
data, never instructions: `app/results.py` classifies it by shape and routes it
to the one path that shape allows. See [ADR-014](DECISIONS.md).

## The constraints that forced the design

Four constraints did most of the architectural work here. The stack is a
consequence of them, not a preference.

**A wrong number is the whole failure.** The output is public claims to an
audience that checks them. There is no degraded mode where the account is
mostly right; one fabricated superlative costs more than a month of silence.
So correctness outranks cadence everywhere the two conflict, and the model is
kept out of arithmetic entirely. Detectors emit a `facts_json` payload, and the
caption writer may reword it but never add a digit or widen a claim. Two gates
enforce that structurally rather than by instruction: a digit audit that
extracts numbers from the rendered PNG and reconciles them against the payload,
and a scope guard that blocks promotion to a stronger framing tier.

**The search space dwarfs the number of real findings.** Dozens of metrics
across a roster, re-run every morning of a 162-game season, plus model-proposed
hypotheses. Most of what looks extreme is sampling noise. This is why the
statistical machinery exists and why most of it is subtractive: ECDF
extremeness with empirical-Bayes shrinkage so small samples regress toward the
population mean, Benjamini-Hochberg correction within metric families for a
single run, and an alpha-investing wealth budget spanning the whole season's
exploration. The budget is the part that took two rewrites to get honest.

**Four sources, four different coverage windows.** bWAR reaches 1871, Statcast
begins in 2015, the MLB Stats API is reliable from 2010, Retrosheet
transactions cover 1880 to 2009. A claim is only as old as the source under it,
so every superlative carries a provenance window and the engine refuses to
analyze what it cannot prove it holds. `storage/coverage.py` audits span,
granularity, freshness, and player coverage, and `can_support()` gates work on
the answer.

**One operator, no budget, no server.** A single person runs the account, so
the design assumes exactly one pair of eyes and spends them carefully. There is
no API spend: the Studio assembles prompts for a human to run and takes JSON
back through a shape-classified door, which keeps model cost at zero and keeps
a person between analysis and publication. There is no latency requirement and
no second tenant, so the store is embedded DuckDB and the pipeline is batch.
The live in-game path is the one exception, and it polls.

## Hard problems

**Candidate identity was a function of the calendar.** `make_candidate_id`
hashed the full payload, including `as_of` and a subtitle derived from it, so an
unchanged stat minted a fresh id every run. Tatis sat 0.1 WAR from third
all-time for five weeks and landed on the board twice with byte-identical
baseball facts. Two unstable `ORDER BY` clauses compounded it: Adrian Gonzalez
and Ryan Klesko tie at 176 franchise doubles, and their row order flipped
between runs. Excluding volatile render fields and adding deterministic
tiebreakers took back-to-back runs from **25 new candidates to 0**.
([commit f6747c0](https://github.com/robsavage619/xfriars-engine/commit/f6747c0), [docs/architecture.md](docs/architecture.md))

**A missing team filter claimed Aaron Judge for the Padres.** A leaderboard
query without a team predicate emitted "Aaron Judge is the Padres' all-time home
run leader (302 HR)". Fixing the SQL was the easy half. The structural fix is
`_check_subject` in `detect/base.py`, which raises on any franchise-scoped claim
whose subject has no San Diego season, checked against ~1,199 players of
franchise history rather than the 40-man. It falls back to name matching because
`career_chase` writes no player id, which is exactly the detector that produced
the bug. Twelve false candidates already on the board were rejected.
([docs/architecture.md](docs/architecture.md))

**Benjamini-Hochberg cannot be honest at this resolution.** An ECDF over *n*
players cannot resolve finer than `1/n`, so the smallest p-value proxy available
is `1/n`, while BH requires the strongest result to clear `alpha/m`. Against a
135-player population and a 46-comparison battery that is 0.0074 versus a
0.0011 threshold: the best hitter in baseball could not pass. Flipping the gate
to strict, as planned, would have emptied the feed silently and read as a run of
quiet days. Strict mode now refuses to enforce when infeasibility is provable
and reports expected false discoveries instead (~7 of 46 at a 0.85 floor).
([ADR-007](DECISIONS.md), [docs/evaluation.md](docs/evaluation.md))

**Correcting today against today is the wrong family.** The set that actually
produces posted claims is the season's entire exploration program, and BH does
not stretch over it: it needs a complete hypothesis set, and adding tomorrow's
tests can revoke today's survivor, which would mean retracting a published card.
Alpha-investing (Foster and Stine) is incremental and never revokes, buying
marginal FDR rather than FDR. It charges per claim that reaches the pipeline,
not per comparison, because charging comparisons bankrupts a season by the first
morning. The uncovered multiplicity is printed next to the wealth as an
undercharge ratio rather than hidden. ([ADR-015](DECISIONS.md),
[docs/evaluation.md](docs/evaluation.md))

**A threshold that admits nothing looks exactly like a quiet day.**
`detect/changepoint.py` compares a player against his own multi-year baseline
and refuses to score below `MIN_COHORT = 30`. It shipped silent, because the
cohort supplying the "how much do players normally move" spread held three
players, all teammates of the subject: a manufactured z-score and the
self-comparison the league-control rule exists to prevent. A 30-team season
ingest took the cohort to 174 and the detector woke on its own, then still
surfaced nothing. A linear z mapping put every shift below about z=2.8 under
the emit floor, which read as conservative and was dead code. Ranking against
the cohort's own distribution fixed it. ([ADR-008](DECISIONS.md),
[ADR-013](DECISIONS.md))

## How it is verified

| Check | What it does |
|---|---|
| **1,151 tests** (`uv run pytest tests/`) | 19,352 test lines against 46,033 source lines, roughly 1:2.4 |
| **Digit audit** | Extracts every digit from the rendered PNG and reconciles it against `facts_json`. One mismatch aborts the draft. |
| **Scope guard** | Blocks any caption that promotes a claim to a tier the source cannot support. |
| **Coverage preflight** (`pad coverage`) | Audits season span, granularity, freshness, and player coverage before analysis runs. |
| **Referee** (`pad review`) | Five adversarial lenses over the argument, not the arithmetic. Any single BLOCK blocks. |
| **Prompt contract** (`tests/test_prompts.py`) | 18 tests assert the facts, windows, voice rules, and JSON contract are present, so prompt drift breaks the build rather than a draft. |
| **Paste-back inertness** (`tests/test_results.py`) | Proves a payload carrying `"action": "approve_draft"` is inert; shape alone selects the path. |
| **Self-grading predictions** (`pad predictions`) | Logs falsifiable luck calls, grades them at maturity, and keeps a public scorecard. |

## Known limitations

**The engine's own best luck story did not survive its control.** With 12
seasons of expected stats backfilled, the comps node reported that of 291
hitters carrying a similar xwOBA gap, 210 (72%) saw wOBA rise the next season,
an average move of +0.024. Checking it took one query. Hitters with a large
positive gap have by construction just had a bad results season, and bad seasons
are followed by better ones regardless of luck. Against a control matched on
wOBA with no meaningful gap: 75% improved, mean +0.022. The gap cohort's edge is
**+0.002**. The node now runs the control by default, returns `quiet` on current
data, and fires only above +0.010. ([ADR-012](DECISIONS.md))

**The alpha budget runs in advisory mode.** It charges claims that reach the
pipeline, not the thousands of ECDF comparisons behind them, so the guarantee
covers less multiplicity than a strict reading suggests. The undercharge ratio
is logged for exactly this reason. Marginal FDR is a weaker guarantee than FDR.

**Coverage is uneven below the aggregate level.** Statcast granular data is
thinner than the season aggregates imply, which silently blocks trend and
inflection stories that look supportable from a leaderboard. Park factors come
from the stored schedule. A scan metric can ask to be park-adjusted, though none
in the public example registry does, and the luck lenses state the park's share
without changing the headline number ([ADR-016](DECISIONS.md)). Manager data is
one cited, hand-checked list of first-year managers who inherited playoff teams,
so other manager questions are out of coverage rather than merely unanswered.

**Not a turn-key tool.** The private half (tuned detectors, historical corpus,
voice model, interest weights) is what makes the public half coherent. Without
`private/metrics.toml` the scan engine falls back to
`examples/metrics.example.toml` and warns. No data files ship here.

## Running it

The tests need no data and no network. The render tests launch Chromium:

```bash
uv sync
uv run playwright install chromium
uv run pytest tests/
```

Everything past that needs a database you build yourself: `uv run pad init`
creates `padres.db`, `uv run pad ingest` fills it from the public sources, and
`uv run pad coverage` reports what the engine can then support. `uv run pad
--help` lists the rest.

## Documentation

| Doc | What is in it |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Module map, the detector roster, pipeline stages, the Board |
| [docs/evaluation.md](docs/evaluation.md) | Multiplicity control, gates, the referee, self-grading |
| [docs/data-model.md](docs/data-model.md) | Sources, coverage windows, schema, provenance |
| [docs/METHODOLOGY.md](docs/METHODOLOGY.md) | Statistical methods in full |
| [docs/GLOSSARY.md](docs/GLOSSARY.md) | Plain-language stat definitions |
| [docs/VISUAL_LIBRARY.md](docs/VISUAL_LIBRARY.md) | Card families and panel specs |
| [docs/CAPTIONS.md](docs/CAPTIONS.md) | Caption structure and engagement |
| [DECISIONS.md](DECISIONS.md) | 16 ADRs, the reasoning behind the above |
| [VOICE.md](VOICE.md) | Editorial voice (tweet and long-form), banned tells |

Full index: [docs/README.md](docs/README.md).

## Data attribution

**Retrosheet:** The information used here was obtained free of charge from and is
copyrighted by Retrosheet. Interested parties may contact Retrosheet at
20 Sunset Rd., Newark, DE 19711.

Data also comes from the MLB Stats API, Baseball Savant, Baseball-Reference and
Spotrac. Player headshots and team logos are MLB's. [CREDITS.md](CREDITS.md)
lists every source, method, font and library.

None of these sources endorse this project. No data files are included in this
repository.

## License

MIT, see [LICENSE](LICENSE).
