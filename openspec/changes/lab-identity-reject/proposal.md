# Lahman claim rejections

## Why

C5 lists 25 places where the register and Lahman disagree. For 16 of them the review ([IDENTITY_REVIEW.md](../../../docs/IDENTITY_REVIEW.md), "Where the C5 error sits") found which Lahman record names an ID that belongs to someone else: 14 people whose two Lahman records share one register person although they are two people, `williwo03` (its bbref claim is wrong) and `smither02` (its retro claim is wrong). Both records take one person key, so a cross-source join would add the second person's rows to the first. An allowlist would accept that and hide it. A rejection removes the bad claim so the key is never assigned.

## What Changes

- Schema v44: `xw_lahman_rejections (player_id, claim, evidence, reviewer, reviewed_at)`, one row per Lahman player ID.
- `storage/history.py`: the Lahman ID union ignores a rejected claim, and the bbref/retro disagreement branch skips a player whose disagreement a rejection resolves.
- `study/identity_reject.py` and `pad lab identity-reject FILE.json [--write]`: dry run by default, shows the effect on C3 and C5 before anything is written.
- `identity-allow` gets one rule, `rejected_claim`, so a rejected record with no remaining key can be allowlisted with the rejection's evidence as its reason.

## Impact

Writes only `xw_lahman_rejections` (and, in a separate step, `xw_allowlist`). Expected after both: C5 falls from 25 rows to 9, and C3 passes again once the newly unmapped records are allowlisted. C5 still fails, by design: the 9 left are two register errors (`hughesa01`, `smithge05`), three one-person-recorded-twice pairs and four unresolved pairs.
