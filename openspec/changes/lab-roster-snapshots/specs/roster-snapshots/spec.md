# roster-snapshots

## ADDED Requirements

### Requirement: Snapshots are immutable and cannot be backdated

#### Scenario: Capture stores a new snapshot
- **WHEN** capture succeeds
- **THEN** one snapshot row and its player rows exist, captured_at is the database clock in UTC, and team_rosters is unchanged

#### Scenario: Empty or duplicated answer
- **WHEN** the fetch returns no players or a repeated player_id
- **THEN** capture is refused with a stated reason and nothing is stored

#### Scenario: No way to set the time
- **WHEN** the capture command is inspected
- **THEN** it has no option that sets captured_at, season or an as-of date

#### Scenario: Interrupted capture
- **WHEN** the process fails between the two inserts
- **THEN** neither table has a row for that snapshot

#### Scenario: Same roster twice
- **WHEN** two captures return identical players
- **THEN** two snapshots exist with the same hash and different IDs and times

### Requirement: Staleness is visible

#### Scenario: Old or missing
- **WHEN** check runs with no snapshot, or the newest is older than the limit
- **THEN** it exits 1 and names the age

#### Scenario: Fresh
- **WHEN** the newest is within the limit
- **THEN** it exits 0 and writes nothing

### Requirement: Live packets use only a fresh snapshot from before the cutoff

#### Scenario: Eligible snapshot
- **WHEN** a snapshot was captured before the cutoff and within max age
- **THEN** the packet roster comes from it and sources record its ID, hash, time and max age

#### Scenario: Snapshot after the cutoff
- **WHEN** the only snapshot was captured after the cutoff
- **THEN** the roster is unknown with reason no_snapshot

#### Scenario: Stale snapshot
- **WHEN** the newest eligible snapshot is older than max age at the cutoff
- **THEN** the roster is unknown with reason stale_snapshot and the age

#### Scenario: Later captures do not change an old packet
- **WHEN** another snapshot is captured after a packet was written
- **THEN** verify of that packet still exits 0

#### Scenario: Retrospective unchanged
- **WHEN** a retrospective packet is built with snapshots present
- **THEN** it does not read them and its bytes are as before
