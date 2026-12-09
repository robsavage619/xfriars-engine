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

## Risks / Trade-offs

- Tightening the digit audit to check a number against its claim will fail copy that passes today. Expect a round of fixture updates.
- The gate-enforcement audit from July has not been repeated; other paths may still skip the referee and digit gates.
