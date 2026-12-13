# calibration-table

## ADDED Requirements

### Requirement: The fit never sees the test

#### Scenario: Overlapping seasons
- **WHEN** fit and test seasons share a season
- **THEN** the builder refuses and writes nothing

#### Scenario: Future events
- **WHEN** events dated on or after a series start are added
- **THEN** that series packet, the model and every other test row are byte identical

#### Scenario: Outcomes stay out of the model
- **WHEN** test season runs change
- **THEN** model.json is unchanged

### Requirement: The protocol is frozen and recorded

#### Scenario: Manifest
- **WHEN** the builder finishes
- **THEN** manifest.json holds seasons, seed, k, slots, series count, minimum_series, source table coverage window and the SHA-256 of model, table, ids and every packet

#### Scenario: Rerun
- **WHEN** the builder runs twice with the same flags on the same data
- **THEN** every file is byte identical

#### Scenario: Existing directory
- **WHEN** the output directory already holds different files
- **THEN** the builder refuses to replace them

### Requirement: Definitions follow the data

#### Scenario: Bullpen events
- **WHEN** a game is processed
- **THEN** the starter's events are excluded and bullpen outs and runs are summed from the rest, with runs credited to the pitcher on the mound

#### Scenario: Missing fatigue cell
- **WHEN** a consecutive day bucket has under 500 fit outs
- **THEN** its multiplier is 1.0 and the bucket is listed in the manifest

#### Scenario: Unseen pitcher
- **WHEN** a test pitcher has no fit history
- **THEN** the pitcher gets the league rate with the widest sd

### Requirement: Nothing is dropped silently

#### Scenario: Unallocatable series
- **WHEN** a series cannot be allocated
- **THEN** it is excluded and counted with its reason, and status is insufficient when over 5 percent are excluded

#### Scenario: Ledger
- **WHEN** calibrate runs with a ledger file
- **THEN** one line is appended with model and table hashes, status, interval, series and excluded, and an earlier line is never changed
