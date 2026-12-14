# Design for the availability freeze

## Rules

A freeze runs for one `game_date` at a `cutoff` time that must be no later than now and no earlier than the start of that game date minus 12 hours. A freeze for a date whose games have finished is refused, because the information would be hindsight.

Clubs: every club with a row in `game_schedule` on `game_date`. Pitchers: players with position code `P` on the club's newest 40-man snapshot captured at or before the cutoff. A club whose 40-man or active snapshot is missing or older than 30 hours is recorded as `club_unverified` and gets no per-pitcher states.

## States, first matching rule

1. **confirmed_unavailable, injured_list.** An open D4 absence episode, known by the cutoff (`basis='known'`), for the pitcher.
2. **confirmed_unavailable, not_on_active_roster.** On the 40-man snapshot but absent from the newest active snapshot captured at or before the cutoff. Source: that snapshot.
3. **confirmed_available.** Needs an attributed report that the pitcher is available. None is ingested, so no row has this state yet. The code path exists as an `available_reports` argument and is tested, so the first source can plug in.
4. **unknown, active_roster.** On the active roster with no absence. Being active is not evidence of availability.

## Prior workload

From `statcast_all_pitches` for dates before `game_date`: pitches on each of the previous 3 days, appearances and pitches in the previous 7 days, days since last appearance. Role is `reliever` when the pitcher started none of his games in the previous 30 days and appeared at least once, `starter` when he started any, `unused` otherwise. A start means he threw the first pitch for his side in a game (earliest at-bat of the game for his team's half). Workload is dated by the game date, so a later load cannot change a frozen row.

## Storage

`availability_freezes (freeze_id, game_date, club_id, player_id, state, reason, source, source_observed_at, cutoff, role, pitches_d1, pitches_d2, pitches_d3, appearances_7d, pitches_7d, days_rest, frozen_at)`. Primary key `(game_date, club_id, player_id, frozen_at)`; append only. A second freeze for the same date adds rows, and the report reads the newest freeze at or before the first pitch of the day's earliest game, which is what a replay would have had.

## Report

By club and role: pitchers, confirmed available, confirmed unavailable, unknown, verified fraction (confirmed over all) and the clubs left unverified. Also the share of dates where each club has a fresh snapshot.

## Known limit

`game_schedule` carries no first-pitch time, and its status can be stale, so the freeze cannot prove its cutoff precedes a given game. The 11:00 job runs before most first pitches but not a morning getaway game. A replay must use only freezes whose cutoff is earlier than that game's first pitch from the live feed, and drop the rest as unfrozen. Storing first-pitch times is a separate change.

## Out of scope

Club pregame notes ingest, bullpen warm-up observation, and any replay that consumes the freeze. Grading against independent verified statuses needs the first of those.
