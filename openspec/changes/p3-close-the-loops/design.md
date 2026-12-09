# Design

## Context

`can_support` is called by `pad coverage --can` and one scanner check. `detect/leads.py` never reads `stat_candidates`. The paste-back path never runs the tell audit. `VOICE.md` says not to ask questions and the caption audit flags a post without one. The June 21 article's calls are covered in the plan and are not regraded here.

## Goals / Non-Goals

**Goals:**

- Each loop runs at least once end to end.
- No copy path skips an audit.

**Non-Goals:**

- Recording engagement. It needs posts first, then a Studio form.
- Backfilling predictions from July.

## Decisions

- Open decision: live posting. `tweets/post.py` raises on `--live`. Either build it or declare copy and paste the posting step and remove the flag. The plan leans manual: phase 5 says posting stays manual.
- Open decision: each voice conflict gets a ruling from Rob before the sources are merged. The merge does not pick winners.
- The supersede work shipped in f11f8f5 and is recorded here so the spec exists.

- Most of this change shipped on 2026-12-08 in 61860af and f11f8f5. Tasks were checked against the code, the tests and the database on 2026-12-09.
- The tell audit on pasted drafts is advisory by design, the same as for `daily` captions. The spec first said reject; it now matches what shipped. Say if a tell should block a draft.
- Still open: the one-pass re-audit of paths that skip the referee and digit gates, the claim-by-claim digit check (the audit still checks only that a number appears somewhere in the facts), humanize-before-audit order, the voice merge (`VOICE.md` still says "Don't ask. Tell." while the caption audit requires a closing question), and the live posting decision (`--live` still raises).

## Risks / Trade-offs

- Tightening the digit audit to check a number against its claim will fail copy that passes today. Expect a round of fixture updates.
- The gate-enforcement audit from July has not been repeated; other paths may still skip the referee and digit gates.
