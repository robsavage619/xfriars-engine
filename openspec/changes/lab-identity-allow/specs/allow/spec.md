# allow

## ADDED Requirements

### Requirement: Entries come only from rules

#### Scenario: Dry run
- **WHEN** identity-allow runs without --write
- **THEN** it prints counts per rule and every unmatched ID and writes nothing

#### Scenario: No rule fits
- **WHEN** an unmapped ID fits no rule
- **THEN** it is listed and no entry is written for it

### Requirement: No silent overwrite

#### Scenario: Different reason
- **WHEN** an entry exists for the ID with a different reason
- **THEN** the run refuses and writes nothing

#### Scenario: Same reason
- **WHEN** the same entry exists
- **THEN** it is skipped and counted

### Requirement: Rules mean what they say

#### Scenario: Partly matched games
- **WHEN** an ID appears in one game-log game and one unmatched game
- **THEN** outside_game_logs does not match it

#### Scenario: Major league record
- **WHEN** a Lahman player with no external ID has an NL or AL row
- **THEN** no_id_no_major_record does not match
