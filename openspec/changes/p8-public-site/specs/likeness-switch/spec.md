# likeness-switch

## Purpose

One flag removes every player headshot and team logo from cards and the site on the same day a takedown arrives.

## ADDED Requirements

### Requirement: One flag turns both off

A single setting SHALL remove headshots and team logos from every card template and every site page, and renders SHALL still pass their layout gates with it on.

#### Scenario: Takedown notice

- **WHEN** the flag is set and cards are re-rendered
- **THEN** no card or page shows a headshot or team logo and every render passes

### Requirement: Names are plain text

Team and player names SHALL appear in plain text only. The site SHALL NOT use a club wordmark, mascot or uniform imagery.

#### Scenario: Page audit

- **WHEN** the site's images are listed
- **THEN** none is a club wordmark, mascot or uniform
