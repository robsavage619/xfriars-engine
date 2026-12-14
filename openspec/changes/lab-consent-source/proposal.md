# Consent source

## Why

Handoff row 7 of the [charter](../../../docs/RESEARCH_LAB.md) stays blocked partly on consent: `consent_terms` exists (schema v32) but nothing writes it, so every player and term reads `unknown`, and unknown blocks any trade endorsement. The charter's rule is that a missing or disputed consent state prevents endorsement. A source has to exist before that gate can ever open.

What I found on 2026-12-14, so the contract does not promise more than the data can give:

- The Trade Lab holds no clause text. `bref_contract_players.contract_summary` and `bref_contract_years.raw_text` contain no mention of a no-trade clause or 10-and-5 rights in 1,107 players.
- Cot's Contracts (baseballprospectus.com) answers with a proof-of-work bot check. Spotrac returns 403 to a plain request. I do not get around either, so neither is an automated source.
- MLB Trade Rumors covers clauses in prose and a 2023 list, not a current structured one.
- What the Trade Lab does hold is Baseball Reference `service_time` for 1,107 players as of 2026-11-12. Under the CBA a player with less than 10 years of service cannot have 10-and-5 rights, so for those players `ten_and_five` is a rule, not a guess.

## What Changes

- Schema v38: `consent_terms` gains `evidence` and `valid_through`.
- `study/consent.py`: `record` (one sourced entry), `import_csv` (all or nothing), `derive_ten_and_five` (the service-time rule, read-only from the Trade Lab copy) and `summary`.
- `consent_state` returns `unknown` once the newest entry has expired.
- `pad lab consent-record`, `consent-import FILE`, `consent-derive`, `consent-summary`.

## Impact

Negotiated no-trade clauses (`no_trade`), `waiver_rights` and `other_veto` stay `unknown` for everyone until someone supplies a named source through `consent-record` or `consent-import`. Nothing infers them. Row 7 stays blocked on those terms, and the coverage report now says so per term.
