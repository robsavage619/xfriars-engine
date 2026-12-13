# Build order

## 1. Packet validation
- [x] 1.1 Add typed input and output records in the existing study package. Keep fixture values out of defaults.
- [x] 1.2 Test bad hashes, duplicate IDs and keys, contradictory eligibility, future data, missing references, expiry at equality, bad scenario shapes and nonfinite values. Assert each specific refusal.

## 2. Pure comparison
- [x] 2.1 Implement the ordered rule without I/O. Emit all per-option contrasts and binding margins.
- [x] 2.2 Encode every scenario in the spec as a regression test. Also test exact threshold equality, no eligible challenger, a draw permutation applied to all actions and a percentile where the rank is greater than one.

## 3. Offline handoff
- [x] 3.1 Wire a compatible private CLI entry, atomic output and documented exit codes. Include one copyable invocation in the engine docs when it exists.
- [x] 3.2 Replay example.json in a temporary directory with network disabled. Assert expected means, reasons, identical bytes across runs and refusal to overwrite unrelated output. Verify existing study and daily tests still pass.
- [x] 3.3 Run repository checks. Hand off the diff, command outputs and unresolved assumptions. Stop before integrating a live forecast or model call.
