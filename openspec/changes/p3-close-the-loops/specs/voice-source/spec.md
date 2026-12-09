# voice-source

## Purpose

One source holds the voice rules, so the prompts, the audits and the docs cannot disagree.

## ADDED Requirements

### Requirement: Single voice source

Voice rules SHALL live in one source with separate tweet and long-form sections, and prompts and audits SHALL read from it.

#### Scenario: Closing question rule

- **WHEN** the caption audit and the voice doc are compared on whether a post should ask a question
- **THEN** they give the same answer: a question is allowed on a post and never required
