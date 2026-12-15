# Identity review: checks C2 to C5

Read-only review on the iMac database on 2026-12-14, with the register pinned at 836c6e8. Per-ID evidence (names, games, leagues, register look-alikes) is in `private/identity_review/` and is not committed. Nothing was written to `xw_allowlist`.

## Result in one line

Every unmapped ID in C2, C3 and C4 belongs to a Negro League era player or game, with two exceptions that are single rows. The register has no entry for them. C5 is different: it holds 25 real conflicts, 21 of which put two Lahman records on one person, at least 9 of them two different people.

## C2: 359 Retrosheet IDs (75,218 rows)

| Group | IDs | Evidence |
|---|---|---|
| Every event game is outside the game-log leagues, and every club resolves to a Negro League club of 1920 to 1948 | 124 | Each of their games is unmatched to a game-log game, and the home club maps to NNL, NAL, NN2, ECL or similar in `xw_team_season` |
| Every event game is outside the game-log leagues, and at least one club does not resolve | 220 | 1949 games (135 games, 45 IDs) and East-West All-Star games from 1950 to 1961 (93 IDs, home codes ASE and ASW) make up most of the unresolved clubs; a few are 1903 and 1926 clubs |
| Every event game is outside the game-log leagues, other | 13 | Independent clubs |
| In no event game | 2 | `meltd901` is the home plate umpire of one 1978 game log row. `spenu101` is the third batter in one 1872 game log row, and Lahman's `spenc01` carries it |

So 357 of 359 appear only in event games that match no game-log game, which is the scope Rob set on 2026-12-12: play-by-play claims cover game-log leagues only. Fifteen of the 359 are known to Lahman through `retroID`, all Negro League players. 187 have a register ID that shares its first five characters (a surname stem and first initial) with a different suffix. Whether any of those is the same person renumbered needs Retrosheet's biographical file, which this database does not hold, so no cause is final for them.

What the data cannot say: that the 220 unresolved-club IDs are Negro League players. Only the club codes say so. The reason I would write for them is the verifiable one, event games outside the game-log leagues.

## C3: 828 Lahman IDs

799 have neither a `bbrefID` nor a `retroID`. Every one of them either played in a Negro or independent league (NAL, NN2, NNL, IND, WES, EAS, ECL, NSL, NAC, EWL, ANL, INT) or has no batting or pitching rows (47, the executives with `99` IDs). None played in the NL or AL. 226 of the 799 share a name and birth year with someone in the register, but a name and a birth year is not an identity, and nothing here links them.

29 have an external ID the register lacks. 27 are Negro League players or executives, plus `spenc01` (1872) and `stantha01` (1900). For 13 of them Lahman itself links the `bbrefID` and `retroID` of one player, which is an identity edge the register does not use.

The data model notes say these 828 are "all 1872 to 1900". That is wrong. `first_season` and `last_season` come from `year(debut)`, which is empty for 799 of them. The 1872 to 1900 span belongs to the few with a debut date.

## C4: 113 bWAR IDs (160 rows)

All 113 are Negro League rows (NNL 43, NAL 22, NN2 19, ECL 15, NSL 9 and a few multi-league), 1920 to 1948, except `spenc01` (1872). 97 carry an `mlb_id` in the 8xxxxx range that MLB issued to Negro League players, and none of the 97 is in the register. 12 of the 113 are also in Lahman by `bbrefID`.

## C5: 25 conflicts, none auto-fixable

Four Lahman players whose `bbrefID` and `retroID` name two different register people. Three differ by birth year or first name (Hughes 1910 against 1906, Smith 1908 against 1899, Smith 1911 against 1916), so Lahman has joined two people. The fourth, `williwo03`, resolves by `bbrefID` to an undated "W. Williams" and by `retroID` to Woody Williams, born 1918, and is probably one person.

21 people with two Lahman IDs. On the dates and first names alone, 10 look like different people sharing one external ID (a 1952 and a 1891 Bob McClure, a 1957 and a 1901 Eddie Miller, a 1884 and a 1923 Charley Hall), 4 look like one person recorded twice (Chino and Charlie Smith, Tom Turner, Frazer and Frazier, the two Roy Williamses), and 7 lack a birth year on one side. That sort is crude: John Kelly and Honest John Kelly, both born 1859, fell into the first group by first initial and are one person. Where the register has merged two different people, a claim that joins that person to Lahman would add both people's rows. I did not decide any of them.

C5's rule is "empty", so it cannot pass while any of these exist, and there is no allowlist for it.

