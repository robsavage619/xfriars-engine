# story-depths

## Purpose

Each piece is published at three depths: the verdict, the gloss and the proof.

## ADDED Requirements

### Requirement: Exports carry three depths

Each exported card SHALL carry a plain verdict with one number and its rank, a gloss of the stat with what average looks like, and the proof: sample size, control, source and query.

#### Scenario: Story page

- **WHEN** a story page renders
- **THEN** it shows sample size and source without a second fetch

### Requirement: Depths map to X

On X the three depths SHALL be the card, the first reply and the link.

#### Scenario: A posted piece

- **WHEN** a piece is prepared for posting
- **THEN** it has a card, a first reply with the gloss and a link to the proof
