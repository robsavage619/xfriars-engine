# Build order

- [ ] 1.1 `plan` and the plan hash. Test cutoff spacing, the 30-days-left rule, 2020 refusal, hash stability.
- [ ] 1.2 Cohort, league means and the three forecasts. Test the 100-PA edge, the 220-PA midpoint, the missing-estimate block.
- [ ] 1.3 Outcomes and scoring. Test the window bounds, zero opportunity, and that later rows change nothing.
- [ ] 2.1 `summarize`: paired differences, clustered interval, weights, season and window breakdowns, attrition. Test a hand-computed case and seed stability.
- [ ] 2.2 `pad lab rehearse-forecast` with a provenance run.
- [ ] 3.1 Run on the iMac for all nine seasons. Record the report in the docs without declaring a winner.
- [ ] 4.1 Ruff, pyright, full suite against the 22-test baseline, docs, commit. Mark R1 in the plan as built.
