# independent-review

## ADDED Requirements

### Requirement: The reviewer sees only the blinded packet

#### Scenario: Argument is not in the packet
- **WHEN** the blinded packet for a decision is built
- **THEN** it contains no disposition, selected option, reason text, linked studies or result digest

#### Scenario: A different packet was shown
- **WHEN** an assessment carries a packet_sha256 that is not the engine's rebuild
- **THEN** it is refused with PACKET_MISMATCH and nothing is written

#### Scenario: Self review
- **WHEN** the reviewer equals the exam's investigator, ignoring case and spaces
- **THEN** the assessment is refused

### Requirement: Approval needs proof of every check

#### Scenario: Check not run
- **WHEN** approve is submitted with the placebo check not_run or missing
- **THEN** it is refused, while revise with the same checks and a reason is accepted

#### Scenario: Revision lineage
- **WHEN** a second assessment names a previous that is not the latest digest
- **THEN** it is refused, and an identical resubmission is a no-op

### Requirement: Held-out outcomes are read once

#### Scenario: Second scoring attempt
- **WHEN** score is called twice for one exam
- **THEN** the first writes the resolution and the second returns ALREADY_SCORED with no payload, and both attempts are in scoring_attempts

#### Scenario: Interrupted scoring
- **WHEN** the process fails after reading the payload and before the resolution is recorded
- **THEN** no attempt row and no resolution exist and a later score succeeds as attempt 1

#### Scenario: Premature or malformed seal
- **WHEN** the window has not ended, blocks are missing or an exam is already sealed
- **THEN** seal is refused and nothing is stored

#### Scenario: No back door
- **WHEN** the research API, worker and lab report modules are searched
- **THEN** none references sealed_outcomes, and no command output contains a sealed value

### Requirement: Unresolved is not a result

#### Scenario: Pending runs
- **WHEN** a config run has accepted null
- **THEN** it counts as pending, appears in no mean and no win or loss, and a packet missing one config is excluded from the paired comparison with a count

#### Scenario: No accepted investigation
- **WHEN** a config has zero accepted runs
- **THEN** usd per accepted is null, not zero

#### Scenario: Extra work does not help
- **WHEN** full_team's paired difference over one_researcher has an interval including 0
- **THEN** the report flags no_gain

### Requirement: Rejected ideas stay findable

#### Scenario: Retrieve a rejected hypothesis
- **WHEN** a hypothesis was logged below_gate with a reason
- **THEN** find returns it with the reason and date, and a retired belief and a rejected assessment are returned by the same query

#### Scenario: Registry shows assessment
- **WHEN** a decision revision has an approve assessment on its blinded packet
- **THEN** decisions lists assessment approve with the packet hash, and unassessed otherwise
