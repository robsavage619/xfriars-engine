# bullpen-packet

## ADDED Requirements

### Requirement: The future cannot change the past

#### Scenario: Appearances after the cutoff
- **WHEN** pitching rows dated on or after the as-of date are added to the database
- **THEN** the rebuilt packet is byte-identical

#### Scenario: Late ingest in live mode
- **WHEN** a row dated before as-of has ingested_at after as-of
- **THEN** live mode excludes it and counts it in missingness, retrospective mode includes it and labels the packet unvalidated

### Requirement: Unknown stays unknown

#### Scenario: Rested pitcher
- **WHEN** a pitcher has no appearance for four days and no status record
- **THEN** availability is unknown, not available

#### Scenario: Not in a game
- **WHEN** a pitcher missed three games with no dated status record
- **THEN** availability is unknown, not unavailable

#### Scenario: Contradicting status
- **WHEN** a placement record is followed by an activation record, both at or before as-of
- **THEN** availability is unknown unless the later record is itself a placement, and never confirmed_unavailable

#### Scenario: No dated roster
- **WHEN** no roster row for the team is observed at or before as-of
- **THEN** pitchers is empty, roster is unknown and complete is false

### Requirement: Workload is counted once

#### Scenario: Duplicate rows
- **WHEN** a game appears twice for one pitcher in player_game_logs
- **THEN** outs and pitches count it once

#### Scenario: Off day versus missing data
- **WHEN** the team did not play on a prior day, or the day has no stored rows for any of the team's pitchers though a game was scheduled
- **THEN** the first yields null by design and is not counted missing, the second yields null and is listed in missingness

### Requirement: A packet states what it proves

#### Scenario: Supplied proof fails
- **WHEN** --proofs lists a check as fail or not_run
- **THEN** the entry is copied as given and complete is false

#### Scenario: Late scratch
- **WHEN** a game in schedule is postponed in game_schedule after the packet was built
- **THEN** verify exits 4 with SCHEDULE_CHANGED/game_pk and the stored decision rows are unchanged

#### Scenario: Reproducible bytes
- **WHEN** the builder runs twice on unchanged data with the same arguments
- **THEN** the output files are byte-identical and an existing different file at the target is refused
