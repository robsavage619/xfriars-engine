# rights-import

## ADDED Requirements

### Requirement: Import is read only, dated and repeatable

#### Scenario: Source untouched
- **WHEN** the importer runs against the Trade Lab database
- **THEN** it opens the file read-only and the source bytes are unchanged afterward

#### Scenario: Same data twice
- **WHEN** the same source rows are imported a second time
- **THEN** no new contract, payroll, prospect or draft rows are written and the manifest says so

#### Scenario: Count mismatch
- **WHEN** a table's imported row count differs from the source count
- **THEN** the import writes nothing and exits nonzero naming the table

#### Scenario: Rejected rows
- **WHEN** a contract row has no integer player ID
- **THEN** it is counted as rejected in the manifest and is not stored

### Requirement: Nothing from later reaches an earlier decision

#### Scenario: Observed after the date
- **WHEN** `known_as_of(2024-06-01)` runs and a contract row has `observed_on` 2026-11-12
- **THEN** that row is not returned

#### Scenario: No default date
- **WHEN** `known_as_of` is called without a date
- **THEN** it raises and returns nothing

#### Scenario: Thin result is reported
- **WHEN** a past date returns no rows for a table
- **THEN** the report says the table had nothing observed by that date and does not substitute the latest import

### Requirement: Consent is unknown until sourced

#### Scenario: Default
- **WHEN** an import completes
- **THEN** `consent_terms` has no rows from it and `consent_state` returns `unknown` for every player and term kind

#### Scenario: Disputed blocks
- **WHEN** a consent row has state `disputed`
- **THEN** `consent_state` returns `disputed` and a caller treating `unknown` as a block treats it the same

### Requirement: Payroll cross check

#### Scenario: Wildly different sources
- **WHEN** a team-season's summed contract amounts are under half or over one and a half times its payroll figure
- **THEN** the import fails and names the team and season

#### Scenario: Modest gap
- **WHEN** the ratio is 0.8
- **THEN** the import passes and the ratio is stored and printed

### Requirement: Coverage report

#### Scenario: Padres roster
- **WHEN** the report runs with a roster snapshot present
- **THEN** it lists counts of roster players with a contract row, an option state, a confirmed consent state and a prospect or draft record, and the observation span per table

#### Scenario: No roster snapshot
- **WHEN** no roster snapshot exists
- **THEN** it says so and prints the table-level counts only
