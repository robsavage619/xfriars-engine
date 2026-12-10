# Tasks

## 1. 7a Queue

- [x] 1.1 Rank Desk and Triage from `stat_candidates` on the three scores: `app/queue.py` + `GET /api/queue`; surprise and relevance from interest.py, reliability from learned detector multiplier
- [x] 1.2 Show the scores on each lead: Triage chips and Desk top-lead lane show the three scores
- [x] 1.3 Keep shipped and rejected claims out: claim_key match against rejected/shipped candidates, so a re-detected claim stays out
- [x] 1.4 Report ship rate: posted drafts / surfaced candidates, on Desk and Triage

## 2. 7b Prompts

- [x] 2.1 Add league comparison, sample size, caveats and past posts to dive and draft prompts: `_context_block` in app/prompts.py; facts and review-packet only, missing items stated as missing
- [x] 2.2 Read voice rules from the single source: draft and dive prompts embed `voice.block('tweet')` from `VOICE.md`; pasted drafts get the tell and post-shape advisory gates (`app/results.py`) from the same file

## 3. 7c Rejections

- [x] 3.1 Ask for a reason on reject: RejectReason picker in Triage and Drafts; API validates against REJECT_REASONS; columns via COLUMN_MIGRATIONS
- [x] 3.2 Read reasons in `pad learn`: taste reasons count against the shape, data reasons are skipped; report lists counts
- [x] 3.3 Test: a recorded reason changes the next ranking: tests/test_queue.py, red-green (bad_data flipped to taste fails it)

## 4. 7d Provenance

- [x] 4.1 Show sources and through date on every draft: `sources` and `through` on /api/drafts, shown on each draft
- [x] 4.2 Refuse approval of a draft with no source: approve returns 422 with no source_table in provenance; button disabled
