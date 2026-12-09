# rejection-learning

## Purpose

A rejection teaches the ranking something.

## ADDED Requirements

### Requirement: Rejections carry a reason

Rejecting a draft SHALL ask for a reason, and the learning step SHALL use recorded reasons in the next ranking.

#### Scenario: Reason changes rank

- **WHEN** a reason is recorded in the Studio and `pad learn` runs
- **THEN** the next ranking differs because of it
