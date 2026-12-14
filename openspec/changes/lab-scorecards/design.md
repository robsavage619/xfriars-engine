# Design

## Baseball scorecard

`lab_scored` holds one row per method, subject and as-of date: predicted, optional interval (`lo`, `hi`), observed, and an optional subgroup label. `baseball(conn, set_id, baseline)` reports per method the rows, mean absolute error, bias, interval coverage where intervals exist, and a paired comparison with the baseline on the keys both methods scored (unmatched rows counted and dropped). The paired difference is baseline error minus method error, so positive means the method wins, with a hitter-clustered (subject-clustered) bootstrap of 2,000 resamples, seed 20261214. The public-call scorecard from `predict.scorecard` is included unchanged under `public_calls`.

## Agent contribution scorecard

`lab_agent_runs` holds one row per replayed packet and arm: accepted, novel findings, errors introduced, errors caught, decisions changed, elapsed seconds, cost, and whether the reviewer was blind. `agents(conn, min_runs=10)` reports per arm the totals, cost per accepted investigation (null with none accepted), and net value per run (novel plus caught minus introduced). Arms are ordered engine, engine_researcher, full_team. An arm with fewer than `min_runs` runs is `insufficient`; otherwise it is flagged `no_gain` when its net value per run does not exceed the arm before it, which is the charter's retire rule. A non-blind run is counted and reported, and excluded from net value.

## Journalism scorecard

`lab_journalism` holds typed events: `published_item`, `assignable_question`, `original_report`, `correction`, `understanding_check` (with passed). `journalism(conn)` reports counts per kind, corrections per published item and the understanding pass rate. It has no engagement column and reads none.

## Change protocol

`freeze_change` writes revision 1 of `lab_changes` with every field required: incumbent, candidate, input_snapshot, horizon, min_improvement, max_subgroup_degradation, calibration_limit, nominal_coverage, rollback_rule and the `set_id` the comparison will be read from. The ID hashes incumbent, candidate, snapshot and horizon. A frozen change is never edited; a changed threshold is a new revision with a reason, and an evaluation reads the revision it names. `record_gate` stores two human gates, `replication` and `editor_review`, and one data gate, `input_valid`; an `input_valid` of false means an input changed meaning, coverage broke or calibration breached, and forces `revert`.

`evaluate(conn, change_id)` pairs incumbent and candidate on the set. Rows whose as-of date is before the freeze date are the rehearsal; rows on or after it are the prospective run, which is what the verdict reads. It returns `revert` when `input_valid` is false. Otherwise it returns `promote_eligible` only when all of these hold, and `hold` with the failed ones named otherwise: at least `min_prospective` (30) matched prospective rows; the clustered 95% interval's lower bound for improvement is at least `min_improvement`; no subgroup's mean error got worse by more than `max_subgroup_degradation`; candidate interval coverage is within `calibration_limit` of nominal when intervals exist; `replication` and `editor_review` passed. A rehearsal summary is returned alongside and never decides.

## Out of scope

Calling a model, running the three agent arms, reading engagement, and recording a promotion.
