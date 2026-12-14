# Absence history

## Why

Step D4 of the [plan for what is left](../../../docs/RESEARCH_LAB_PLAN.md): the charter ranks absence history first among the data to get, and D7 (the pregame reliever availability freeze) needs it. The lab holds 812,240 dated league transaction legs, and 123,383 of them are injured-list, disabled-list, special-list or rehab actions for 19,684 players, 2010 to 2026. Nothing turns those legs into episodes.

Reading the wording on the iMac found the following:

- The text is regular: "placed X on the N-day injured list [retroactive to DATE]. Injury text.", "activated X from the ...", "transferred X from the A list to the B list", "sent X on a rehab assignment to ...".
- The feed carries minor-league clubs (ACL, AZL and affiliates) alongside the 30 MLB clubs, so an episode needs a level.
- 11,004 placements are retroactive. The onset date is in the text, not in the effective date.
- Wording moves: "disabled list" before 2019, "injured list" after, "10 day" without a hyphen in a few, a full-season injured list in the minors, and special lists (bereavement, paternity, restricted, family medical emergency).
- A recall can carry a placement in the same leg.

## What Changes

- `study/absence.py`: `classify(leg)` and `episodes(conn, as_of, basis)`, where `basis` is `dated` (what had happened by the date) or `known` (what the lab had observed by the date). No default for either argument.
- `pad lab absence-check [--as-of DATE]`: classification coverage and every anomaly, by count and sample.
- No new table and no schema bump. Episodes are computed from the immutable legs, so any as-of date gives its own answer.

## Impact

One module, one CLI verb, tests. The transaction archive and its readers are unchanged. D7 consumes `episodes` when it is built.
