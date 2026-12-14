# questions

## ADDED Requirements

### Requirement: Stable identity

#### Scenario: Same six fields
- **WHEN** two proposals have the same six fields apart from case and spacing
- **THEN** they have one question_id and the second is refused naming the first

#### Scenario: Alias
- **WHEN** an alternate phrasing is linked
- **THEN** it resolves to the existing question and no new question exists

### Requirement: Proposals name what would prove them wrong

#### Scenario: Missing disconfirming result
- **WHEN** a proposal leaves out the disconfirming result, the simpler explanation or the decision-changing fact
- **THEN** it is refused and nothing is written

### Requirement: Revisions append

#### Scenario: Revise
- **WHEN** a question is revised
- **THEN** a new revision row is written, the old one is unchanged, and an illegal state move is refused

#### Scenario: Close without a lesson
- **WHEN** a question moves to supported, inconclusive or retired with no lesson
- **THEN** it is refused

#### Scenario: Data failure
- **WHEN** a question is blocked
- **THEN** it needs a reason and cannot carry a verdict

### Requirement: Deterministic queue

#### Scenario: Exclusions
- **WHEN** a question is expired, a duplicate of a running one, uses a prohibited source, has no cost, or cannot finish before its decision
- **THEN** it is not scheduled and the log names the reason

#### Scenario: Order
- **WHEN** an imminent rehearsal, an overdue replication and a novel question are eligible
- **THEN** they are taken in that order, with ties by earliest decision, least cost, then ID, and the same input gives the same output

#### Scenario: Deep slot
- **WHEN** a long question and an imminent reversal compete for the weekly slot
- **THEN** the reversal takes it and the long one is carried forward once
