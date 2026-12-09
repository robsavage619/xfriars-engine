# data-freshness

## Purpose

The engine knows how old its data is and refuses to speak in the present tense about data that has gone stale.

## ADDED Requirements

### Requirement: Date-based staleness per domain

Coverage SHALL report each data domain as STALE when its latest stored date is older than that domain's threshold, measured against the current date.

#### Scenario: Database is months old

- **WHEN** `pad coverage` runs against a database whose latest game date is months in the past
- **THEN** the affected domains are reported as STALE

### Requirement: Present-tense stories need fresh data

Discovery SHALL refuse to produce present-tense stories when the data it reads is older than the staleness threshold.

#### Scenario: Discover on stale data

- **WHEN** `pad discover` runs on stale data
- **THEN** the command exits with an error that names the stale domain and its latest date

### Requirement: Stored season matches the source

After a completed season is backfilled, the stored team record and the stored hitter lines SHALL match the MLB Stats API for the full season.

#### Scenario: 2026 backfill

- **WHEN** the 2026 backfill has run
- **THEN** the stored record is 91-71 and the fourteen audited hitter lines match the API to the digit
