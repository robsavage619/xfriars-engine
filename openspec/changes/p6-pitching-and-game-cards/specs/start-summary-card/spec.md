# start-summary-card

## Purpose

One page that sums up a single start: line, pitch mix, velocity against his earlier starts, whiffs by pitch and location.

## ADDED Requirements

### Requirement: A card for any start

The engine SHALL render a start summary card for any Padres start in a covered season, and the card SHALL pass the digit audit.

#### Scenario: Any 2026 start

- **WHEN** a 2026 Padres start is requested
- **THEN** a card renders and passes the digit audit

#### Scenario: First start

- **WHEN** the pitcher has no earlier start to compare against
- **THEN** the card shows a baseline note instead of a velocity delta

#### Scenario: Short outing

- **WHEN** the pitcher throws fewer than 50 pitches
- **THEN** the card carries a "Short outing" tag

#### Scenario: Postseason start

- **WHEN** the start is a postseason game
- **THEN** the card renders with a "Postseason" tag
