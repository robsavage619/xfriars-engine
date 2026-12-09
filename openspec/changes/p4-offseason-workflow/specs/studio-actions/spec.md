# studio-actions

## Purpose

Rob can run his whole daily workflow from the Studio without switching to a terminal.

## ADDED Requirements

### Requirement: Studio covers event ingest and metrics

The Studio SHALL offer actions for event ingest and for recording post metrics.

#### Scenario: Record metrics

- **WHEN** Rob enters a post's metrics in the Studio
- **THEN** a row lands in `post_metrics` tagged by angle

### Requirement: The Studio never calls a model

New Studio actions SHALL NOT call a model API.

#### Scenario: New action added

- **WHEN** a Studio action is added
- **THEN** it assembles a prompt or runs engine code and makes no model call
