# Build order

## 1. Builder
- [ ] 1.1 Series detection and bullpen outs and runs from a small synthetic events fixture. Test starter exclusion, mound credit and series grouping.
- [ ] 1.2 Fit (rates, shrinkage, fatigue, slots, demand, shock) from fit seasons only. Test the three leak scenarios and the overlap refusal.
- [ ] 1.3 Table, packets, ids, manifest and atomic write. Test byte identical reruns and the no replace rule.

## 2. Calibrate
- [ ] 2.1 Exclusion count and the 5 percent rule. Test with an unallocatable series.
- [ ] 2.2 Ledger append. Test append only behavior.

## 3. Run on the iMac
- [ ] 3.1 Build with the default frozen protocol, then run calibrate once and record the result and ledger line, whichever way it lands.
- [ ] 3.2 Docs with copyable commands. ruff, pyright, suite. State what a pass and a fail each mean.
