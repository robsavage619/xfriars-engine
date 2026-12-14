# consent

## ADDED Requirements

### Requirement: Confirmed states carry a source

#### Scenario: Missing evidence
- **WHEN** a confirmed entry has an empty source or evidence
- **THEN** it is refused and nothing is written

#### Scenario: Unknown by default
- **WHEN** a player has no entry for a term
- **THEN** the state is unknown

### Requirement: Entries expire and never backdate

#### Scenario: Expired entry
- **WHEN** the newest entry's valid_through is before the as_of date
- **THEN** the state is unknown, and an older confirmed entry is not used

#### Scenario: Recorded now
- **WHEN** an entry is recorded today
- **THEN** a read as of an earlier date does not see it

### Requirement: Conflicts block

#### Scenario: Opposite confirmations
- **WHEN** a second source confirms the opposite of a fresh confirmed entry
- **THEN** the new row is disputed, names both sources, and the state reads disputed

### Requirement: The service-time rule

#### Scenario: Under ten years
- **WHEN** a player's service time is 6.100
- **THEN** ten_and_five is confirmed_none with the rule as its source, valid until the first March after he could reach 10 years

#### Scenario: Near ten years
- **WHEN** service time is 9.5 or more, or missing
- **THEN** nothing is recorded and the player is counted as left unknown

#### Scenario: Rerun
- **WHEN** the derivation runs twice
- **THEN** the second run writes nothing

### Requirement: Imports are all or nothing

#### Scenario: One bad row
- **WHEN** a CSV has one invalid row
- **THEN** no row is written and the line number is reported
