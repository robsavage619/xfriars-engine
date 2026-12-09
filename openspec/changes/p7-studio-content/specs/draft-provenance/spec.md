# draft-provenance

## Purpose

Every draft says where its numbers came from and how current they are.

## ADDED Requirements

### Requirement: No source, no approval

Each draft SHALL show the data sources and through date behind its numbers, and a draft with no source SHALL NOT be approvable.

#### Scenario: Draft without a source

- **WHEN** a draft has no source line
- **THEN** the approve action is refused
