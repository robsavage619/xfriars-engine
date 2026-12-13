# decision-replay

## ADDED Requirements

### Requirement: Evidence must be knowable

The evaluator SHALL validate the input and required evidence before ranking.

#### Scenario: A later report leaks into the decision

- **WHEN** known_at is one second after cutoff
- **THEN** reject the packet with a field path and no output

#### Scenario: A proof is absent

- **WHEN** an option references a missing proof or a proof has not_run status
- **THEN** return blocked with the matching evidence reason and no selection

#### Scenario: A roster spot is uncertain

- **WHEN** a challenger has unknown eligibility and null outcomes
- **THEN** return defer without selecting another option

### Requirement: Compare paired outcomes and downside

The evaluator SHALL follow the ordered policy in design.md using all supplied draws and scenarios.

#### Scenario: A better average hides downside

- **WHEN** the unmodified example is evaluated
- **THEN** prefer swap with mean gain 0.6 and lower gain -1 in both scenarios. Exclude stretch with mean gain 1.2 and lower gain -2 for DOWNSIDE

#### Scenario: No worthwhile alternative

- **WHEN** minimum is 1.3 in the example
- **THEN** select hold because neither option qualifies

#### Scenario: The winner changes with workload

- **WHEN** max_downside is 2 and stretch heavy_use becomes [8,10,11,9,14]
- **THEN** defer with TIE because the heavy_use means tie

#### Scenario: A strict reversal

- **WHEN** max_downside is 2 and stretch heavy_use becomes [8,10,11,10,13] and swap heavy_use becomes [8,10,11,9,13]
- **THEN** defer with REVERSAL because stretch wins base and swap wins heavy_use

### Requirement: Preserve forensic replay

Each successful evaluation SHALL record its provenance and prevent publication.

#### Scenario: Repeated run

- **WHEN** the same input is replayed twice on the same evaluator with different wall clocks
- **THEN** the outputs are byte identical, publishable is false and no external state changes

#### Scenario: Duplicate draw ID

- **WHEN** two draws have the same ID
- **THEN** reject the packet before computing a mean
