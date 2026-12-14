# Build order

## 1. Fit
- [ ] 1.1 Decayed, shrunk rates and fatigue cells with the rolling origin. Test the three leakage scenarios and the shock-season rule.
- [ ] 1.2 Per-arm shock fit on the shock season. Test that each arm uses its own residuals.

## 2. Score
- [ ] 2.1 Arms, shared draws, CRPS, paired bootstrap, per-season breakdown. Test the placebo permutation and same-series rule.
- [ ] 2.2 Verdict labels and `detectable`. Test the four labels and `placebo_not_beaten` on synthetic data with known effects.
- [ ] 2.3 Manifest, ledger line, refusal on a changed manifest. Test append only behavior.

## 3. Run on the iMac
- [ ] 3.1 Score 2015 to 2019 once and record the label and ledger line, whichever way it lands. Then the 2023 to 2025 second look, once.
- [ ] 3.2 Docs with copyable commands. ruff, pyright, suite. State what each label means for the simulator.
