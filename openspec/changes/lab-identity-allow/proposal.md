# Identity allowlist by rule

## Why

C2, C3 and C4 pass only when the unmapped IDs equal a hand-reviewed allowlist. The review ([IDENTITY_REVIEW.md](../../../docs/IDENTITY_REVIEW.md)) found that all 1,300 of them fall into five groups with one verifiable cause each. Writing 1,300 rows by hand is not review; writing them from rules that can be re-run is.

## What Changes

- `study/identity_allow.py`: five rules as SQL over the crosswalk views, a `plan` that groups the unmapped IDs by rule, and a `write` that inserts one `xw_allowlist` row per matched ID.
- `pad lab identity-allow --reviewer NAME [--write]`: dry run by default, prints counts per rule and every ID that matches no rule.
- No schema change.

## Impact

Writes only to `xw_allowlist`, only for IDs a rule matches, never over an existing entry with a different reason. IDs no rule matches stay unmapped and keep failing the check. C5 is untouched.
