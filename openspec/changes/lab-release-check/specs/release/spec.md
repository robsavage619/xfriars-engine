# release

## ADDED Requirements

### Requirement: Explicit passes

#### Scenario: Omitted check
- **WHEN** a required check is absent from the results, not run, or failed
- **THEN** the release fails and names it

#### Scenario: Cross-source person
- **WHEN** a study compares players across sources
- **THEN** C1 to C5 and the cross-source-person capability are required

### Requirement: The cohort cannot shrink silently

#### Scenario: Excluded players
- **WHEN** a cohort ID is unmapped, ambiguous or unseen
- **THEN** it is listed with its reason, counted, and fails the release until an exception is accepted for it

#### Scenario: Exception before lookup
- **WHEN** an exception is requested for an ID the lookup shows as mapped
- **THEN** it is refused

### Requirement: Fields, dates and the pinned input

#### Scenario: Missing field or short dates
- **WHEN** a named field does not exist or its date range does not cover the study window
- **THEN** the release fails and names it

#### Scenario: Recorded
- **WHEN** a release runs, pass or fail
- **THEN** a row stores every status, the counts, the excluded IDs and the Trade Lab version
