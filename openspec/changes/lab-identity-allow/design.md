# Design

## Rules

Each rule yields `(allowlist_source, source_id, rule, reason)` for IDs in `xw_unmapped`.

| Rule | Allowlist source | Matches |
|---|---|---|
| `outside_game_logs` | retrosheet | The ID is in at least one event game and every event game it is in has `game_class = 'unmatched'` |
| `umpire_only` | retrosheet | Every unmapped row for the ID is an umpire column |
| `game_log_only_lahman_known` | retrosheet | The ID is unmapped only in game logs, and `lahman_people.retroID` carries it |
| `no_id_no_major_record` | lahman_people | Neither `bbrefID` nor `retroID`, and no `lahman_batting` or `lahman_pitching` row in NL, AL, AA, UA, PL, FL or NA |
| `id_not_in_register` | lahman_people | Any other unmapped Lahman player; the reason names the IDs Lahman lists |
| `negro_league_bwar` | bwar | Every bWAR row of the ID is in NNL, NAL, NN2, ECL, NSL, EWL or ANL |
| `bwar_other` | bwar | Any other unmapped bWAR ID |

An ID matches the first rule that fits. An ID that fits none is reported and not written. `id_not_in_register` and `bwar_other` are catch-alls for a source that has a verifiable "register lacks it" cause, so they never leave an unmapped Lahman or bWAR ID unwritten; a reviewer reads those two lists first.

## Reason text

`[rule] <fact with counts and seasons>. The register has no entry for this ID. An entry stops a wrong person's rows being added to a join; it does not stop undercounting this person. Reviewed by <name> on <date>.`

## Writing

`write` skips an ID already in `xw_allowlist` with the same reason, refuses one with a different reason, and inserts the rest in one transaction. After a write the CLI runs C2, C3 and C4 and prints their status.

## Out of scope

C5, the 15 Lahman-known Retrosheet IDs' possible register matches, and any fix to the register or Lahman.
