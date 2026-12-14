# decisions

## ADDED Requirements

### Requirement: One immutable ID

#### Scenario: Same call twice
- **WHEN** the same question and action deadline are opened twice
- **THEN** the ID is the same and the second open is reported as a duplicate

#### Scenario: Revisions append
- **WHEN** a section is written
- **THEN** a new row points to the previous digest and no earlier row changes

### Requirement: Sections carry their minimum evidence

#### Scenario: Missing key
- **WHEN** a section lacks a required key
- **THEN** the write is refused and nothing is stored

#### Scenario: Evidence after cutoff
- **WHEN** a cutoff cites evidence known after cutoff_at, or evidence not in the manifest
- **THEN** it is refused

#### Scenario: Forecast covers every alternative
- **WHEN** a forecast omits a feasible alternative
- **THEN** it is refused

#### Scenario: Resolution is frozen
- **WHEN** a resolution uses a different scoring rule than the verdict froze, or arrives before the due date
- **THEN** it is refused

### Requirement: Same inputs, one record

#### Scenario: Rerun
- **WHEN** a section with the same payload and evidence hashes is written again
- **THEN** nothing is stored and the existing revision is returned

### Requirement: Invalidation preserves the call

#### Scenario: New transaction
- **WHEN** a decision is invalidated
- **THEN** a new row has status invalidated with the reason, and the original verdict row is unchanged

#### Scenario: Check
- **WHEN** a verdict has expired or a cited evidence ID has a newer hash
- **THEN** check lists it with the reason and writes nothing
