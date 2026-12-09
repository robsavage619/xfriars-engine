# scout-leads

## Purpose

Scout surfaces leads from the candidates the detectors already produced, with their novelty and dedup intact.

## ADDED Requirements

### Requirement: Scout reads the candidate table

Scout SHALL draw its leads from `stat_candidates`.

#### Scenario: Shipped claim

- **WHEN** a candidate has been shipped or rejected
- **THEN** scout does not surface it again
