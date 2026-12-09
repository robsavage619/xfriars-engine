# player-percentile-bars

## Purpose

Player pages show the percentile bars fans already know how to read.

## ADDED Requirements

### Requirement: Every rostered player with data has bars

Each player on the 40-man with rows in `statcast_batter_percentile_ranks` SHALL have percentile bars on his page.

#### Scenario: 40-man with data

- **WHEN** player pages are built
- **THEN** every such player has bars

### Requirement: Bars use the familiar form

Percentile bars SHALL use a blue to red scale on a shared 0 to 100 axis with the value on each bar, sorted so the weakest mark stays visible.

#### Scenario: Mixed profile

- **WHEN** a player has marks from the 9th to the 100th percentile
- **THEN** every mark is shown in order with its number
