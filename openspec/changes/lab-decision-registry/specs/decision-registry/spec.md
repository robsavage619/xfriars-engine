# decision-registry

## ADDED Requirements

### Requirement: Revisions are immutable and ordered

#### Scenario: Two identical submissions race
- **WHEN** two processes register the same packet at once
- **THEN** exactly one lab_events row, one set of manifest and dependency rows, and both callers receive the same digest or one gets a visible lock error and none a partial write

#### Scenario: Divergent retry
- **WHEN** a different packet claims an existing (case_id, revision)
- **THEN** reject and leave stored rows byte-identical

#### Scenario: Mismatched parent
- **WHEN** revision 2 names a previous digest that is not revision 1's digest, or revision 3 arrives without revision 2
- **THEN** reject with no writes

#### Scenario: Interrupted registration
- **WHEN** the process dies after the event insert and before dependency rows
- **THEN** after restart none of the three exist and the same packet registers cleanly

### Requirement: A correction invalidates only its dependents

#### Scenario: Late correction
- **WHEN** evidence E1 is re-registered with a new sha256 and case A cites E1 while case B cites only E2
- **THEN** A's latest revision reports current=false with EVIDENCE_CORRECTED/E1, B stays current, and A's stored verdict bytes are unchanged

#### Scenario: Replacement revision
- **WHEN** A revision 2 cites the corrected E1
- **THEN** revision 2 is current, revision 1 reports SUPERSEDED_REVISION and is still retrievable

### Requirement: Registration refuses unusable input

#### Scenario: Expired at registration
- **WHEN** now equals expires
- **THEN** reject and write nothing

#### Scenario: Unknown study link
- **WHEN** studies names an ID absent from study_dossiers
- **THEN** reject and write nothing

#### Scenario: Blocked verdict is kept
- **WHEN** a well-formed packet evaluates to blocked
- **THEN** record it, exit 1, and list it as current with disposition blocked

#### Scenario: Supplied result is ignored
- **WHEN** the input file contains a result digest field
- **THEN** reject as an unknown field
