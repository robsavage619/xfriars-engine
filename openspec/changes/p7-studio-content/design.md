# Design

## Context

Phase 3 points scout at the candidate table and creates the single voice source; this phase builds on both. Learning priors are ranking-only, clamped, and keep an exploration floor.

## Goals / Non-Goals

**Goals:**

- A higher share of queued leads gets shipped.
- Rob can see why a lead is on top.

**Non-Goals:**

- Any model call from the Studio.
- Changing what the detectors emit.

## Decisions

- The three scores already exist in pieces (surprisal in `interest.py`, the taste rubric, the reliability guards). The queue shows them; it does not invent a new score.
- Rejection reasons feed ranking only and cannot suppress a candidate.

## Risks / Trade-offs

- The taste rubric is unvalidated and sits in prompts, not in the score. Showing a relevance number may give it more authority than it has earned.
- Ship rate needs a few weeks of use before it means anything.
