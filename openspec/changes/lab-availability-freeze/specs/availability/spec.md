# availability

## ADDED Requirements

### Requirement: Only the pregame view is frozen

#### Scenario: Hindsight refused
- **WHEN** a freeze is requested for a date whose games are final
- **THEN** it is refused and nothing is written

#### Scenario: Stale snapshot
- **WHEN** a club's newest snapshot at the cutoff is older than 30 hours
- **THEN** the club is recorded unverified and no pitcher row is written for it

### Requirement: States follow evidence

#### Scenario: Injured list
- **WHEN** an open absence episode known by the cutoff exists for the pitcher
- **THEN** the row is confirmed_unavailable with the transaction as its source

#### Scenario: Not on the active roster
- **WHEN** the pitcher is on the 40-man snapshot but not the active snapshot
- **THEN** the row is confirmed_unavailable with the snapshot as its source

#### Scenario: Active is not available
- **WHEN** the pitcher is active with no absence and no report
- **THEN** the row is unknown, and an attributed available report makes it confirmed_available

#### Scenario: Later information
- **WHEN** an absence is observed after the cutoff
- **THEN** the frozen row does not change

### Requirement: Prior workload is dated before the game

#### Scenario: Window
- **WHEN** a pitcher threw 20 pitches the day before and 30 on game day
- **THEN** pitches_d1 is 20 and the game-day pitches are in no field

#### Scenario: Role
- **WHEN** a pitcher started a game in the last 30 days
- **THEN** his role is starter, and with only relief appearances it is reliever

### Requirement: The report states what is verified

#### Scenario: Verified fraction
- **WHEN** a club has 13 pitchers, 2 confirmed unavailable and none confirmed available
- **THEN** its verified fraction is 2 of 13 and the other 11 are unknown
