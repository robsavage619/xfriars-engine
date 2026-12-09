# site-security

## Purpose

The site has nothing to break into, and a flaw in it cannot be used against the portfolio it shares an origin with.

## ADDED Requirements

### Requirement: Static files only

The site SHALL have no server, database, login or form.

#### Scenario: Deployed artifact

- **WHEN** the deployed site is inspected
- **THEN** it is static files only

### Requirement: No third-party scripts

Every page SHALL carry a content security policy that allows no third-party scripts, and fonts SHALL be served from the site itself.

#### Scenario: Page load

- **WHEN** a page loads
- **THEN** no request goes to a third-party script or font host

### Requirement: Nothing deploys early

Nothing SHALL be deployed publicly until phase 1 is done, the exporter passes its gates and the likeness switch exists.

#### Scenario: Launch check

- **WHEN** a public deploy is attempted
- **THEN** all three conditions hold
