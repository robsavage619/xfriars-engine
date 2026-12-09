# prediction-log

## Purpose

The account keeps a graded record of its own falsifiable calls.

## ADDED Requirements

### Requirement: Daily runs log predictions

Each `daily` run SHALL log the falsifiable calls it makes and SHALL grade calls that have matured.

#### Scenario: First run of 2027

- **WHEN** `pad daily` runs and makes a luck call
- **THEN** the call is a row in `predictions` with a maturity date

### Requirement: No retroactive calls

The scorecard SHALL contain only calls that were logged before their outcome was known.

#### Scenario: July 18 reads

- **WHEN** the scorecard is built
- **THEN** it contains no call dated before the first logged run
