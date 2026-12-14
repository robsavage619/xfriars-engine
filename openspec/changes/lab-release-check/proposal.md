# Per-study release check and the person-level identity lookup

## Why

The [charter](../../../docs/RESEARCH_LAB.md) says each study runs `pad coverage --checks` on the same pinned inputs, records every status including the attached Trade Lab version, requires explicit passes (the coverage contract lets a caller omit checks), verifies the cohort, dates and fields separately, and for a cross-source person comparison also requires CROSS_SOURCE_PERSON, C1 to C5 and a per-person look in `xw_unmapped` and `xw_ambiguous`, wired before any exception is accepted. A failed join must never quietly shrink the comparison group. Today the checks run and print; nothing records them against a study or refuses a study that skipped one. Plan step R5.

## What Changes

- Schema v42: `lab_releases`, `lab_release_exceptions`.
- `study/release.py`: `lookup`, `accept_exception`, `release`, `latest`, `trade_lab_version`.
- `pad lab release-check STUDY`, `release-exception`, `release-show`.

## Impact

Nothing blocks a study by itself yet; the record is what R3's decision cutoff and a reviewer read. The existing checks, views and `pad coverage` are unchanged. A release check on the iMac opens the views and runs the checks, which takes minutes.
