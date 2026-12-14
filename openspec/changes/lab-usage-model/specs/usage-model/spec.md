# usage-model

## ADDED Requirements

### Requirement: No leakage across the rolling origin

#### Scenario: Future events
- **WHEN** events on or after a series start date change
- **THEN** that series' rates, fatigue inputs and shock are unchanged

#### Scenario: Test outcomes
- **WHEN** test season runs change
- **THEN** every fit for that season and earlier is byte identical

#### Scenario: Shock season
- **WHEN** the shock sd is fit
- **THEN** rates come only from seasons before the shock season

### Requirement: Arms are comparable

#### Scenario: Own shock
- **WHEN** an arm is scored
- **THEN** its shock sd comes from its own residuals on the shock season

#### Scenario: Placebo
- **WHEN** the placebo arm is built with the same seed twice
- **THEN** it permutes the same rates the same way and keeps the multiset of rates

#### Scenario: Same series
- **WHEN** arms are compared
- **THEN** every arm scores the same series with the same draws count and CRPS code

### Requirement: The verdict states what it can rule out

#### Scenario: Null with power
- **WHEN** the interval spans 0 and `detectable` is at most `meaningful_gain`
- **THEN** the label is `no_detectable_effect` and the output states `detectable`

#### Scenario: Null without power
- **WHEN** the interval spans 0 and `detectable` exceeds `meaningful_gain`
- **THEN** the label is `inconclusive`

#### Scenario: Placebo
- **WHEN** `pitcher` does not beat `placebo` with an interval below 0
- **THEN** the label is `placebo_not_beaten` even if it beat `league`

#### Scenario: Pre-registration
- **WHEN** scoring starts
- **THEN** the manifest already holds seasons, seed, constants, `meaningful_gain` and `prior_exposure`, and a changed manifest hash is refused against an existing ledger line for the same name

### Requirement: Disclosure

#### Scenario: Second look
- **WHEN** the 2023 to 2025 confirmation is scored
- **THEN** the output and ledger line carry `second_look: true`
