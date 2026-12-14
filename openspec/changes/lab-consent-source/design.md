# Design for the consent source

## Entries

`record(conn, player_id, term_kind, state, source, evidence, valid_through=None, now=None)` appends a row. `confirmed_none` and `confirmed_present` need a non-empty source and non-empty evidence (a quote, a link or a figure with its date). `unknown` may be recorded to retract an earlier entry. `recorded_at` is when this lab wrote the row, never an earlier date, so a replay of a past decision cannot see an entry written later, as with every other lab table.

If the newest unexpired entry is confirmed and the new one confirms the opposite state, the new row is stored as `disputed`, its evidence names both sources, and the call reports the conflict. `disputed` blocks like `unknown`.

## Reading

`consent_state(player, term, as_of)` takes the newest entry recorded at or before `as_of`. If that entry has a `valid_through` earlier than the `as_of` date, the answer is `unknown`. It never falls back to an older entry.

## Derived rule: ten_and_five

`derive_ten_and_five(conn, trade_lab_db, now)` opens the Trade Lab database read-only and takes the newest `bref_contract_players` snapshot per player. For a player with `service_time` below 9.5 it records `confirmed_none` for `ten_and_five`, source `rule:cba_ten_and_five_requires_10_years_service`, evidence `service_time=X on <as_of>`, and `valid_through` the first day of March after the earliest season in which he could reach 10 years, counting at most one year of service per season. A player at 9.5 or more, or with no service time, is left unknown and counted. A player already holding a fresh entry with the same state is skipped, so the command is idempotent. The 5-years-with-one-club condition is never needed for this direction. For 10 or more years of service the rule cannot say, and nothing is recorded.

## Imports

`import_csv` reads `player_id,term_kind,state,source,evidence,valid_through`. Any invalid row rejects the whole file and reports the line numbers. No row is written until every row passes.

## Summary

`summary(conn, as_of)` counts, per term, the players in each state and the entries by source, plus how many entries have expired. The Padres 40-man count by term comes from the newest roster snapshot.

## Out of scope

Fetching clause lists from any site, inferring a clause from salary or years, and the 5-consecutive-years test for players with 10 or more years of service.
