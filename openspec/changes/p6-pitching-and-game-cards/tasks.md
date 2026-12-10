# Tasks

## 1. 6a Pitch data

- [x] 1.1 Ingest pitches for the whole staff, including new arrivals (staff 24 to 27 pitchers, 31,358 rows, 2026)
- [x] 1.2 Ingest a league sample (120 non-Padres pitchers (60 SP, 60 RP) as aggregates in `league_pitcher_sample`)
- [x] 1.3 Compute league percentiles for velocity and whiff rate (280 rows in `pitch_league_percentiles`, population 139 to 141)

## 2. 6b Start summary card

- [x] 2.1 Designer CONCEPT
- [x] 2.2 Build the card in the designer's form 2 (per-swing zone, per-pitch speed against earlier starts) (on `docs/CARD_SPATIAL_SPEC.md`: fixed 248 px plot, fixed bands)
- [x] 2.3 READBACK and REVIEW
- [x] 2.4 Test: renders for any 2026 start and passes the digit audit (`tests/test_start_card_sweep.py`: 162 starts audited, marks checked against numerals; 24 rendered for real on 2026-12-09)
- [x] 2.5 Start-card finding headline from facts (all_faster rule in the facts builder)

## 3. 6c Per-game card

- [x] 3.1 Define the turning point rule (see `turning-point.md`)
- [x] 3.2 Designer CONCEPT (dropped 2026-12-10: the card was built before a CONCEPT pass, so it would only rank forms after the fact)
- [x] 3.3 Build the card (fixed bands, one ball per run, gold decision plate chosen by Rob 2026-12-09)
- [x] 3.4 READBACK and REVIEW
- [x] 3.5 Replay the 2026 schedule: 162 cards, none skipped silently (2026-12-10: all 162 finals carry a game card and a start card, 324 cards; `pad final-cards` queued 276 new, `--refresh` redrew all 324, 0 failed, 0 audited only)

## 4. 6d Automation

- [x] 4.1 Render and queue both cards from the scheduled job after each final (`pad final-cards`, step in `pad daily`; real run 2026-12-09: 48 queued with audited captions, 0 failed)

## 5. 6e Detectors

- [x] 5.1 Velocity change (`FastballVeloChangeDetector` (last 3 outings vs prior, permutation test, family `velocity`))
- [x] 5.2 Pitch-mix change (`PitchMixChangeDetector` (family `pitch_mix`, Bonferroni over types))
- [x] 5.3 New-pitch detection (`NewPitchDetector` (binomial tail vs smoothed baseline rate))
- [x] 5.4 Check each emits rarity evidence and joins an FDR family (tests in `tests/test_pitching_change.py`; BH within family honors `fdr_mode`)
