# pitching-detectors

## Purpose

Pitching changes are detected under the same statistical guards as hitting.

## ADDED Requirements

### Requirement: Pitching detectors follow the guards

Velocity change, pitch-mix change and new-pitch detectors SHALL each emit rarity evidence and SHALL follow the same FDR family rules and wealth budget as hitting detectors.

#### Scenario: Velocity drop

- **WHEN** a starter's velocity drops by a rare amount
- **THEN** a candidate is emitted with rarity evidence and counted in its FDR family
