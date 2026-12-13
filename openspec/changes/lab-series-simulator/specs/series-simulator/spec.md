# series-simulator

## ADDED Requirements

### Requirement: Alternatives are paired and conserve outs

#### Scenario: Identical actions
- **WHEN** a challenger maps every slot to the same pitchers as hold
- **THEN** its gain over hold is exactly 0 in every draw and scenario

#### Scenario: Conservation of outs
- **WHEN** any draw is simulated
- **THEN** each option's allocated outs per game equal the demand for that game exactly, or the run stops with UNALLOCATED and writes nothing

#### Scenario: A promotion vacates a slot
- **WHEN** a pitcher moves from the seventh slot to the ninth
- **THEN** the seventh slot's outs go to the mapped replacement and the replacement's outs count against his per-game maximum

#### Scenario: Draw order does not matter
- **WHEN** the generated draws are reordered across all options and scenarios together
- **THEN** the replay verdict and selected option are unchanged

### Requirement: Runs are reproducible

#### Scenario: Same inputs and seed
- **WHEN** simulate runs twice with identical files and flags
- **THEN** the output bytes are identical and an existing different file at the target is refused

#### Scenario: Option independence of the stream
- **WHEN** an unrelated challenger is added to the options file
- **THEN** the existing options' outcome arrays are unchanged

### Requirement: Unknowns are not guessed

#### Scenario: Unknown availability
- **WHEN** a challenger places a pitcher with unknown availability
- **THEN** the option has eligibility unknown with null outcomes and the replay defers

#### Scenario: Confirmed unavailable
- **WHEN** a challenger places a confirmed unavailable pitcher
- **THEN** the option has eligibility no with a dated reason and null outcomes

#### Scenario: Hold is unusable
- **WHEN** hold names a confirmed unavailable pitcher
- **THEN** no output is written and the exit is nonzero

### Requirement: Error is reported by kind

#### Scenario: More draws stabilize the ranking
- **WHEN** the same options run at 200 and 1,800 draws, and a clearly separated pair of challengers runs at 2,500 draws over six seeds
- **THEN** the standard error ratio is between 2 and 4.5 (3 expected) and the ranking by mean gain is identical across the six seeds

#### Scenario: Model uncertainty is separate
- **WHEN** rate_sd is 0 in the model
- **THEN** the model-uncertainty share is 0 and the replay outcomes still vary through run noise

### Requirement: Calibration gates the label

#### Scenario: Model does not beat the benchmark
- **WHEN** the paired interval includes 0 or the series count is below the minimum
- **THEN** calibrate exits nonzero with failed or insufficient and the diagnostics stay exploratory

#### Scenario: A perfect model on its own data
- **WHEN** the held-out table is generated from the model itself with known rates
- **THEN** calibrate passes, and with the rates replaced by the benchmark's it does not
