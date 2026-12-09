# roster-truth

## Purpose

The stored roster, transactions and contract terms match the live club, so every card features players who are on the team and available.

## ADDED Requirements

### Requirement: Roster matches the 40-man

After a sync, the stored roster SHALL equal the live 40-man roster.

#### Scenario: Roster diff after sync

- **WHEN** a sync finishes and the stored roster is compared to the live 40-man
- **THEN** no player is missing and no player is extra

### Requirement: One row per transaction

Transactions SHALL be stored keyed on transaction id, so a move that the feed returns once per player is stored once.

#### Scenario: Multi-player trade

- **WHEN** the feed returns the Duran trade four times, once per player
- **THEN** the trade is stored as one transaction

### Requirement: Contracts cover new signings

Contract terms SHALL be available for players signed after the season ends.

#### Scenario: December signing

- **WHEN** `dollar_per_war` is asked to price a December 2026 signing
- **THEN** the contract terms are found and the price is computed
