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

Re-running the engine in December on stored July data gave reads that mostly
held up over the rest of the season. No call that could be graded was recorded
on July 18, so those are not a track record. The inputs were also uneven: the
pitching lines dated from June 21, and the July 18 code read Tatis's 2019 season
as 2026 in its player luck lens.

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
| Transactions are four weeks stale | The attached trades database has a `transactions` table through 2026-11-12. It misses the December 1 moves. This repo has no ingest command for it | Refresh that table, or add `pad ingest transactions` keyed on transaction id. Pick one | The Duran trade is one row. The feed returns it four times, once per player |
| Roster is 13 players short and 17 over | Diff against the live 40-man | Roster refresh in sync | Stored roster equals the live 40-man |
| No pitching lines for other clubs | `player_season_pitching` is Padres only | League pitching ingest, at least for acquired players | Bieber, Abreu and Romero have 2026 rows |
| Contract terms stop before December | The attached trades database has `spotrac_player_contracts` through the 2026 season. The new signings are not in it | Refresh it from the trades project | `dollar_per_war` can price a December signing |

## Phase 3: close the loops that have never run

About a day.

| Gap | Evidence | Fix |
|---|---|---|
| Coverage gate is off the automated paths | `can_support` is called by `pad coverage --can` and one scanner check | Call it in `daily`, `discover` and `story` |
| Predictions were never logged | `predictions` has 0 rows | Log on every `daily`. No July 18 backfill; the live scorecard starts with the first 2027 calls |
| Engagement was never recorded | `post_metrics` has 0 rows | Needs posts first, then a Studio form |
| Live posting is unbuilt | `tweets/post.py` raises on `--live` | Decide: build it, or keep copy and paste as the posting step |
| A changed number duplicates a card | Two Machado home run leader cards, 206 and 213 | Supersede on the same claim key |
| Scout ignores the candidate table | `detect/leads.py` never reads `stat_candidates` | Point scout at it |
| Copy is not humanized or fully audited | The paste-back path never runs the tell audit. Long-form and `daily` captions have no digit audit. The digit audit only checks that each number exists somewhere in the facts | Add the tell audit to draft ingest. Extend the digit audit to long-form and daily copy. Humanize first, audit second |
| Voice rules disagree | Five sources: `VOICE.md`, `VOICE_LONGFORM.md`, the prompt list in `app/prompts.py`, `_AI_TELLS` in `caption.py`, and the humanizer skill. `VOICE.md` says not to ask questions and the caption audit flags a post without one | Rule on each conflict, then keep one source with separate tweet and long-form sections |

### The June 21 article's calls

The xwOBA luck article is the one set of forward calls published at the time. It
is graded on its own and kept out of the live scorecard, because it gave no odds
or deadline. Direction only, on Savant's season wOBA, with a move under .005
counted as a push.

| Hitter | June wOBA | Called | Season wOBA | Result |
|---|---|---|---|---|
| Cronenworth | .232 | up | .287 | right |
| Tatis | .314 | up | .358 | right |
| Machado | .270 | up | .310 | right |
| Merrill | .280 | up | .320 | right |
| Fermin | .234 | up | .265 | right |
| Bogaerts | .293 | up | .306 | right |
| Sheets | .333 | down | .315 | right |
| France | .315 | down | .373 | wrong |
| Andujar | .304 | down | .314 | wrong |
| Laureano | .293 | up | .292 | not graded, no plate appearance after June 21 |

Seven right and two wrong. Guessing that each hitter would move toward the
league average would have had all nine, whether that average is the .317 the
article printed or the .324 that pitch data gives through June 18. The set does not show that
xwOBA beat that simple guess.

The article had these errors, corrected on December 8:

- Cronenworth was hitting .144, not .198.
- Sheets was hitting .225, not ".290-something".
- Seven hitters had positive gaps, not six.
- It compares Cronenworth's xwOBA with a batting average, and calls .270 a team
  figure when it is Machado's wOBA.
- The table is labelled through June 21. Its plate appearances match June 18.

## Phase 4: offseason and workflow

Sized as content needs it.

- Detectors speak in "recent stretch" and "live streak". Winter needs season
  review, acquisition and history lenses.
