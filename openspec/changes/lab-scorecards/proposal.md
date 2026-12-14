# Scorecards and the production-change protocol

## Why

The [charter](../../../docs/RESEARCH_LAB.md) keeps three separate scorecards (baseball, agent contribution, journalism) because "good prose cannot compensate for a losing model", and a protocol for production changes: freeze the incumbent, candidate, snapshot, horizon, minimum useful improvement, allowed subgroup degradation and rollback rule; rehearse on historical dates; run both prospectively; promote only after independent replication and an editor-approved review. Today `predict.scorecard` scores the public calls only, and forecast rehearsal reports one comparison with no frozen threshold. Plan step R4.

## What Changes

- Schema v41: `lab_scored`, `lab_agent_runs`, `lab_journalism`, `lab_changes`, `lab_change_gates`.
- `study/scorecards.py`: `baseball`, `agents`, `journalism`, `freeze_change`, `record_gate`, `evaluate`, `load_csv`.
- `pad lab scorecard-load TABLE FILE.csv`, `scorecard baseball|agents|journalism`, `change-freeze FILE.json`, `change-gate`, `change-evaluate`.

## Impact

`evaluate` can only answer `hold`, `revert` or `promote_eligible` and names every failed criterion. It never promotes anything; promotion stays a person's act recorded outside this tool. No model is called. The agent scorecard stays empty until a replay of the three arms is recorded, and the journalism scorecard never reads engagement.
