# Question intake, revisions and the scheduling queue

## Why

The [charter](../../../docs/RESEARCH_LAB.md) says every question gets a stable identity, every proposal names what would prove it wrong, the dossier carries a fixed set of fields that are appended and never edited, and a deterministic rule picks what to study next. Today none of that exists: `study_dossiers` holds frozen decompositions with no question identity, no belief history and no queue. Plan step R2.

## What Changes

- Schema v39: `lab_questions` (append-only revisions), `lab_question_aliases`, `lab_queue_log`.
- `study/questions.py`: `question_id`, `propose`, `revise`, `alias`, `search`, `queue`.
- `pad lab question-add FILE.json`, `question-revise ID FILE.json`, `question-search`, `question-queue`.

## Impact

Nothing reads these tables yet; R3 (decision record) and R4 (scorecards) will. No model is called, nothing is scored, and the queue only orders work. The 72-hour "imminent" window applies to rehearsal questions only, as the charter says; every other question is never imminent.
