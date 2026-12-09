# Design

## Context

`build_arsenal`, `build_zone` and `build_release` already exist and are verified on real data. The per-game card is a new composite. Every new visual goes through the dataviz-designer: CONCEPT, READBACK, REVIEW.

## Goals / Non-Goals

**Goals:**

- A repeatable post after every game.
- Pitching coverage on par with hitting.

**Non-Goals:**

- A pitch-quality model. A Stuff+ equivalent needs spin, extension and a league training set; add one only if the cards show the need.
- ABS challenges and swing path. They are new data sources and belong in a later phase.

## Decisions

- The start card is the designer's form 2: a catcher's-view zone with one mark per swing, per-pitch rows showing this start's average mph against the pitcher's own earlier starts, and whiffs as small counts. It departs from composing `build_arsenal`, `build_zone` and `build_release`, because `build_zone` is season-wide and has no per-swing marks.
- League percentiles (task 1.3) and the movement and release panels are left off the card on purpose. The data stays ingested; the card does not use it.
- The velocity baseline uses earlier Padres starts only, so a start is never compared with games that came after it (no look-ahead).
- The pitcher's line comes from the boxscore into `player_game_logs`, which stores generic JSON. This follows that table's existing convention and departs from `player_game_batting`, which is a typed table. The table existed and was empty, so the line went there. A typed table is the move if we need to query columns of the line directly.
- Detectors are registry rows where the shape allows.
- The league sample is sized for percentiles on velocity and whiff rate, the two benchmarks the cards need.

## Risks / Trade-offs

- 162 cards a year from one template will look the same fast. The designer's CONCEPT pass should plan for variation inside the fixed format.
- "Turning point" needs win probability or a rule that stands in for it. The plan does not say which.
