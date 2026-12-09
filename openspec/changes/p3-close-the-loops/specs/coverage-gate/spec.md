# coverage-gate

## Purpose

Every automated path checks that the data can support a claim before it makes one.

## ADDED Requirements

### Requirement: Automated paths call the gate

`daily`, `discover` and `story` SHALL check coverage before producing output and SHALL stop with a named reason when coverage is missing.

#### Scenario: Story outside coverage

- **WHEN** `pad story` is asked for a stat in a range the data does not cover
- **THEN** the command stops and names the missing coverage
