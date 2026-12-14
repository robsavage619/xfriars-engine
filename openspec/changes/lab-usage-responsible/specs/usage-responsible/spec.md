# usage-responsible

## ADDED Requirements

### Requirement: Responsible runs are verified

#### Scenario: Totals match
- **WHEN** responsible runs are summed over a season
- **THEN** they equal total event runs within 0.1 percent or the run aborts before scoring

#### Scenario: Inherited runner
- **WHEN** a runner left by pitcher A scores against pitcher B
- **THEN** the run counts toward A's responsible runs and toward the series target

### Requirement: Comparability

#### Scenario: Same target
- **WHEN** attribution changes
- **THEN** every arm still scores the same mound-run series totals and the same series

#### Scenario: Ratio scaling
- **WHEN** a pitcher's responsible rate equals the league responsible rate
- **THEN** the predicted mean equals the league arm's

### Requirement: The decision-sized measure is fixed first

#### Scenario: Manifest
- **WHEN** scoring starts
- **THEN** the manifest holds k, half-life, decision_threshold, seasons, seed and prior_exposure, and a changed manifest under the same name is refused

#### Scenario: Labels
- **WHEN** the slope interval, D and the CRPS comparison are known
- **THEN** the label follows the rules and the output states b, its interval, D, b times D and the threshold

#### Scenario: Windows disagree
- **WHEN** a second look has the opposite direction from the primary
- **THEN** the label is `inconclusive`
