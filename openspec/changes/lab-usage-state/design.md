# Design

## Claim and limits

Within one team's bullpen over one series, do appearances by pitchers with better predicted rates show lower run rates per out than the league reliever rate for the same entry state? Observed state is controlled. Unobserved selection (fatigue, matchups, injuries, manager judgment) is not, so a surviving slope is still an association. A slope that vanishes after control would show the earlier result was selection on game state.

## Entry state

For each pitcher-game, the first event by that pitcher in that game, ordered by `EVENT_ID`:

- lead: fielding team score minus batting team score at that event, from `AWAY_SCORE_CT`, `HOME_SCORE_CT` and `BAT_HOME_ID`. Buckets: down 3 or more, down 1 to 2, tied, up 1 to 2, up 3 or more.
- inning: `INN_CT` buckets 1 to 6, 7, 8, 9 or later.
- runners: `START_BASES_CD` above 0 means runners on.
- Forty cells. A cell with under 500 weighted outs in the fit window falls back to the marginal rate for its lead bucket.

Starters are not appearances here. Only non-starter lines are used, matching the earlier attempts.

## Quantities

- Per appearance a with outs `o_a`, mound runs `r_a`, rate deviation `x_a = rate_i - rbar` (`rbar` the outs-weighted mean rate over the unit, as before) and state benchmark `e_s`: raw `y_a = r_a / o_a - rbar`, controlled `y_a = r_a / o_a - e_s`.
- Weight `o_a`. Fixed effect: weighted demeaning of x and y within each team-series, units with fewer than two appearances skipped and counted.
- `b_raw` and `b_state`: weighted least squares slopes, 95 percent bootstrap intervals over series (2000 resamples, seeded), same resamples for both.
- `attenuation = 1 - b_state / b_raw`, reported with its own bootstrap interval from the same resamples.
- `effect_state = b_state * D_within`, with `D_within` as in `lab-usage-within`.

## Rule (fixed before scoring)

- `association_survives_state`: the `b_state` interval lower bound above 0 in the primary window.
- `explained_by_state`: the `b_state` interval includes 0 and `b_state_high * D_within` is below the 0.05 threshold.
- `inconclusive`: otherwise.
- `usage-reconcile` as before: the primary stands only if each second look has the same `b_state` direction.

## Fits and validation

Rates are the `resp_k600` fits unchanged. Synthetic worlds with a known answer: (1) rates equal for every pitcher, state steers who pitches and the run rate depends only on state: `b_raw` positive, `b_state` near 0. (2) Real pitcher differences with the same state steering: `b_state` positive. (3) Entry state loader on a small events fixture: lead sign for home and away fielders, inning bucket, runners flag, first event only.

## Protocol

As in `lab-usage-within` with names `usage-state-*`. Every run is appended to the ledger. A change of buckets, threshold or window is a new name.
