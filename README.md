<p align="center">
  <img src="src/padres_analytics/render/templates/assets/xfriars_logo_two_ink.png" alt="xFriars" height="72"/>
</p>

<h3 align="center">The engine behind <a href="https://x.com/xFriars">@xFriars</a>: Padres questions, answered with the data.</h3>

<p align="center">
  Independent, run by one fan.<br/>
  SQL does the math, and a person signs off on every post.
</p>

<p align="center">
  <img src="cards/spray_machado.png" alt="Manny Machado 2026 spray chart: 56% of batted balls to his pull half, the left-field side" width="46%"/>
  &nbsp;
  <img src="cards/hotcold_machado.png" alt="Manny Machado 2026 hot and cold zones: .514 expected wOBA on contact middle-in, against an MLB average of .370" width="46%"/>
</p>

<p align="center"><sub>Machado pulled 56% of his batted balls in 2026. His expected wOBA on contact (what that contact usually earns) ran .514 middle-in and .262 up and away, against a league average of .370.</sub></p>

## Is he really hot?

Fans ask it every week, and the engine had a detector that answered. To test it, we took 1,000 seasons and shuffled each hitter's games into random order, so that any streak left over was luck. The detector still found a "change" in 936 of them.

So it doesn't get to pick its own story. No story detector has passed a noise test yet, and until one does, a person chooses what runs. ([ADR-018](DECISIONS.md))

## Taste is part of the method

A rare number can still be dull. Before a finding gets drawn, it has to answer for itself:

1. Whose story is it, a cornerstone or a stranger who needs a "who is this guy"?
2. Which Padre from the past does it stand next to?
3. Does it touch a wound or a drought?
4. Is Los Angeles in it?
5. What decision does it change?
6. Is the stat already a word fans say out loud?
7. Would someone text it to a friend, or argue with it?

A finding that only says nothing changed gets dropped unless fans had a reason to expect change. "Do not run this" counts as a good result.

Looks are judged separately, on the rendered picture:

- **Three ways in.** Every new visual starts as a plain chart, a baseball object that carries the data, and a form borrowed from outside baseball. The plain one is the bar to beat.
- **A blind read.** A reviewer sees only the image and says what it means. If that doesn't match the claim, the picture changes.
- **A review panel.** Web work needs separate sign-offs on the story, the craft and the phone view.
- **A ledger.** Every accept and reject is written down, and the next piece is built against it.

The ledger keeps us honest about our own taste too. In a blind test of 30 story pairs, our written taste rating agreed with the actual picks 12 times, and the engine's score agreed 18 times. In a later blind pick, plain paired bars beat the cleverer slope chart.

## Every era gets its own look

The season being written about picks the object, layout and material, not only the colors. These are design studies, not published cards.

<table>
<tr>
<td width="25%" valign="top"><a href="docs/showcase/era-1984.jpg"><img src="docs/showcase/era-1984.jpg" alt="1984 design study: Garvey's Game 4 on a light-bulb scoreboard in brown and gold"/></a></td>
<td width="25%" valign="top"><a href="docs/showcase/era-1989.jpg"><img src="docs/showcase/era-1989.jpg" alt="1989 design study: every Padre drawn as one pinstripe, height showing WAR"/></a></td>
<td width="25%" valign="top"><a href="docs/showcase/era-1998.jpg"><img src="docs/showcase/era-1998.jpg" alt="1998 design study: a Hoffman pinstripe jersey over Qualcomm Stadium, with one-run wins as dots"/></a></td>
<td width="25%" valign="top"><a href="docs/showcase/era-2004.jpg"><img src="docs/showcase/era-2004.jpg" alt="2004 design study: Khalil Greene's road and home homers over photos of the swing and Petco Park"/></a></td>
</tr>
<tr>
<td align="center"><sub>1984: a light-bulb scoreboard, one stripe per run</sub></td>
<td align="center"><sub>1989: the roster as a pinstriped uniform</sub></td>
<td align="center"><sub>1998: the home jersey and Qualcomm</sub></td>
<td align="center"><sub>2004: real photos and a road-jersey sand band</sub></td>
</tr>
</table>

<sub>2004 photos: <a href="https://commons.wikimedia.org/wiki/File:Greene_Home_Run_Swing.jpg">swing</a> by SD Dirk (<a href="https://creativecommons.org/licenses/by/2.0/">CC BY 2.0</a>), cropped; <a href="https://commons.wikimedia.org/wiki/File:Petco_Park_Interior.JPG">Petco Park</a> by Nehrams2020 (<a href="https://creativecommons.org/licenses/by-sa/3.0/">CC BY-SA 3.0</a>), cropped and toned.</sub>

City Connect pieces let the uniform carry the data. Buttons are games and home plates are runs, with patterns kept in the picture and stats on plain color.

<p align="center">
  <a href="docs/showcase/city-connect-france.jpg"><img src="docs/showcase/city-connect-france.jpg" alt="City Connect design study: Ty France's games as buttons down a jersey front" width="30%"/></a>
  &nbsp;&nbsp;
  <a href="docs/showcase/city-connect-miller.jpg"><img src="docs/showcase/city-connect-miller.jpg" alt="City Connect design study: Mason Miller's slider misses drawn to scale under roses, candles and a striped moon" width="30%"/></a>
