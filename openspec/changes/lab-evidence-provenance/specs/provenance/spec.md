# provenance

## ADDED Requirements

### Requirement: A run records what it covered and what was checked

#### Scenario: Clean run
- **WHEN** a feed sets coverage, counts and checks and exits cleanly
- **THEN** the `ingest_runs` row holds them and `complete` is true

#### Scenario: Failed run
- **WHEN** the feed raises after setting coverage
- **THEN** the coverage and checks are not written and `complete` is false

#### Scenario: Same content twice
- **WHEN** a feed loads the same rows twice
- **THEN** both runs hold the same `content_sha256` and the second reports zero new rows

#### Scenario: Existing writers
- **WHEN** a writer sets only `rows_written`
- **THEN** it behaves as before and its new columns are null

### Requirement: Migration changes nothing it should not

#### Scenario: v33 to v34
- **WHEN** `pad init` runs on a v33 database
- **THEN** the six columns exist, old rows are unchanged, and a second `pad init` makes no change

### Requirement: The reader never defaults the date

#### Scenario: As-of lookup
- **WHEN** `known_run` is asked for a source and a date
- **THEN** it returns the newest complete run finished by the end of that date, and none when there was no such run

#### Scenario: Missing date
- **WHEN** `known_run` is called without a date
- **THEN** it raises a `TypeError`

### Requirement: The report names gaps

#### Scenario: Unrecorded source
- **WHEN** a source's latest complete run has no `coverage_through`
- **THEN** `pad lab provenance` lists it as `UNRECORDED` and prints the count of such sources

#### Scenario: Failed check
- **WHEN** the latest run of a source has a check with `ok` false
- **THEN** the report shows `CHECK_FAILED` and the command exits 1

#### Scenario: Stale coverage
- **WHEN** `--max-age-days 3` is given and a source's coverage ends 5 days ago
- **THEN** the report shows `STALE`; without the option it does not

### Requirement: D1 feeds and rights import record provenance

#### Scenario: Roster snapshot-all
- **WHEN** `snapshot-all` captures 60 of 60 snapshots
- **THEN** its run holds 60 captured, 0 failed, and a passing `all_clubs_captured` check

#### Scenario: Transaction load with a failed window
- **WHEN** one window fails
- **THEN** the run's `every_window_ok` check is false and the command still exits nonzero
