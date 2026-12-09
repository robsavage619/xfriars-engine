# Design

## Context

`build_caption`, `first_reply`, `glossary.explain` and `facts_json` already produce most of this. `glossary.explain("xwoba", 0.314)` returns a clean two-sentence gloss and `glossary.explain("ops", 0.612)` returns nothing.

## Goals / Non-Goals

**Goals:**

- A reader can go from verdict to proof on one page.
- No card shows a stat the glossary cannot explain.

**Non-Goals:**

- Testing on readers before there is engagement data.

## Decisions

- The measure is how many readers go from the verdict to the proof, per post, once `post_metrics` has rows.
- The card and the site share one percentile ramp so the two look like the same account.

## Risks / Trade-offs

- Nothing here has been tested on readers.
- Prior art for the cutting room page has not been searched.
- Publishing rejects exposes candidates that failed a guard. Each needs its reason shown so a reject does not read as a claim.
