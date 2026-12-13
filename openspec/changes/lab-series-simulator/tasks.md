# Build order

## 1. Inputs
- [x] 1.1 Typed, strict records for the model file and options file. Test repeated keys, unknown fields, an option equal to hold, a pitcher missing from the packet or model, and nonfinite numbers.

## 2. Simulator
- [x] 2.1 Pure function from (packet, model, options, draws, seed) to outcome arrays with the shared-variate order in design.md. Test every requirement in the spec up to and including unknowns, with small hand-checkable models (two pitchers, three slots).
- [x] 2.2 Replay-input writer. Test that the produced file passes `pad study replay` and `pad study register`, and that an invalid replay is never written.
- [x] 2.3 Diagnostics sidecar. Test stabilization over seeds and the zero rate_sd case.

## 3. Calibration
- [x] 3.1 `pad study calibrate` with CRPS, fixed-seed bootstrap and the frozen minimum. Test the two final scenarios in the spec.

## 4. Handoff
- [x] 4.1 One copyable invocation in docs/evaluation.md. Run ruff, pyright and the suite. Stop before real rate estimation or any live decision, and say plainly that every output is exploratory until calibrate passes on real held-out series.
