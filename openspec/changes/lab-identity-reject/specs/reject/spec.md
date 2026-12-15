# reject

## ADDED Requirements

### Requirement: A rejection removes only the claim it names

#### Scenario: One claim rejected
- **WHEN** a player is rejected on `retro` and has a valid bbref claim
- **THEN** the player keeps the bbref person key and loses only the retro one

#### Scenario: Both claims rejected
- **WHEN** a player is rejected on `both`
- **THEN** the player has no person key and appears in `xw_unmapped`

### Requirement: The merged people are separated

#### Scenario: Two records, two people
- **WHEN** two Lahman records shared one register person and one is rejected
- **THEN** `person_has_many_ids_in_source` no longer lists that person and the rejected record's person key differs from the other's

### Requirement: Disagreement rows resolve only by rejection

#### Scenario: Resolved disagreement
- **WHEN** a player with a bbref/retro disagreement has a rejection
- **THEN** it no longer appears in `lahman_bbref_retro_disagree`

#### Scenario: Register errors stay
- **WHEN** `hughesa01` or `smithge05` has no rejection
- **THEN** its disagreement row remains and C5 still lists it

### Requirement: Refuse what the evidence cannot support

#### Scenario: Unknown player or claim
- **WHEN** the file names an ID not in `lahman_people`, or a claim the player does not have
- **THEN** nothing is written and the line is named

#### Scenario: No evidence
- **WHEN** a row has empty evidence
- **THEN** it is refused

#### Scenario: Dry run
- **WHEN** identity-reject runs without --write
- **THEN** it prints each row's key before and after and the C3 and C5 counts after, and writes nothing

#### Scenario: Idempotent
- **WHEN** the same file is written twice
- **THEN** the second run adds nothing

### Requirement: A write can state what it expects

#### Scenario: Unexpected C5 count
- **WHEN** --write runs with --expect-c5 N and C5 would not end with N rows
- **THEN** nothing is stored
