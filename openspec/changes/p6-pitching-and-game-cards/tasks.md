# Tasks

## 1. 6a Pitch data

- [x] 1.1 Ingest pitches for the whole staff, including new arrivals (staff 24 to 27 pitchers, 31,358 rows, 2026)
- [x] 1.2 Ingest a league sample (120 non-Padres pitchers (60 SP, 60 RP) as aggregates in `league_pitcher_sample`)
- [x] 1.3 Compute league percentiles for velocity and whiff rate (280 rows in `pitch_league_percentiles`, population 139 to 141)

## 2. 6b Start summary card

- [x] 2.1 Designer CONCEPT
- [ ] 2.2 Build the card in the designer's form 2 (per-swing zone, per-pitch speed against earlier starts)
- [ ] 2.3 READBACK and REVIEW
- [ ] 2.4 Test: renders for any 2026 start and passes the digit audit
- [ ] 2.5 Start-card finding headline from facts (all_faster rule in the facts builder)

## 3. 6c Per-game card

- [x] 3.1 Define the turning point rule (see `turning-point.md`)
- [ ] 3.2 Designer CONCEPT
- [ ] 3.3 Build the card
- [ ] 3.4 READBACK and REVIEW
- [ ] 3.5 Replay the 2026 schedule: 162 cards, none skipped silently

## 4. 6d Automation

- [ ] 4.1 Render and queue both cards from the scheduled job after each final

## 5. 6e Detectors

- [x] 5.1 Velocity change (`FastballVeloChangeDetector` (last 3 outings vs prior, permutation test, family `velocity`))
- [x] 5.2 Pitch-mix change (`PitchMixChangeDetector` (family `pitch_mix`, Bonferroni over types))
- [x] 5.3 New-pitch detection (`NewPitchDetector` (binomial tail vs smoothed baseline rate))
- [x] 5.4 Check each emits rarity evidence and joins an FDR family (tests in `tests/test_pitching_change.py`; BH within family honours `fdr_mode`)
