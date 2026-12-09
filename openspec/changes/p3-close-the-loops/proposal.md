# Phase 3: close the loops that have never run

Source: `docs/GAP_PLAN.md`. About a day.

## Why

Several loops exist in code and have never run. `predictions` and `post_metrics` have 0 rows, the coverage gate is off the automated paths, scout never reads the candidate table, and copy can ship without the tell audit or a full digit audit. Five voice sources disagree with each other.

## What Changes

- `daily`, `discover` and `story` call the coverage gate.
- Every `daily` run logs predictions. No July 18 backfill; the scorecard starts with the first 2027 calls.
- Scout reads `stat_candidates`.
- The tell audit runs on pasted drafts, and the digit audit covers long-form and daily copy.
- One voice source with separate tweet and long-form sections.
- Decide on live posting: build it, or keep copy and paste as the posting step.
- A changed number supersedes its card. Done in f11f8f5.

## Capabilities

### New Capabilities

- `coverage-gate`: Every automated path checks that the data can support a claim before it makes one.
- `prediction-log`: The account keeps a graded record of its own falsifiable calls.
- `copy-audit`: Every piece of copy, whatever path it took, passes the humanizer, the tell audit and the digit audit before it can ship.
- `voice-source`: One source holds the voice rules, so the prompts, the audits and the docs cannot disagree.
- `scout-leads`: Scout surfaces leads from the candidates the detectors already produced, with their novelty and dedup intact.
- `claim-supersede`: One live card per claim: a restated number retires the card it replaces.

### Modified Capabilities

None.

## Impact

`cli.py` (`daily`, `discover`, `story`), `predict.py`, `detect/leads.py`, `tweets/verify.py`, `caption.py` (`_AI_TELLS`), `app/prompts.py`, `app/results.py`, `VOICE.md`, `VOICE_LONGFORM.md`, `tweets/post.py`.
