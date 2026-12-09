# data-sync

## Purpose

One sync command brings every stored table to the same latest date, so no domain falls behind the others without anyone noticing.

## ADDED Requirements

### Requirement: Sync covers every domain

A single sync run SHALL update batting, pitching, schedule, standings, roster, batted balls, pitch events and league cohorts.

#### Scenario: Full sync on a game day

- **WHEN** a sync finishes without error
- **THEN** every synced table reports the same latest game date

### Requirement: Sync reports partial completion

A sync run SHALL name every step that failed or was skipped and SHALL exit non-zero when any step did not finish.

#### Scenario: One source is unreachable

- **WHEN** the pitch event source fails during a sync
- **THEN** the run exits non-zero and names pitch events as the failed step

### Requirement: Season default follows the data

Commands that take an optional season SHALL default to the latest season that has stored data.

#### Scenario: Run on January 1

- **WHEN** `pad sync` or `pad discover` runs on January 1 with no season argument
- **THEN** the command uses the latest season with data and does not fail on an empty new year