- The Studio has sync, discover and scout. Event ingest, posting and metrics
  still need a terminal.
- The README says there is no manager data and no park adjustment. Both exist
  now.
- The one rendered article dates from June 21, is stale and has been corrected
  once (see Phase 3). The first piece on a new site should be new.
- Moving article links to a custom domain is one setting here plus a re-render.
  It also means moving the portfolio site to that domain.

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

## Phase 7: better content from the Studio

About two days, after phases 1 to 3.

The Studio runs the pipeline. Little in the plan so far makes what comes out of
it more interesting.

| Piece | What it is | Done when |
|---|---|---|
| 7a. One ranked queue | The Desk and Triage rank from `stat_candidates` by surprise, relevance and reliability, and show why each lead ranks | The top lead names its three scores, and a shipped or rejected claim does not come back |
| 7b. Richer prompts | Dive and draft prompts carry the league comparison, sample size, caveats, past posts on the same player and the one voice source from phase 3 | A draft prompt for any lead holds all of these with no hand copying |
| 7c. Learn from rejections | Rejecting a draft asks for a reason, and `pad learn` reads it | A reason recorded in the Studio changes the next ranking |
| 7d. Source line on every draft | Each draft shows the data sources and through date behind its numbers | A draft with no source cannot be approved |

The check is the share of queued leads that get shipped. Nothing measures it
today.

## Phase 8: a public site

A static site in its own repo, hosted as part of the owner's portfolio. It reads
JSON the engine exports and never computes a stat.

### Hosting

Decided 2026-12-08. The portfolio deploys to GitHub Pages and no domain has been
bought yet. Links and file paths must not depend on the address. The owner plans
to buy `robsavage.ai` (availability and price not checked) and wants the site at
`robsavage.ai/xfriars`. Move before the site has an audience, since saved and
posted links may break. Whether GitHub redirects the old address has not been
checked. Nothing is deployed publicly until the conditions below and the off
switch are met.

The engine repo was renamed to `xfriars-engine` on 2026-12-08 so the site's repo
can take the `xfriars` name and path. The engine's `docs/` pages now publish at
`robsavage619.github.io/xfriars-engine`; links already posted to the old address
may break once the new repo exists. Those pages also load Google Fonts, against
the rule below.

A path shares its browser origin with the portfolio, so a script flaw in either
can reach the other. A subdomain would separate the two, though browsers still
treat them as the same site for cookies.

### Security

- Static files only: no server, database, login or form.
- A content security policy with no third-party scripts on every page, the
  portfolio's included. It has none today. Test the animation libraries below
  under it on the first page.
- GitHub Pages cannot send custom response headers. A policy written into the
  page cannot block framing, and HSTS cannot be set. Full headers need another
  host or a proxy in front, decided when the domain is bought.
- Passkeys or hardware keys on GitHub, the registrar and any new host. Transfer
  lock on the domain.
- Locked dependency versions, vulnerability alerts, and deploy permissions
  limited to this site.
- The exporter writes an allow-listed set of fields and the build fails on
  anything else.
- The Studio has no login and has write actions. It stays off the internet, and
  the phase 5 tunnel is an SSH forward or private network, never a public link.
- The headshot and logo off switch is built before launch. A takedown aimed at a
  repo shared with the portfolio could hit both, which is one reason for a
  separate repo.

The first page waits for two things: phase 1 is done, and a JSON exporter exists
whose output passes the digit audit and the scope guard. The exporter is new work. Type,
layout and interactions can be designed earlier against labelled sample values.

| Layer | Pick | Reason |
|---|---|---|
| Framework | Astro with React islands | The same pair the Studio and the owner's other site already use |
| Page handoffs | Astro view transitions | A card can expand into its story page, and animation turns off for reduced-motion users |
| Interface motion | Motion | Shared-element layout animation and scroll-linked values |
| Scroll stories | GSAP | Free for commercial use since April 2025. Used only for scroll-driven pieces |
| Numbers | NumberFlow | Digits roll from one value to the next |
| Charts | D3 modules with hand-written SVG | The marks are drawn for this site |
| Chart morphs | flubber, `d3-interpolate-path` | One for filled shapes, one for lines |

