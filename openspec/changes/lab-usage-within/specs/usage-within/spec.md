# usage-within

## ADDED Requirements

### Requirement: Context cannot drive the slope

#### Scenario: Shift invariance
- **WHEN** a constant is added to every rate of one unit's pitchers
- **THEN** the within-series slope is unchanged

#### Scenario: Context only
- **WHEN** rates differ across teams but not within any bullpen
- **THEN** the within-series slope interval includes 0 while a between-series slope is positive

#### Scenario: Real differences
- **WHEN** rates differ within bullpens and runs follow them
- **THEN** the slope interval includes 1

### Requirement: The ceiling comes first

#### Scenario: Unreachable threshold
- **WHEN** `D_within` is below the decision threshold
- **THEN** the output states that no calibration can reach it before any label

#### Scenario: Labels
- **WHEN** the slope interval and `D_within` are known
- **THEN** the label follows the rules and the output states b, its interval, `D_within`, b times `D_within` and the threshold

### Requirement: Disclosure

#### Scenario: Selection
- **WHEN** a result is reported
- **THEN** it carries the note that usage is chosen by game state and the slope is an association

#### Scenario: Manifest
- **WHEN** scoring starts
- **THEN** the manifest holds seasons, seed, k, half-life, threshold and prior_exposure, and a changed manifest under the same name is refused
