# league-feeds

## ADDED Requirements

### Requirement: Transactions are archived, not replaced

#### Scenario: Correction
- **WHEN** a leg is loaded again with different description text
- **THEN** a new row with a new hash is added, the old row remains, and `changed_count` rises by one

#### Scenario: Same window twice
- **WHEN** the same window is loaded twice with an unchanged feed
- **THEN** the second run adds no rows and records its own `transaction_loads` row

#### Scenario: Quiet window
- **WHEN** a window returns no transactions
- **THEN** a `transaction_loads` row with `row_count` 0 still exists for it

#### Scenario: Failed window
- **WHEN** one window fails and the others succeed
- **THEN** the failure is recorded, the others are stored and the command exits nonzero

#### Scenario: Date limits
- **WHEN** `--end` is after today or `--start` is before 2010-01-01
- **THEN** the command refuses and stores nothing

### Requirement: Backfill is read only and counted

#### Scenario: Source untouched
- **WHEN** the Trade Lab import runs
- **THEN** the source file is opened read-only and its bytes are unchanged

#### Scenario: Scope
- **WHEN** the source holds Retrosheet rows and Stats API rows from before 2010
- **THEN** only Stats API rows dated 2010-01-01 or later are imported

#### Scenario: Count must match
- **WHEN** imported plus rejected rows differ from the source count
- **THEN** nothing is stored and the command exits nonzero naming the difference

#### Scenario: Retrospective rows are marked
- **WHEN** a leg dated 2012 is imported in 2026
- **THEN** its `lag_days` is the full gap and `observed_via` is `trade_lab`

### Requirement: Event time and knowledge time stay separate

#### Scenario: Known by a past date
- **WHEN** `known_by` runs for a date before the lab observed a backfilled leg
- **THEN** that leg is not returned

#### Scenario: Dated by a past date
- **WHEN** `dated_by` runs for a date after that leg's effective date
- **THEN** the leg is returned with its `lag_days`

#### Scenario: No default
- **WHEN** either reader is called without a date
- **THEN** it raises and returns nothing

### Requirement: Checks report, they do not repair

#### Scenario: One-sided trade
- **WHEN** a `TR` transaction has no leg naming a to-club
- **THEN** it is listed and the check does not fail

#### Scenario: Coverage gap
- **WHEN** loaded windows leave 2019-03-01 to 2019-03-31 uncovered
- **THEN** that range is printed and the command exits 1

#### Scenario: Base miss
- **WHEN** a transaction ID in `mlb_transactions_league` dated 2010 to 2025 is absent from `transaction_legs`
- **THEN** its ID is listed and the command exits 1

#### Scenario: Base is a subset
- **WHEN** `transaction_legs` holds IDs the base lacks
- **THEN** the report counts them by type and year and does not fail

#### Scenario: Live vintage depth
- **WHEN** the check runs
- **THEN** it prints the count and the first and last dates of legs first observed within 3 days of their effective date, and backfilled rows add nothing to that count

#### Scenario: Missing club-season
- **WHEN** a club has no transaction in a loaded season
- **THEN** it is listed as missing, not counted as zero

### Requirement: All-club roster snapshots

#### Scenario: Every club
- **WHEN** `snapshot-all` succeeds
- **THEN** 30 snapshots exist per roster type, each stamped with the database clock

#### Scenario: One club fails
- **WHEN** one club's fetch fails
- **THEN** the other clubs are stored, the failure is listed and the command exits 2

#### Scenario: No past snapshot
- **WHEN** any option tries to set a capture date
- **THEN** the command has no such option

#### Scenario: Stale or missing club
- **WHEN** `--check-all` finds a club with no snapshot or one older than the limit
- **THEN** it lists the club and type and exits 1
