# backup

## ADDED Requirements

### Requirement: A run proves its own backup

#### Scenario: Pass
- **WHEN** the rehearsal passes
- **THEN** the run exits 0, stores the row, deletes the scratch database and prunes

#### Scenario: Fail
- **WHEN** the rehearsal fails
- **THEN** the run exits 1, stores the row, renames the directory to end in -failed and prunes nothing

#### Scenario: Locked database
- **WHEN** the write connection stays locked after three tries
- **THEN** the run exits 1 and says so

### Requirement: Pruning deletes only what the job made

#### Scenario: Other directories
- **WHEN** the root holds a hand-made or failed directory
- **THEN** it is not deleted and does not count toward keep

### Requirement: Staleness is a halt reason

#### Scenario: No backup
- **WHEN** no passing rehearsal is stored
- **THEN** metrics lists backup_missing in halt

#### Scenario: Old backup
- **WHEN** the newest passing rehearsal is older than 48 hours
- **THEN** metrics lists backup_stale in halt
