# Forecast rehearsal

## Why

Step R1 of the [plan for what is left](../../../docs/RESEARCH_LAB_PLAN.md), from the charter's "Forecast validation before roster simulation". The charter's question: given the same playing time and regression toward average, does expected production (xwOBA) improve forecasts of a hitter's next 30 days enough to change whom we investigate?

The earlier screen used whole-season aggregates and a grader that reads cumulative numbers whenever it runs, so it answered a different question. The charter says to rehearse in winter on completed seasons, and it needs no new data: the plate appearance views from D6 already pass their checks for 2015 to 2026.

## What Changes

- `study/forecast_rehearsal.py`: `plan` (cutoff dates from opening day, fixed before any outcome is read), `rehearse` (cohort, three frozen forecasts, scoring on new plate appearances only) and `summarize` (paired errors, clustered intervals, year and window breakdowns, attrition).
- `pad lab rehearse-forecast [--out PATH]`: runs seasons 2016 to 2025 except 2020, prints a JSON report, and records a D2 provenance run with the plan hash.
- Every window is labeled exploratory. The command registers nothing and declares no winner.

## Impact

One module, one CLI verb, tests. No schema change and no new table. Deciding the useful-improvement threshold and the confirmation test (charter steps 4 and 5) stay separate and wait on this report.
