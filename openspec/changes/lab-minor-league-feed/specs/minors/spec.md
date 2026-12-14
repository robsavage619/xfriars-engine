# minors

## ADDED Requirements

### Requirement: Membership is season-specific

#### Scenario: Mexican League excluded
- **WHEN** a Triple-A team has a parent organization that is not an MLB club
- **THEN** it is stored as not affiliated and its lines are dropped and counted

#### Scenario: Membership changes
- **WHEN** a team's parent organization differs between two seasons
- **THEN** each season has its own row

### Requirement: Lines are daily, immutable and versioned

#### Scenario: One row per player-team-day
- **WHEN** a player has two games on one day for one team
- **THEN** one row holds games = 2

#### Scenario: Reload
- **WHEN** the same day is loaded twice with identical data
- **THEN** no row is added, and a corrected value adds a new version

#### Scenario: Outs
- **WHEN** a pitcher's innings are 1.1
- **THEN** outs is 4, and a feed row whose outs disagree is counted

### Requirement: Fetches are accounted for

#### Scenario: Empty day versus failure
- **WHEN** a day returns no splits
- **THEN** a load row with status ok and zero rows exists, and a failed fetch is a failed row that fails the check

### Requirement: Reconciliation to season totals

#### Scenario: Sum matches
- **WHEN** daily hitting lines for a sport sum to the official PA, AB, H, HR, BB and SO within 0.1 percent
- **THEN** the check passes, and one large gap fails it and names the field

### Requirement: Moves are checked against transactions

#### Scenario: Promotion with a transaction
- **WHEN** a player moves from one team to another and a leg falls between his last and first dates
- **THEN** the move counts as matched, and without one it counts as unmatched in the level's share
