# scorecards

## ADDED Requirements

### Requirement: Paired baseball scoring

#### Scenario: Matched keys only
- **WHEN** a method and the baseline scored different subject-dates
- **THEN** the paired comparison uses the matched keys and reports how many were dropped

#### Scenario: Win direction
- **WHEN** the method has the smaller error
- **THEN** the paired difference is positive and its interval is clustered by subject

### Requirement: Agent roles must earn their cost

#### Scenario: No gain
- **WHEN** an arm with at least the minimum runs does not beat the arm before it on net value per run
- **THEN** it is flagged no_gain

#### Scenario: Unblind review
- **WHEN** a run was not blind
- **THEN** it is counted and excluded from net value

### Requirement: Journalism ignores engagement

#### Scenario: Counts
- **WHEN** events are recorded
- **THEN** the scorecard reports counts, corrections per published item and the understanding pass rate, and no engagement figure exists

### Requirement: Frozen production changes

#### Scenario: Missing field
- **WHEN** a frozen change lacks a required field
- **THEN** it is refused and nothing is written

#### Scenario: Hold
- **WHEN** the prospective sample is small, the interval does not clear the minimum, a subgroup degrades, calibration is off or a gate is missing
- **THEN** the verdict is hold and names each failure

#### Scenario: Revert
- **WHEN** input_valid is recorded false
- **THEN** the verdict is revert regardless of the numbers

#### Scenario: Eligible, not promoted
- **WHEN** every criterion holds
- **THEN** the verdict is promote_eligible and nothing is promoted
