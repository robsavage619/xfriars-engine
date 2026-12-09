# Phase 9: one piece, two readers

Source: `docs/GAP_PLAN.md`. Sized with phase 8, since most of it is what the phase 8 pages hold.

## Why

A casual fan and a stats reader want different things from the same piece. Every piece should be written at three depths so the reader stops where they like: a plain verdict with one number and its rank, what the stat means, and the sample, control and query behind it.

## What Changes

- A glossary entry for every metric a card can show.
- The site export carries the verdict, the gloss and the proof for each card.
- A cutting room page of candidates the engine declined to post, with the reason for each.
- Percentile bars on player pages.

## Capabilities

### New Capabilities

- `glossary-coverage`: Every stat a card can show has a plain-language gloss.
- `story-depths`: Each piece is published at three depths: the verdict, the gloss and the proof.
- `cutting-room`: A public page of what the engine found and chose not to post, and why.
- `player-percentile-bars`: Player pages show the percentile bars fans already know how to read.

### Modified Capabilities

None.

## Impact

`glossary.py`, the phase 8 exporter, `build_caption` and `first_reply`, the `pad boring` reject reasons, the site's player and story pages. The card version of the percentile bars is in progress in `render/poster.py` and `card_poster.html.j2`, uncommitted as of 2026-12-09.
