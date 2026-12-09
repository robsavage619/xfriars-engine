# Phase 4: offseason and workflow

Source: `docs/GAP_PLAN.md`. Sized as content needs it. Runs alongside the other phases.

## Why

Detectors speak in "recent stretch" and "live streak", which says nothing in December. The Studio still sends Rob to a terminal for event ingest, posting and metrics, and the README is wrong about manager data and park adjustment.

## What Changes

- Season review, acquisition and history lenses for the offseason.
- Event ingest, posting and metrics available from the Studio.
- README corrected: manager data and park adjustment both exist now.
- Article links can move to a custom domain with one setting and a re-render.

## Capabilities

### New Capabilities

- `offseason-lenses`: The engine has something true to say when no games are being played.
- `studio-actions`: Rob can run his whole daily workflow from the Studio without switching to a terminal.

### Modified Capabilities

None.

## Impact

`detect/` (new lenses, as registry rows where the shape allows), `board.py` and `studio/`, `README.md`, the article base URL setting.
