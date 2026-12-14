# usage-state

## ADDED Requirements

### Requirement: Entry state is read correctly

#### Scenario: Fielding lead
- **WHEN** the fielding team is the home team and leads 5 to 3 at the pitcher's first event
- **THEN** the lead is +2, and the same score with the fielding team away gives the opposite sign when the home team leads

#### Scenario: First event only
- **WHEN** a pitcher faces several batters
- **THEN** the state comes from his first event of the game

### Requirement: Selection on state is separated from skill

#### Scenario: State only
- **WHEN** all pitchers have equal true rates and state steers both usage and run rate
- **THEN** `b_raw` is positive and the `b_state` interval includes 0

#### Scenario: Real differences
- **WHEN** pitchers differ and state steers usage the same way
- **THEN** the `b_state` interval lies above 0

### Requirement: Reporting

#### Scenario: Attenuation
- **WHEN** a result is reported
- **THEN** it states `b_raw`, `b_state`, their intervals, the attenuation, `effect_state` and the unobserved-selection caveat

#### Scenario: Manifest
- **WHEN** scoring starts
- **THEN** the manifest holds seasons, seed, k, buckets, threshold and prior_exposure, and a changed manifest under the same name is refused
