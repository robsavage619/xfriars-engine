# absence

## ADDED Requirements

### Requirement: Wording is classified, not guessed

#### Scenario: Retroactive placement
- **WHEN** a leg says "placed X on the 10-day injured list retroactive to June 29, 2018"
- **THEN** the episode's `start_date` is 2018-06-29 and `placed_date` is the leg's effective date

#### Scenario: Old and new names
- **WHEN** legs say "disabled list" and "injured list", with or without a hyphen in "10 day"
- **THEN** both classify with the same `reason` of `injury`

#### Scenario: Special list
- **WHEN** a leg places a player on the bereavement list
- **THEN** its `reason` is `bereavement`, not `injury`

#### Scenario: Recall with placement
- **WHEN** a recall leg ends "Placed on the 60-day injured list"
- **THEN** it classifies as a placement

### Requirement: Episodes pair honestly

#### Scenario: Open stays open
- **WHEN** a placement has no later activation
- **THEN** the episode is `open` with no `end_date`

#### Scenario: Transfer
- **WHEN** a player moves from the 10-day to the 60-day list
- **THEN** one episode holds both lists in order

#### Scenario: Placed twice
- **WHEN** a second placement arrives for a key with an open episode
- **THEN** the first closes as `superseded` and is counted

#### Scenario: Activation with nothing open
- **WHEN** an activation has no open episode
- **THEN** it is counted as an orphan and no episode is made

#### Scenario: Bare activation
- **WHEN** a leg says "activated X." with no list named and an episode is open
- **THEN** the episode closes at that date

#### Scenario: Duplicate leg
- **WHEN** a second placement arrives for the same player and list on the placement date
- **THEN** it is ignored and counted in `duplicate_placements`

#### Scenario: Ended by a move
- **WHEN** an open episode's player is released on a later date
- **THEN** the episode stays `open` and records `next_move_kind` released with that date

#### Scenario: Rehab
- **WHEN** a rehab assignment arrives during an open episode
- **THEN** `rehab_count` rises and the episode stays open

### Requirement: Dates are required and mean what they say

#### Scenario: Dated versus known
- **WHEN** a placement took effect on 2020-05-01 but was first observed on 2020-05-09
- **THEN** `dated` as of 2020-05-05 shows it and `known` as of 2020-05-05 does not

#### Scenario: Return not yet observed
- **WHEN** the activation was first observed after the as-of date
- **THEN** on the `known` basis the episode is open

#### Scenario: Missing argument
- **WHEN** `episodes` is called without a date or a basis
- **THEN** it raises a `TypeError`

### Requirement: The check names every gap

#### Scenario: Unclassified wording
- **WHEN** a leg matches list wording but no rule classifies it
- **THEN** the check lists it and exits 1

#### Scenario: Level
- **WHEN** a leg's club is not one of the 30 MLB clubs
- **THEN** its episode has level `minor`
