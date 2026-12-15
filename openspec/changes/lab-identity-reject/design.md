# Design

## Table

`xw_lahman_rejections`: `player_id` (primary key, a `lahman_people.playerID`), `claim` (`bbref`, `retro` or `both`), `evidence` (text, IDs and classes only, no Retrosheet biographical text), `reviewer`, `reviewed_at`. Rows are not edited. A reversal deletes the row, and the next load restores the key.

## Effect in the views

- `_LAHMAN_IDS`: `k_bbref` is NULL when the player's claim is `bbref` or `both`; `k_retro` is NULL when it is `retro` or `both`. The rest of the union is unchanged, so a record whose other claim holds keeps that key and a record with none lands in `xw_unmapped`.
- `lahman_bbref_retro_disagree`: skipped for any player with a rejection, because the rejection is the decision that resolves the disagreement.
- Both views depend on the new table; a database without it behaves as today.

## What may be rejected

A rejection is written only for a `playerID` in `lahman_people`, with a claim the player actually has (a `retro` claim for a player with no `retroID` is refused), and with non-empty evidence. Two rows for one player are refused. Out of scope and never rejected here: `hughesa01` and `smithge05` (the register is wrong, not Lahman), pairs that are one person recorded twice, and the four unresolved pairs.

## Dry run

Prints, per proposed row, the person key before and after for each claim, then C5 and C3 counts as they would stand after the write, computed by running the two view definitions against the proposed table in a temporary connection. Nothing is written without `--write`. A write that would leave a rejected player's own person key pointing at someone else, or that does not reduce C5 by the rows it claims to resolve, is refused.

## Seed file

`private/identity_review/rejections.json` (gitignored), built from the review's class table: for each of the 14 people the record that does not match the biographical record is the one whose claim is rejected, `both` unless only one claim is wrong. The file lists IDs, claims and a class label, nothing from the biographical file.

## After the write

`identity-allow` then covers the newly unmapped records through `rejected_claim`, with the rejection's evidence in the reason. C3 passes again only after that step.

## Out of scope

Register corrections, the unresolved pairs, and any change to how `xw_ambiguous` is defined for other kinds.
