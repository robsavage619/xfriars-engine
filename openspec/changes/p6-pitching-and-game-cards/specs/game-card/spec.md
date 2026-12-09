# game-card

## Purpose

One fixed format after every final: score, turning point, one hitter note and one pitcher note.

## ADDED Requirements

### Requirement: A card for every game

The engine SHALL produce a per-game card for every final, and SHALL report by name any game it could not produce a card for.

#### Scenario: Replay the 2026 schedule

- **WHEN** the 2026 schedule is replayed
- **THEN** 162 cards are produced and none is skipped without a report

### Requirement: Cards queue after each final

The scheduled job SHALL render the start summary and per-game cards after each final and queue them to the Board.

#### Scenario: Morning after a game

- **WHEN** a game finished last night
- **THEN** both cards are on the Board in the morning
