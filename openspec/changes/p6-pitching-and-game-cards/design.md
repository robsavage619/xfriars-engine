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

- Compose the start card from the three existing builders before drawing anything new.
- Detectors are registry rows where the shape allows.
- The league sample is sized for percentiles on velocity and whiff rate, the two benchmarks the cards need.

## Risks / Trade-offs

- 162 cards a year from one template will look the same fast. The designer's CONCEPT pass should plan for variation inside the fixed format.
- "Turning point" needs win probability or a rule that stands in for it. The plan does not say which.