Left out for now: smooth-scroll libraries, a database in the browser, WebGL,
and prebuilt animated component packs. Motion and GSAP overlap, so measure the
first page's bundle and drop one if it is not earning its weight.

Five interactions set the feel of the site:

1. A headline number rolls from its July 18 value to its final value.
2. A card on the home page expands into its story page.
3. A chart morphs from first half to second half on scroll.
4. A spray chart is scrubbed by date, with dots landing in order.
5. Focus or hover on any mark shows the play behind it, by keyboard too.

Build one finished page first, on a phone, under a budget the build can fail:
about 150 KB of script, 60 frames per second, and reduced motion honored. Then
the home page, player pages and a method page. The per-game archive follows
phase 6.

### Marks and likenesses

None of this is legal advice, and a lawyer should review it before launch.

- Team and player names appear in plain text only.
- Player headshots and team logos stay on cards and the site for now. Decided
  2026-12-08, reversing the same day's call to drop them. Both come from MLB's
  image server and no license covers them, so this is an accepted risk. If a
  takedown notice or a strike arrives, remove them everywhere the same day.
  Today 11 source files, 3 card templates and 2 tests use them, and
  `data/mlb_assets` caches them, so removal means a flag that turns both off.
- No club wordmark, mascot or uniform imagery.
- A plain statement that the site is not affiliated with the club or the
  league, and an address without the team name.
- The brand name and its wordmark go to the lawyer together. The wordmark is
  bright gold, louder than the hairline gold the style guide allows.

## Phase 9: one piece, two readers

Sized with Phase 8, since most of it is what the Phase 8 site's pages hold.

Every piece is written at three depths, and the reader stops where they like.
A casual fan gets a plain verdict, one number and where it ranks. A curious fan
gets what the stat means and what average looks like. A stats reader gets the
sample size, the control and the query. On X that is the card, the first reply
and the link. On the site it is the story page, with the three stacked.

`build_caption`, `first_reply`, `glossary.explain` and `facts_json` already
produce most of this. `glossary.explain("xwoba", 0.314)` returns a clean
two-sentence gloss. `glossary.explain("ops", 0.612)` returns nothing.

| Piece | What it is | Done when |
|---|---|---|
| 9a. Glossary coverage | A gloss for every metric a card can show | A test fails when a registry metric has no glossary entry. OPS has one |
| 9b. Three depths in the export | The Phase 8 JSON exporter carries the verdict, the gloss and the proof for each card | A story page shows sample size and source without a second fetch |
| 9c. Cutting room | A page of candidates the engine declined to post, with the reason for each, built from the `pad boring` reject reasons | The page lists the current rejects and regenerates on each run |
| 9d. Percentile bars on player pages | The Phase 8 player pages show percentile bars from `statcast_batter_percentile_ranks` | Every player on the 40-man with data has bars |

Nothing here has been tested on readers, because the account has no engagement
data. The measure is how many readers go from the verdict to the proof, per
post, once `post_metrics` has rows. Prior art for the cutting room page has not
been searched.

## Source credits

[CREDITS.md](../CREDITS.md) is the full list. Cards print their data source, and
cards with MLB headshots or logos say so. A new data source, image, font or
method is added there in the same change.

Still open:

- The font and D3 and Plot license texts are not shipped beside the files. Their
  licenses ask for that.
- The public site prints the data sources and the Retrosheet notice on every
  page.

## Ideas checked and set aside

- A Padres front-office ledger. rosternomics.com already grades every trade
  since 1985 and keeps a current Preller page. Its own method page reports that
  the side projected to win a deal ends up ahead 53% of the time. Those figures
  were not reproduced here.
- A per-game manager scorecard. Deferred. Intent and reliever availability are
  not in public data, and the league-control rule applies. Only the batter,
  pitcher or catcher can call an ABS challenge, so challenges belong on a
  player card.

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
6. Phase 7
7. Phase 8
8. Phase 9

Phase 4 runs alongside. A flag that turns off headshots and team logos can be
built at any point and does not depend on the data.

## Open questions

- `private/metrics.toml` is absent on the audit machine, so the scan engine
  runs on the public example registry. Is there a tuned file elsewhere?
- Which paths still skip the referee and the digit gates has not been
  re-audited since July.