</p>

Each era also gets its own wordmark. Today's sits last.

<p align="center">
  <img src="docs/showcase/wordmarks.jpg" alt="xFriars wordmarks for 1980-84, 1985-90, 1991-2003, 2004-10 and City Connect, beside the current one" width="100%"/>
</p>

Today's cards keep one house style: warm paper, dark ink, compact type and one handwritten note pointing at the thing worth seeing. [docs/ART_DIRECTION.md](docs/ART_DIRECTION.md) has the rules and the freedoms.

## The site

The long pieces live on a site of their own. Its front sheet is a drawn, measured field with the current story beside it, and every chart reads as a still before anything moves.

<p align="center">
  <img src="docs/showcase/site-front.jpg" alt="The xFriars front sheet: a drafting drawing of a ballfield with a story about where Tony Gwynn ranked on the 1989 Padres" width="100%"/>
</p>

## How a number gets to the feed

1. **SQL finds it.** Detectors and a metric scanner write the facts. Nothing downstream may change them.
2. **The statistics push back.** Small samples are pulled toward the league average, and the more places the search looked, the more a finding has to prove.
3. **Someone words it.** The Studio builds a prompt with the facts and their limits. A person runs it in Claude and pastes the answer back. The app itself never calls a model, and pasted text is handled as data, never as instructions. ([ADR-014](DECISIONS.md))
4. **The words are checked.** Every number in a caption has to match a whole number in the facts. A sentence saying something caused, changed or will happen needs a test that supports it.
5. **A referee argues with it.** Story cards need all five adversarial lenses to clear, and any one of them can block. Game and start cards restate a box score, so they skip the panel and keep the number checks.
6. **A person posts it.** Approval happens on the Board, the review queue. Posting is a command someone types.

These checks have limits. A wrong single digit can equal some other true number in the same facts, and a sentence marked unverified may still be false. That is why the panel and the person come last.

## What it won't claim

<p align="center">
  <img src="cards/coverage.png" alt="Coverage windows: bWAR from 1871, Retrosheet transactions 1880 to 2009, MLB Stats API from 2010, Statcast from 2015" width="100%"/>
</p>

A claim is only as old as its source. "First Padre ever" needs data that reaches back that far. Anything from Statcast is "since 2015".

## Mistakes that changed the code

| What happened | What changed |
|---|---|
| A query with no team filter made Aaron Judge the Padres' home run leader. | A franchise claim now fails unless its subject played for San Diego. |
| The same unchanged stat came back as new every morning, because the date was part of its ID. | The date came out of the ID. Back-to-back runs went from 25 new items to 0. |
| "97 hitters" passed the number check because 97 sits inside 0.9798. | Numbers now have to match whole. |
| A test failed to find a difference, and the page said the two halves were about the same. | "The same" and "unclear" are now separate verdicts. |

The longer versions are in [DECISIONS.md](DECISIONS.md) and [docs/evaluation.md](docs/evaluation.md).

## Run it

Python 3.12 and [uv](https://docs.astral.sh/uv/). The store is a local DuckDB file, and there is no server to set up.

```bash
uv sync
uv run playwright install chromium
uv run pytest tests/
```

No data ships with the repo. To build your own database:

```bash
uv run pad init       # create padres.db
uv run pad ingest     # fill it from public sources
uv run pad coverage   # see what it can support
uv run pad --help     # everything else
```

This is the public skeleton. The tuned detectors, interest weights, voice model and historical corpus stay private. Without `private/metrics.toml` the scanner uses `examples/metrics.example.toml` and says so.

## Read more

| Start here | For |
|---|---|
| [docs/architecture.md](docs/architecture.md) | Modules, detectors, the pipeline and the Board |
| [docs/evaluation.md](docs/evaluation.md) | The gates, the referee and self-graded predictions |
| [docs/data-model.md](docs/data-model.md) | Sources, coverage and provenance |
| [docs/METHODOLOGY.md](docs/METHODOLOGY.md) | The statistics in full |
| [docs/GLOSSARY.md](docs/GLOSSARY.md) | Stats in plain language |
| [docs/ART_DIRECTION.md](docs/ART_DIRECTION.md) | Creative choices, eras and motion |
| [docs/VISUAL_LIBRARY.md](docs/VISUAL_LIBRARY.md) | Card families and panel specs |
| [VOICE.md](VOICE.md) | How it talks, and what it never says |
| [DECISIONS.md](DECISIONS.md) | Why it works this way |

Full index: [docs/README.md](docs/README.md).

## Credits

**Retrosheet:** The information used here was obtained free of charge from and is
copyrighted by Retrosheet. Interested parties may contact Retrosheet at
20 Sunset Rd., Newark, DE 19711.

Data also comes from the MLB Stats API, Baseball Savant, Baseball-Reference and
Spotrac. Player headshots and team logos are MLB's. [CREDITS.md](CREDITS.md)
lists every source, method, font and library.

Not affiliated with the San Diego Padres or Major League Baseball, and not
endorsed by them or by any data source.

All rights reserved. Published for portfolio and evaluation only; see [LICENSE](LICENSE).
