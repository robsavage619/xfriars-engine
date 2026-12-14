# Decision record with one immutable ID

## Why

The [charter](../../../docs/RESEARCH_LAB.md) wants one decision ID that follows a call through the roster board, the dossier, the scorecard and any published article, with each update pointing to its predecessor, and four records behind every recommendation (decision at cutoff, forecast per alternative, challenge and verdict, resolution). Today only the bullpen replay has revisions (`study/registry.py`, keyed by its own `case_id`), and nothing ties a call to a lab question, a forecast per alternative or a scoring rule frozen before the outcome. Plan step R3.

## What Changes

- Schema v40: `lab_decisions` (append-only revisions) and `lab_decision_links`.
- `study/decisions.py`: `open_decision`, `add_section`, `invalidate`, `link`, `check`, `show`.
- `pad lab decision-open FILE`, `decision-add ID SECTION FILE`, `decision-invalidate ID REASON`, `decision-link ID KIND REF`, `decision-check`.

## Impact

The bullpen registry is unchanged and keeps its own case IDs. This record is for new calls (a trade, an extension, a callup) and references lab questions by `question_id` (R2) and evidence by `evidence_manifest` IDs. Nothing calls a model or recommends anything; it stores and checks what a person or later tool supplies.
