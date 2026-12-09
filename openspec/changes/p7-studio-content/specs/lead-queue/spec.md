# lead-queue

## Purpose

One ranked list of leads that explains its own ranking and does not repeat itself.

## ADDED Requirements

### Requirement: Leads rank on three named scores

The Desk and Triage SHALL rank leads from `stat_candidates` by surprise, relevance and reliability and SHALL show the three scores for each lead.

#### Scenario: Top lead

- **WHEN** Rob opens the Desk
- **THEN** the top lead names its surprise, relevance and reliability scores

### Requirement: Settled claims stay settled

A claim that has been shipped or rejected SHALL NOT return to the queue.

#### Scenario: Rejected lead

- **WHEN** a lead is rejected and the detectors run again
- **THEN** the lead is not in the queue

### Requirement: Ship rate is measured

The Studio SHALL report the share of queued leads that were shipped.

#### Scenario: After a week

- **WHEN** leads have been queued and some shipped
- **THEN** the ship rate is shown
