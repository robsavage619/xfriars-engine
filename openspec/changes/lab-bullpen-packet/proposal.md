# As-of bullpen packet

## Why

The replay and registry take supplied evidence. Nothing yet produces the evidence for a bullpen decision from the engine's own data in a way that cannot see the future. Handoff row 3 of the [research charter](../../../docs/RESEARCH_LAB.md) is this change. Without it, a replay's evidence hash points at nothing the engine can regenerate.

## What Changes

- Add `pad study bullpen-packet`, a read-only builder that freezes one team's pitching staff state at a cutoff: the fixed series schedule, each pitcher's prior workload, availability status with its source, missingness and the status of required data proofs.
- The output is a content-hashed JSON artifact. Its SHA-256 is the `sha256` of an evidence row in a replay packet.
- Add a verifier that says whether a packet is still usable for a live decision.
- No simulation, forecast, model call, network, database write, roster recommendation or publication.

## Impact

New module in the study package and one CLI command. Reads `game_schedule`, `player_game_logs`, roster and transaction tables. Existing replay, registry and daily behavior stay unchanged.
