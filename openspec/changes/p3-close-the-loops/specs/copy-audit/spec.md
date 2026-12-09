# copy-audit

## Purpose

Every piece of copy, whatever path it took, passes the humanizer, the tell audit and the digit audit before it can ship.

## ADDED Requirements

### Requirement: Pasted drafts get the tell audit

Draft ingest SHALL run the tell audit on pasted model output and SHALL report every tell it finds. The audit flags and does not rewrite or reject the draft.

#### Scenario: Pasted draft with a tell

- **WHEN** a pasted draft contains a banned tell
- **THEN** the draft is flagged, the tell is named and the summary says to fix it before posting

### Requirement: Digit audit covers all copy

The digit audit SHALL run on tweets, long-form articles and daily captions.

#### Scenario: Long-form number mismatch

- **WHEN** an article contains a number that is not in its facts
- **THEN** the article fails the audit

### Requirement: Digits are checked against their claim

The digit audit SHALL check each number against the fact it states. A number that exists elsewhere in the facts SHALL NOT pass for a different claim.

#### Scenario: Right number, wrong claim

- **WHEN** a caption states a player's home run total using a number that appears in the facts only as his rank
- **THEN** the caption fails the audit

### Requirement: Humanize before audit

Copy SHALL be humanized first and digit audited second.

#### Scenario: Humanizer changes a number

- **WHEN** humanizing alters a figure
- **THEN** the digit audit that follows catches it
