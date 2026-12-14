# Design for the rights and cost import

## Source and use

Source is `savage-trade-evaluator/data/duckdb/trades.db`, opened with `read_only=True`. Tables read: `spotrac_player_contracts`, `spotrac_team_payroll`, `spotrac_contract_terms`, `bref_contract_players`, `bref_contract_years`, `prospect_rankings`, `draft_picks`. Nothing else is read and nothing is written there. The data stays private: tables live in the database only, no export file lands in git, and the manifest stores each source's allowed use and credit as text copied from a small registry in the importer.

## Storage (schema v32)

- `rights_imports(import_id PRIMARY KEY, imported_at TIMESTAMP, source_path, table_counts, table_hashes, rejected, payroll_ratios, spans)`, the last five as JSON text. `table_hashes` is what makes a second import of the same rows a no-op. Coverage is computed on demand, not stored.
- `contract_years(import_id, source, team_bref, player_id, season, kind, amount, option_type, option_value, status_if_declined, contract_years_n, aav, free_agent_year, observed_on DATE, PRIMARY KEY (import_id, source, team_bref, player_id, season, kind, observed_on))`. `observed_on` is in the key because the Baseball Reference table holds one snapshot per `as_of` date, and each is a separate observation that `known_as_of` must be able to choose between. `source` is `spotrac`, `spotrac_terms` (kind `terms`, team empty) or `bref`.
- `team_payroll(import_id, team_bref, season, active_payroll, dead_money, injured_payroll, total_payroll, observed_on, PRIMARY KEY (import_id, team_bref, season))`.
- `prospect_evaluations(import_id, rank_year, rank, player_name, fangraphs_player_id, org, position, fv, risk, eta, observed_on)`.
- `draft_signings(import_id, draft_year, pick_round, pick_number, player_name, player_id, signing_bonus, team_id, observed_on)`. The source's overall rank is null for most rows, so it is not part of the key.
- `consent_terms(player_id, term_kind, state, source, recorded_at, PRIMARY KEY (player_id, term_kind, recorded_at))`. `term_kind` is one of `no_trade`, `ten_and_five`, `waiver_rights`, `other_veto`. `state` is `unknown`, `confirmed_none`, `confirmed_present` or `disputed`.

Nothing is ever updated or deleted. Each import adds rows under a new `import_id`.

## Observation date

The Trade Lab rows carry `ingested_at` or an `as_of` date, but several tables hold only the latest scrape, so an `ingested_at` on a 2024 row can postdate the 2024 season. The rule: `observed_on` is the source's `as_of` when it has one (Baseball Reference), otherwise the date the Trade Lab last ingested that row, and never earlier. A contract row for a past season therefore says "as known on `observed_on`", which is what the lab can honestly claim. The report prints the span of `observed_on` per table so a reader sees at once that most of it is one late vintage.

## `known_as_of(date)`

Returns rows with `observed_on <= date`, one row per natural key from the newest import that qualifies. It takes the date as an argument and has no default, so a caller must choose one. Used on a past decision date it returns little or nothing, and the report says so rather than substituting the latest.

## Identity checks, all must pass or the import writes nothing

1. Row counts per table match the source counts at read time.
2. `player_id` is an integer on every contract row, or the row goes to a rejected count in the manifest, not silently kept.
3. For each team-season, the sum of that team's active Spotrac cap hits is compared with `team_payroll.active_payroll` and the ratio is stored. Both come from Spotrac, so this checks the copy, not the source's accuracy. The gate fails the import only when a team-season with both has a ratio outside 0.5 to 1.5; smaller gaps are reported, because the sources use different definitions of payroll.
4. A player under two clubs in one season keeps both rows. The report counts them (the charter notes 136 such players for 2026) and the rights holder stays unresolved in this change.

## Consent

Import creates no `consent_terms` rows. A reader asks `consent_state(player_id, term_kind, as_of)` and gets `unknown` when no row exists. Only a later, separate entry with a named source can change the state, and `disputed` blocks the same as `unknown`. This change adds the table and the reader and no way to write a confirmed state, so it cannot be set by accident.

## Coverage report

`pad lab rights-coverage [--as-of DATE]` prints, for the newest import: players on the Padres roster snapshot (newest `roster_snapshots` row), how many have a contract row, an option state, a consent state other than `unknown`, and a prospect or draft record; the span of `observed_on` per table; and rejected counts. It writes nothing.

## What this does not do

It does not price a prospect, rank trades or decide ownership. Market price for a prospect has no source here, and that gap stays named in the report. Rights holder and playing affiliate remain separate questions for a later change.
