# public-site

## Purpose

A static site that presents the engine's stories and never computes a number of its own.

## ADDED Requirements

### Requirement: The site never computes a stat

Every number the site shows SHALL come from an exported record.

#### Scenario: Number on a page

- **WHEN** any figure on any page is traced
- **THEN** it matches a field in an exported record

### Requirement: Links survive a move

Links and file paths SHALL NOT depend on the site's address.

#### Scenario: Move to a custom domain

- **WHEN** the site moves from the GitHub Pages address to a path on a custom domain
- **THEN** every internal link still resolves

### Requirement: The build enforces a budget

The build SHALL fail when a page exceeds about 150 KB of script. Pages SHALL hold 60 frames per second on a phone.

#### Scenario: Heavy page

- **WHEN** a page ships more script than the budget
- **THEN** the build fails

### Requirement: Motion respects the reader

Animation SHALL turn off for readers who ask for reduced motion, and every interactive mark SHALL be reachable by keyboard.

#### Scenario: Reduced motion

- **WHEN** a reader has reduced motion set
- **THEN** pages render their final state with no animation

### Requirement: Every page credits its sources

Every page SHALL print its data sources and the Retrosheet notice, and SHALL state that the site is not affiliated with the club or the league.

#### Scenario: Any page

- **WHEN** a page is opened
- **THEN** the source credits, the Retrosheet notice and the non-affiliation statement are present
