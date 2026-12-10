# Tasks

## 1. Gates

- [x] 1.1 Call `can_support` in `daily`, `discover` and `story` (`daily`, `discover`, `story-infographic` through `gate_lenses`; funk story through `STORY_NEEDS` + `unsupported`, `tests/test_gate_and_daily_log.py`. Note: `pad story --kind funk` is unreachable, the infographic command registers the same name `story` and wins)
- [x] 1.2 Re-audit which paths still skip the referee and the digit gates (2026-12-09. Full gates: paste-back and `pad draft ingest` -> digit + scope + verify, referee on approve. Closed here: Studio caption edit now runs the scope guard (`tests/test_desk_api.py`); CLI ingest now runs the tell and humanizer checks. Open, needs a ruling: Board cards from `daily`, `pad story` and `live card` never meet the referee (packets are keyed on drafts, cards are angles); `daily` first reply is not digit audited (its gloss carries benchmark numbers that are not in the angle's stats); spatial renders (`spray`, `hotcold`, `rolling`, `swingtake`, `batspeed`, `hr-spray`, `launch`, `arsenal`, `zone`, `release`) and the funk story skip referee, coverage and reconcile; articles get the digit audit but no scope guard or referee; `live card` is unreconciled by design; a Board caption humanized outside the pipeline is never re-audited)

## 2. Predictions

- [x] 2.1 Log predictions on every `daily` run (`tests/test_gate_and_daily_log.py`; the `predictions` table has 0 rows until the first `daily` run after 61860af)
- [x] 2.2 Grade matured calls on every `daily` run (`grade_predictions`, `tests/test_daily.py`)

## 3. Scout

- [x] 3.1 Point scout at `stat_candidates` (`tests/test_leads.py`; a shipped, rejected or superseded claim is not surfaced)

## 4. Copy

- [x] 4.1 Add the tell audit to draft ingest (advisory: flags and does not reject, `tests/test_results.py`)
- [x] 4.2 Extend the digit audit to long-form and daily copy (`longform/render.py`, `daily.py`)
- [x] 4.3 Check each digit against the fact it states (`digit_audit` claim check: a number with a claim word beside it fails when the facts hold it only under other named claims; ordinals are now audited too; `daily` facts keyed by stat; `tests/test_verify.py`; 0 false hits on 307 stored headlines)
- [x] 4.4 Enforce humanize first, audit second (the humanizer is a skill with no code hook, so the order is checked by declaration: draft and dive contracts carry `"humanized"`, and paste-back and `pad draft ingest` flag unmarked copy, advisory like the tell audit; `advisory_gates`, `tests/test_results.py`. `daily` captions are engine-built and queue on the Board with no humanize step; see 1.2)

## 5. Voice

- [x] 5.1 List every conflict across the five sources and get a ruling on each (closing question ruled 2026-12-09: allowed, not required; `VOICE.md`, `docs/CAPTIONS.md` and `caption.py` now agree; the other 15 ruled 2026-12-10 in `docs/VOICE_CONFLICTS.md`)
- [x] 5.2 Merge into one source with tweet and long-form sections
- [x] 5.3 Point `app/prompts.py` and `caption.py` at it

## 6. Posting

- [ ] 6.1 Decide: build live posting or keep copy and paste

## 7. Supersede

- [x] 7.1 Supersede on the same claim key, including dull and unfunded restatements (f11f8f5)
- [x] 7.2 Keep one card per claim in a batch (f11f8f5)