## What is safe to allowlist and what is not

The referee found that the release lookup read ambiguities only under the cohort's own source, so a Statcast or Retrosheet cohort would have mapped a person that Lahman merges. Fixed on 2026-12-14: the lookup now marks a person ambiguous when any ambiguity row touches them, whatever source the row is filed under (the 25 rows touch 29 people on the iMac), with tests for all four kinds of row. The Padres 40-man cohort is unchanged: 38 mapped, 2 unseen.

An allowlist entry makes C2, C3 or C4 pass for that ID. It does not make a claim about that person safe: the release check's per-person lookup (R5) still reports an unmapped ID as excluded, and it fails the release until someone accepts it. The only code that asks for the cross-source capability today is the release check, so the per-person guard is in place. The data model's ordering rule asked for that before any entry is written. Any new path that calls `can_support` for cross-source claims has to do the same lookup.

## Written on 2026-12-15

`pad lab identity-allow` matched every unmapped ID to a rule and wrote 1,300 entries to `xw_allowlist` on the iMac, reviewer Rob: `outside_game_logs` 357, `umpire_only` 1, `game_log_only_lahman_known` 1, `no_id_no_major_record` 799, `id_not_in_register` 29, `negro_league_bwar` 112, `bwar_other` 1. No ID was left without a rule, and C2, C3 and C4 now pass. C5 still fails with its 25 conflicts, so a cross-source release still fails. Each reason carries its rule, its facts and the undercount caveat. To undo, delete the rows whose reason ends "Reviewed by Rob on 2026-12-15." The rules re-run safely: an identical entry is skipped and a changed reason is refused.

## The 187 look-alike stems against Retrosheet's biographical file

Method. Retrosheet's `biofile0.csv` (ID, name, birth date, debut dates; data through the 2025 season) was read from an archived copy, because retrosheet.org timed out on 2026-12-14. The download and every working file stayed outside the repo. Each of the 187 IDs was looked up in the file. Its register siblings (same first five characters) were then compared by surname and birth date, falling back to the register's own birth year where the file has none for a sibling. A sibling is ruled out when the surname differs or both birth years are known and differ. Retrosheet gives distinct people distinct IDs, so the file can only show "same person" when two IDs share a name and birth date. Retrosheet asks that the following appear with any reuse: the information used here was obtained free of charge from and is copyrighted by Retrosheet (www.retrosheet.org).

| Class | IDs | Meaning |
|---|---|---|
| Different person | 82 | In the file, and no sibling shares both surname and birth year. Examples: `haywb102`, `powem104`, `burgj101`, `pagep102`, `abrej103` |
| Same person as a sibling | 2 | `paepj101` and `paepj801` share name and full birth date in the file. `hendl101` matches the register's `hendl110` on name and birth year only, and `hendl110` is not in the file, so it is probable, not confirmed |
| Unresolved | 103 | 9 are absent from the file: `rivem101`, `jonew106`, `evanh103`, `friee101`, `leacf102`, `oceaf101`, `hickn102`, `cresr102`, `devim102`. 94 are in the file but a same-surname sibling has no birth date on one side. Examples: `smite112`, `jonej109`, `burkp102`, `reedc101`, `willc105` |

What remains unresolved. Most of the 94 are Negro League players with no birth date in the file, so nothing in it separates them from a same-surname sibling. Settling them needs a second source (SABR bio, bWAR's Negro League pages, or Lahman's own link where it has one; 9 of the 187 already carry a Lahman link in the register data). The 82 "different" rows hold as "no known sibling is this person", not as proof of who the person is. For 50 the call rests on surname plus birth year. For the other 32 the file has no birth date, so it rests on a surname mismatch alone.

Proposed, not applied: leave the allowlist as written. Review `paepj101`/`paepj801` (confirmed) and `hendl101`/`hendl110` (probable) as register merge candidates. Retrosheet also gives one person a player ID plus a separate 8xx coach or 9xx umpire ID, as with the Paepke pair, which the method counts only when name and birth date match. `oceaf101` is absent from the file and has the sibling `oceaf801` (a coach ID with a birth year of 1912), so it fits that pattern and belongs on the same review list; its class stays unresolved. No allowlist entry or database was changed by this section.

## Decisions for Rob

1. C2, C3 and C4 entries: done above.
2. C5: still open. The lookup now marks every person an ambiguity touches in any source, so a C5 allowlist is safe to add. The alternative is to keep "empty" and fix Lahman's IDs at the source.
