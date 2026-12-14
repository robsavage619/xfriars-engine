# rehearsal

## ADDED Requirements

### Requirement: The plan is fixed before outcomes

#### Scenario: Cutoffs
- **WHEN** a season opens on March 30 and ends on September 28
- **THEN** cutoffs fall 30, 60, 90 and so on days after March 30, and the last has at least 30 days left

#### Scenario: Excluded seasons
- **WHEN** the season is 2020 or a season whose PA check fails
- **THEN** it is refused and named in the report

#### Scenario: Plan hash
- **WHEN** the same seasons are planned twice
- **THEN** the plan hash is identical

### Requirement: Forecasts use only the past

#### Scenario: Later rows
- **WHEN** plate appearances dated after the cutoff are added
- **THEN** the cohort and all three forecasts are unchanged

#### Scenario: Cohort rule
- **WHEN** a hitter has 99 plate appearances at the cutoff
- **THEN** he is not in the cohort, and a hitter with 100 is

#### Scenario: Regression
- **WHEN** a hitter has 220 denominator plate appearances
- **THEN** the actual-wOBA forecast is the midpoint of his wOBA and the league wOBA

#### Scenario: Missing estimates
- **WHEN** more than 5 percent of a hitter's denominator plate appearances are batted balls with no estimate
- **THEN** he is blocked for every forecast and counted as blocked

### Requirement: Scoring is on future events only

#### Scenario: Window
- **WHEN** the cutoff is June 1
- **THEN** the outcome uses plate appearances dated June 2 through July 1

#### Scenario: No opportunity
- **WHEN** a cohort hitter has no plate appearance in the window
- **THEN** he is counted as zero opportunity and not scored

#### Scenario: Later rows beyond the window
- **WHEN** plate appearances after the window are added
- **THEN** the outcome is unchanged

### Requirement: The summary reports dependence and attrition

#### Scenario: Clustering
- **WHEN** a hitter appears in several windows
- **THEN** the interval resamples hitters, and the same seed gives the same interval

#### Scenario: Labeled
- **WHEN** the report is printed
- **THEN** it says exploratory and declares no winner
