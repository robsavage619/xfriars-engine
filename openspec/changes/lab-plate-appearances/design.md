# Design for plate appearances

## Derivation

`league_plate_appearances` keeps, for each (game_pk, at_bat_number), the row with the highest pitch_number when its `events` is not null. Columns: game and date, season, game type, at-bat number, batter, pitcher, `stand`, `p_throws`, inning and half, home and away team, `batting_team` (away on the top half), outs, `events`, the last pitch's description, `woba_value`, `woba_denom`, `estimated_woba_using_speedangle`, launch speed and angle.

`is_pa` is false for `truncated_pa` only. `is_ab` is false for walk, intentional walk, hit by pitch, sacrifice fly, sacrifice bunt, their double-play forms, catcher interference and `truncated_pa`. An at-bat with no event on its last pitch is not in the view; the check counts it as incomplete.

`league_hitter_days` groups the appearances by batter and game date: PA, AB, H, 2B, 3B, HR, BB (with IBB), HBP, SO (with strikeout double plays), SF, SH, `woba_num` and `woba_denom`. The denominator is Statcast's own `woba_denom`, not a recomputed one.

Known-at is not stored per row. A replay asks `known_run("baseball-savant/league-pitches-append", as_of)` for the coverage the lab held. Days loaded by the historical backfill have no such run and are retrospective.

## Check

For a season, optionally through a date:
1. **Games.** Scheduled regular-season games with status `F` and a date on or before `through`, compared with distinct `game_pk` in the pitches, by ID. Lists missing and extra games and counts games per club. A missing game cannot be offset by a duplicate or an extra one.
2. **Duplicates.** Pitch rows beyond one per (game_pk, at_bat_number, pitch_number).
3. **Incomplete.** At-bats without an ending event, counted, with a sample.
4. **Ending events.** Rows with an event on a pitch other than the last of its at-bat.
5. **Reconciliation.** Derived PA, AB, H, 2B, 3B, HR, BB, SO per batter against `player_season_batting` summed over teams. The derived side is cut at the official data's ingest date minus one day, so an in-season check compares like with like. Reports players compared, players matching exactly, league totals on both sides, the summed absolute difference per stat, and the ten largest player differences.

`fail` is true on a missing or extra game, a duplicate, or a league PA total differing from the official by more than `PA_TOLERANCE` (0.1 percent as first set; the first iMac run is recorded in the docs and the figure is revisited there, not tuned silently).

## Append check

After `run_append`, for the appended days: every `F` regular-season game on the schedule has pitches (`games_complete`), and no key repeats (`no_duplicates`). A day with pitches and no schedule rows is `unverifiable` and fails the check, so a stale schedule cannot pass quietly.

## Out of scope

xwOBA completion for non-batted-ball appearances, per-row known-at, and retiring the tracked player feeds (charter C9).
