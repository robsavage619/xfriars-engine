# Paired series simulator

## Why

The replay compares supplied outcomes and the bullpen packet supplies facts. Nothing yet turns one into the other. Without a seeded simulator, outcome arrays are hand-typed and the "paired" requirement rests on the producer's word. Handoff row 4 of the [research charter](../../../docs/RESEARCH_LAB.md) is this change.

## What Changes

- Add `pad study simulate`, a deterministic, seeded, offline generator. It takes a bullpen packet, a frozen model file and an options file, and writes a replay input (`lab-decision-replay` version 1) whose outcome arrays are paired by construction.
- Allocate the same defensive outs to every option, so a promotion forces someone to pitch the vacated slot.
- Report Monte Carlo error and model-uncertainty share separately, in a diagnostics sidecar.
- Add `pad study calibrate`, a held-out check that the model beats a frozen benchmark. Without a pass, every output stays labeled exploratory.
- No rate estimation, forecasts, database access, network, model call, trade pricing or live use. Rates come from the model file. Real calibrated rates are a later change.

## Impact

New modules in the study package and two CLI commands. Reads files only. The replay, registry and bullpen packet are unchanged.
