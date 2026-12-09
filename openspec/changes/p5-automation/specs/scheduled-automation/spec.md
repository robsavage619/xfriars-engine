# scheduled-automation

## Purpose

Sync and the daily story run on a schedule on the always-on machine, with one writer to the database and failures that are seen.

## ADDED Requirements

### Requirement: The server is the single writer

Scheduled jobs SHALL change the database only by calling the Studio server's API.

#### Scenario: Sync while the Studio is open

- **WHEN** the scheduled sync runs while the Studio is serving requests
- **THEN** the sync completes with no database lock error

### Requirement: The server survives a reboot

The Studio server SHALL start again on its own after the machine reboots.

#### Scenario: Reboot

- **WHEN** the always-on machine reboots
- **THEN** the Studio answers without anyone starting it

### Requirement: Sync cadence follows the season

In season, a full sync SHALL run nightly after the last West Coast game. In the offseason, transactions and roster SHALL sync daily and the rest weekly.

#### Scenario: Morning after a game day

- **WHEN** the nightly sync has run
- **THEN** every table's latest date is yesterday

### Requirement: A card is queued each morning

The daily job SHALL grade due predictions, find the story, render it and queue it to the Board.

#### Scenario: Morning check

- **WHEN** Rob opens the Board in the morning
- **THEN** a card from the overnight run is queued

### Requirement: Failures are loud

A failed or stale run SHALL exit non-zero and SHALL show in the coverage panel.

#### Scenario: A night without network

- **WHEN** the sync cannot reach its sources
- **THEN** the coverage panel shows STALE the next morning

### Requirement: Posting stays manual

No scheduled job SHALL post to X.

#### Scenario: Overnight run

- **WHEN** the daily job finishes
- **THEN** the card is queued for review and nothing is posted

### Requirement: The Studio is never public

The Studio SHALL be reachable only on the machine itself or over an SSH forward or private network.

#### Scenario: Remote use

- **WHEN** Rob opens the Studio from the laptop
- **THEN** the connection goes through the private tunnel and no public URL exists
