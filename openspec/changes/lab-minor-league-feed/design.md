# Design for the minor-league feed

## Membership

`capture_clubs(season)` asks `teams?sportIds=11,12,13,14,15,16&season=N` and stores every team returned. A team is `affiliated` when its `parentOrgId` is one of the 30 MLB club IDs and its sport is 11 to 16. Others are stored with `affiliated = false` and a reason (`parent_not_mlb`), so the exclusions are countable. Key: (season, team_id, parent_org_id, sport_id), first observed time kept, never overwritten. Sport 15 (short-season A) exists through 2020 only. Sport 17 (winter leagues) is not requested.

## Lines

One request group per (day, sport, group): `stats?stats=byDateRange&group=G&sportId=S&gameType=R&playerPool=ALL&season=Y&startDate=D&endDate=D`, paginated by `limit`/`offset` until `totalSplits`. Each split is one player-team-day. A doubleheader is one row with `games = 2`; a game is not identified. Rows for teams that are not affiliated that season are dropped and counted.

Hitting keeps games, PA, AB, runs, hits, doubles, triples, HR, RBI, BB, SO, HBP, SF, sacrifice bunts, SB, CS, GIDP. Pitching keeps games, starts, outs, batters faced, hits, runs, earned runs, HR, BB, SO, HBP, wins, losses, saves, holds, blown saves, games finished, inherited runners and scored, pitches. Innings are carried as outs. The loader compares the feed's `outs` to the outs implied by `inningsPitched` and counts mismatches.

Each row stores a hash of its kept fields, the first observation time, `observed_via` (`live` within three days of the game, otherwise `backfill`) and the lag in days, as D1 does. A changed row for the same key is a new version.

Every (day, sport, group) fetch writes a `milb_loads` row with its status and row count, so an empty day (All-Star break, offseason) is told apart from a failed fetch.

## Checks (`pad lab milb-check --season N`)

1. **Coverage.** No failed fetch in the season, and no run of days where a sport shows rows before and after but none between, beyond three days.
2. **Reconciliation.** The sum of daily lines per sport and group against the official season totals (`stats=season`, same filters, summed over affiliated teams): hitting PA, AB, H, HR, BB, SO; pitching outs, ER, H, BB, SO. Fails above 0.1 percent on any.
3. **Outs.** Zero mismatches between `outs` and `inningsPitched`.
4. **Membership.** Every team in the lines is an affiliated club for that season.
5. **Moves (information only).** For each player on more than one team in a season, the share of team changes with a transaction leg between the last date at the old team and the first at the new one, one day of grace each side. Reported by level. It cannot gate, because transactions do not cover every move.

## Cost

About 2,400 requests for a season (200 days, 6 sports, 2 groups). The client's politeness delay applies. The daily job loads three days: 36 requests.

## Out of scope

Playoff and exhibition games, game identifiers, the pre-2026 history beyond what is loaded for the first run, Savant minor-league tracking, rehab and role flags in the lines, and any player-development model.
