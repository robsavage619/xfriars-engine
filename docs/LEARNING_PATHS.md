# Who owns what in the learning and research code

Read-only map, 2026-12-15, from the code at `6498ca9` and the schema. Nothing here changes behavior. Writers were found by searching for `INSERT`, `UPDATE` and `DELETE` on each table.

## The five jobs and who does them

| Job | Code that does it | Table it writes | CLI |
|---|---|---|---|
| Rank candidates by learned priors | `learn/run.py` | `learned_priors`, `learning_runs` | `pad learn run` |
| Test a forecast change against an incumbent | `learn/lab.py` (`evaluate`, exams) and `study/scorecards.py` (`evaluate`, frozen changes) | `lab_events` (exam, resolution); `lab_scored`, `lab_changes`, `lab_change_gates` | `pad learn record`; `pad lab scorecard`, `change-*` |
| Decide to promote a change | `learn/lab.py` (`Review`, promote or rollback) and `study/scorecards.py` (`promote_eligible`, which promotes nothing) | `lab_events` (review) | `pad learn record`; `pad lab change-evaluate` |
| Compare agent configurations | `study/review.py` (blinded assessments, `compare`), `study/scorecards.py` (`agents`), `learn/lab.py` (arm roles `no_agents`, `no_memory`) | `lab_events` (assessment, config_run); `lab_agent_runs` (CSV import only) | `pad review ...`; `pad lab scorecard` |
| Record a decision | `study/decisions.py` (decision records) and `study/registry.py` (replay verdicts) | `lab_decisions`, `lab_decision_links`; `lab_events` (decision), `decision_dependencies` | `pad lab decision-*`; `pad study register` |

Job 1 is separate: it only reorders the queue, promotes nothing and never feeds the other jobs. The overlap is in jobs 2 to 5.

`lab_events` is written by three modules (`learn/lab.py`, `study/registry.py`, `study/review.py`) under different `kind` values, so one table holds three unrelated record types. Four modules (`study/registry.py`, `study/replay.py`, `study/review.py`, `study/series.py`) import the private helper `_unique` from `learn/lab.py`, and four (`research/ledger.py`, `study/replay.py`, `study/review.py`, `study/series.py`) import its `Record` and `Text` types, so the "learning registry" is also the shared model base.

## Where they disagree

**Two promotion standards.** The same synthetic data (40 independent cases, the candidate better by 0.05 on every case, no noise) gives different verdicts:

| Path | Method | Verdict |
|---|---|---|
| `lab.evaluate` | Hoeffding bound with Bonferroni over arms, one block per case | `inconclusive` (lower bound -0.42) |
| `scorecards.evaluate` | Bootstrap interval over subjects, plus gates | `promote_eligible` (lower bound 0.05) |

These values were measured before 2026-12-21, when `lab.evaluate` was changed to scale its bound by how far each case's two forecasts can differ. The toy case exaggerates the gap, because zero noise collapses the bootstrap interval. The point is qualitative: the two use different intervals, different minimums, and different required controls. `lab.py` demands an independent reviewer, replications, and `no_agents` and `no_memory` arms before it accepts a promotion. `scorecards.py` demands two human gates and a prospective sample of 30. Neither calls the other, so a change can be eligible under one and unpromotable under the other.

**Two decision registers.** `study/decisions.py` stores four-section decision records keyed by question and deadline. `study/registry.py` stores replay verdicts with an expiry and dated evidence dependencies. `decisions.link` accepts the kinds `roster_board`, `dossier`, `scorecard` and `article`, not a registry decision, so nothing ties the two registers together.

**Three ways to compare agent setups.** `study/review.py` (`compare`, blinded packets), `scorecards.agents` (`lab_agent_runs`) and the arm roles in `learn/lab.py` each define "does the agent add value". `lab_agent_runs` has no writer except a CSV import, and ADR-017 keeps model calls out of the Studio, so that table cannot fill in normal operation.

**Overloaded names.** `evaluate` is a function in both `learn/lab.py` and `study/scorecards.py` with unrelated signatures and return shapes. "Learning" covers the ranking priors, the research record and the promotion path.

## What a promotion would take today

Neither path governs a deployment. `Review(promote)` is a record: its registry only reaches the monthly `inbox/intelligence_YYYY-MM.json`, and nothing reads it to choose a model. `promote_eligible` is only printed by `pad lab change-evaluate`. So "one authority" would govern a record, not an action.

Promotion under `learn/lab.py` is also out of reach for a plain forecast comparison. `record()` refuses `Review(promote)` unless the exams carry `no_agents` and `no_memory` arms, and `Exam` needs every arm to have a distinct version. A deterministic point forecast with no agents has no honest control arms. It needs two resolved exams with non-overlapping windows, each `improved` at a lower bound above `minimum_gain`. The bound uses how far apart each case's two forecasts can be. In simulation, a true .05 gain against a .02 minimum was confirmed 2% of the time at 40 cases, 9% at 160, 71% at 640 and 92% at 1,000. A season has far fewer cases than that, so a yes in 2027 is unlikely.

Requiring both standards would apply the stricter one, which today means no promotion is possible. If that is the intent, say so. If not, the choice below has to be made first.

## Options (none applied, none recommended yet)

1. `learn/lab.py` as the only authority, with `Review(promote)` changed so agent and memory controls are required only when an exam uses agents or memory.
2. `study/scorecards.py` as the only authority for forecast changes, with `lab.py` kept for beliefs and exams that use agents or memory.
3. Defer the choice until a real candidate exists. No promotion can happen before 2027 outcomes, so this costs nothing today and avoids a policy set without a measured sample size.

To decide between them, take one real candidate and its expected sample size, run both evaluators on it, and see whether each could ever return a positive verdict.

## Not needed for the first research cycle

The two decision registers, the three agent comparisons, the shared `evaluate` name and the shared types in `learn/lab.py`. A forecast study scored through `lab_scored` does not touch them. Fix them when one of them blocks a real record.
