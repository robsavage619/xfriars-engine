# glossary-coverage

## Purpose

Every stat a card can show has a plain-language gloss.

## ADDED Requirements

### Requirement: Every registry metric has a gloss

Every metric in the registry SHALL have a glossary entry that says what it means and where a value ranks.

#### Scenario: Metric without a gloss

- **WHEN** a registry metric has no glossary entry
- **THEN** a test fails and names the metric

#### Scenario: OPS

- **WHEN** `glossary.explain` is asked about an OPS of .612
- **THEN** it returns a gloss
