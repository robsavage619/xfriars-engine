# Build order

## 1. Storage and packets
- [x] 1.1 Shared tuple of engine-private lab kinds and the history() filter. Schema v30. Test fresh and v29 upgrade, and that existing lab tests pass unchanged.
- [x] 1.2 Blinded packet builders for decisions and exams. Test the omissions listed in the spec and that the hash is stable.

## 2. Assessment
- [x] 2.1 Assessment record, registration rules and lineage. Test every spec scenario in the first two requirements.
- [x] 2.2 Registry read side adds assessment. Test approve, unassessed and that current is unchanged.

## 3. Sealed scoring
- [x] 3.1 seal and score with the attempts table. Test double scoring, interruption by an injected failure, premature seal and the module-level search for sealed_outcomes.

## 4. Comparison and retrieval
- [x] 4.1 config_run record and compare. Test pending, paired exclusion, null usd per accepted and no_gain on a constructed case.
- [x] 4.2 find across hypothesis_log, assessments and beliefs.

## 5. Handoff
- [x] 5.1 Docs with copyable commands. ruff, pyright, suite. State that approval is about method only and that sealing is a process control in one trust domain.
