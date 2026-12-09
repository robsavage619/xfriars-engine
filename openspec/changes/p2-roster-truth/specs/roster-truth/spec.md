# roster-truth

## Purpose

The stored roster, transactions and contract terms match the live club, so every card features players who are on the team and available.

## ADDED Requirements

### Requirement: Roster matches the 40-man

After a sync, the stored 40-man for the coming season SHALL equal the live 40-man roster. A finished season's roster is kept apart from it.

#### Scenario: Roster diff after sync

- **WHEN** a sync finishes and the stored 40-man is compared to the live 40-man
- **THEN** no player is missing and no player is extra

### Requirement: One row per transaction

Transactions SHALL be stored keyed on transaction id, so a move that the feed returns once per player is stored once.

#### Scenario: Multi-player trade

- **WHEN** the feed returns the Duran trade four times, once per player
- **THEN** the trade is stored as one transaction

### Requirement: Contracts cover new signings

Contract terms for the coming season SHALL be available for players who joined after the season ended.

#### Scenario: December signing

- **WHEN** a December arrival such as Duran is looked up in the 2027 contracts
- **THEN** his 2027 salary and club are found. A price per WAR is computed only for a season that has been played
