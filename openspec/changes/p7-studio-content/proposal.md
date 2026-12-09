# Phase 7: better content from the Studio

Source: `docs/GAP_PLAN.md`. About two days, after phases 1 to 3.

## Why

The Studio runs the pipeline, and little in the plan so far makes what comes out of it more interesting. Nothing measures the share of queued leads that get shipped.

## What Changes

- One ranked queue for the Desk and Triage that shows why each lead ranks.
- Dive and draft prompts that carry the context a writer needs.
- Rejecting a draft asks for a reason, and `pad learn` reads it.
- Every draft shows its data sources and through date.

## Capabilities

### New Capabilities

- `lead-queue`: One ranked list of leads that explains its own ranking and does not repeat itself.
- `prompt-context`: Prompts arrive with the comparison, sample and history a writer would otherwise copy in by hand.
- `rejection-learning`: A rejection teaches the ranking something.
- `draft-provenance`: Every draft says where its numbers came from and how current they are.

### Modified Capabilities

None.

## Impact

`board.py`, `studio/` (Desk, Triage, Drafts), `app/prompts.py`, `app/results.py`, the learning module behind `pad learn`.
