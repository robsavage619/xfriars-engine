# Rights and cost inputs for the roster strategy row

## Why

Handoff row 7 of the [research charter](../../../docs/RESEARCH_LAB.md) adds a multi-season trade policy only after budget, control and alternative uses of resources are verified. The Savage Trade Lab already holds most of the raw material: team payroll for 30 clubs (2024 to 2027), Spotrac contracts back to 2011, a Baseball Reference snapshot with options and buyout status, 498 FanGraphs prospect rankings and 47,354 draft picks. The lab cannot use any of it today. Nothing in this database carries an observation date for a contract, and no table says who must consent to a trade.

The charter's acceptance test for row 7 needs two things this change supplies: a fair package that loses to another use of the same prospect, and a rule that unknown consent or ownership blocks any endorsement.

## What Changes

- Schema v32: dated, append-only snapshots of contract years, team payroll, prospect evaluations and draft signings, plus an import manifest per run.
- A consent table where every player is `unknown` until a sourced entry says otherwise. The Trade Lab has no such field, so nothing imports as anything but `unknown`.
- `pad lab import-trade-lab --db PATH`: attaches the Trade Lab database read-only, copies the four tables under one import, stamps each row with the date it was observed, and writes a manifest. A second run of the same data changes nothing.
- A single reader, `known_as_of(date)`, that returns only rows observed on or before that date. A row observed later can never feed an earlier decision.
- A coverage report for the Padres: how many 40-man players have contract terms, an option state and a consent state, and how many are `unknown`.
- No trade policy, no pricing, no change to the Trade Lab repository.

## Impact

One schema bump, one new module under `study/`, one CLI verb. The importer needs the Trade Lab database path. It opens that file read-only and fails visibly if another process holds a write lock. No existing gate, study or the daily briefing changes.
