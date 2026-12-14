# operations

## ADDED Requirements

### Requirement: Metrics read, never write

#### Scenario: Stale snapshot
- **WHEN** the newest 40-man snapshot is older than 36 hours
- **THEN** metrics lists snapshot_stale in halt and writes nothing

#### Scenario: Failed run
- **WHEN** a lab source's newest run is incomplete
- **THEN** it is listed under failed_runs and in halt

#### Scenario: Drift needs data
- **WHEN** either 30-day window has under 30 rows
- **THEN** drift is null with the reason, not zero

### Requirement: Every table has a backup decision

#### Scenario: New table
- **WHEN** a table exists that is in neither BACKUP nor REBUILDABLE
- **THEN** the test fails and names it

### Requirement: Restore is proven

#### Scenario: Round trip
- **WHEN** a backup is restored to a scratch database
- **THEN** every table's fingerprint matches the manifest

#### Scenario: Damage
- **WHEN** a backup file is altered or removed
- **THEN** the rehearsal fails and names the table

#### Scenario: Existing scratch
- **WHEN** the scratch path already exists
- **THEN** the rehearsal is refused
