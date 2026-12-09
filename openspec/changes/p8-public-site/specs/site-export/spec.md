# site-export

## Purpose

The engine hands the site verified JSON, so the rule that numbers come only from the engine holds on the web too.

## ADDED Requirements

### Requirement: Exports pass the gates

Every exported record SHALL pass the digit audit and the scope guard before it is written.

#### Scenario: Scope promotion

- **WHEN** a Statcast claim is exported with wording that reaches before 2015
- **THEN** the export fails

### Requirement: Exports are allow-listed

The exporter SHALL write an allow-listed set of fields, and the build SHALL fail on any other field.

#### Scenario: Private field leaks

- **WHEN** a record carries a field outside the allow-list
- **THEN** the build fails and names the field

### Requirement: Story exports carry their share card

A story export SHALL include the card the engine rendered for that story as a PNG, with alt text, and the card SHALL have passed the same gates as the story. The card SHALL be rendered under the current likeness setting.

#### Scenario: Story with a card

- **WHEN** a story export is written
- **THEN** it names a PNG that passed the digit audit, scope guard and layout gates, plus alt text, and the site uses it as the page's share image

#### Scenario: Takedown flag set

- **WHEN** the likeness flag is set
- **THEN** the exported card shows no headshot or team logo

### Requirement: Exports carry their date

Each exported record SHALL carry its data sources and through date.

#### Scenario: Story page

- **WHEN** a story page is built from an export
- **THEN** the sources and through date are present in the record
