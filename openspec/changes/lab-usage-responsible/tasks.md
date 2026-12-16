# Build order

## 1. Attribution
- [x] 1.1 Responsible-run loader in `calibration_table.py` with the totals gate. Test inherited runners and the abort.
- [x] 1.2 Relative quality with the ratio scaling. Test equal rates give the league mean.

## 2. Measure
- [x] 2.1 Slope, D and the labels. Test known slopes on synthetic data (b = 1, b = 0) and the windows-disagree rule.
- [x] 2.2 CLI `--attribution`, manifest fields, ledger. Test the refusal on a changed manifest.

## 3. Run on the iMac
- [x] 3.1 Primary 2010 to 2014 once, then the two second looks once each. Record every ledger line whichever way it lands. (Run 2026-12-13; results in docs/evaluation.md. Reconciled: inconclusive.)
- [x] 3.2 Docs, ruff, pyright, suite. State what each label means for run-history modeling.
