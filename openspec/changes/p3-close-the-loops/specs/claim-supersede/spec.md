# claim-supersede

## Purpose

One live card per claim: a restated number retires the card it replaces.

## ADDED Requirements

### Requirement: A changed number retires the old card

When a claim is re-emitted with a new figure, the earlier card for the same claim SHALL be marked superseded, including when the new figure is suppressed as dull or unfunded.

#### Scenario: Machado home run leader

- **WHEN** the home run leader claim is emitted at 206 and later at 213
- **THEN** one card is live and the other is superseded

### Requirement: One card per claim in a batch

When one batch holds several figures for one claim, the engine SHALL keep one card for it.

#### Scenario: Two figures in one run

- **WHEN** a single run emits two figures for the same claim
- **THEN** one card remains new
