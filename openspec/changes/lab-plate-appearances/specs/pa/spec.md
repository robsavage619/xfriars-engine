# pa

## ADDED Requirements

### Requirement: One row per completed appearance

#### Scenario: Last pitch decides
- **WHEN** an at-bat has three pitches and the event is on the third
- **THEN** the view has one row for it, taken from the third pitch

#### Scenario: Incomplete at-bat
- **WHEN** an at-bat's last pitch has no event
- **THEN** it is absent from the view and counted as incomplete by the check

#### Scenario: Denominators
- **WHEN** a walk, a sacrifice fly and a truncated appearance are in the data
- **THEN** `is_ab` is false for all three and `is_pa` is false only for the truncated one

#### Scenario: Batting team
- **WHEN** the half is top
- **THEN** `batting_team` is the away team

### Requirement: Daily totals

#### Scenario: Totals match the rows
- **WHEN** a batter has two appearances on a date, a single and a strikeout
- **THEN** `league_hitter_days` shows PA 2, AB 2, H 1, SO 1 and sums the wOBA numerator and denominator

### Requirement: Coverage is checked by game ID

#### Scenario: Missing game offset by an extra
- **WHEN** one scheduled game is absent and another game ID not on the schedule is present
- **THEN** the check lists both and fails

#### Scenario: Through date
- **WHEN** `through` is a date before the season ends
- **THEN** only scheduled finals on or before it are required

#### Scenario: Duplicate pitch
- **WHEN** a pitch key appears twice
- **THEN** the check reports the count and fails

### Requirement: Reconciliation names its gaps

#### Scenario: League totals gate
- **WHEN** derived league PA matches Lahman's AB + BB + HBP + SF + SH within tolerance
- **THEN** the check passes, and it fails when one extra appearance pushes the gap past tolerance

#### Scenario: One batter off
- **WHEN** one batter's derived PA differs from `player_season_batting`
- **THEN** that batter is in the largest-differences list with both numbers, and the check still passes if the league totals match

### Requirement: The append records its checks

#### Scenario: Complete day
- **WHEN** an appended day has every scheduled final present
- **THEN** the run's `games_complete` check is true

#### Scenario: Missing game
- **WHEN** a scheduled final has no pitches
- **THEN** `games_complete` is false and names the game

#### Scenario: No schedule
- **WHEN** an appended day has pitches and no schedule rows
- **THEN** `games_complete` is false with detail `unverifiable`
