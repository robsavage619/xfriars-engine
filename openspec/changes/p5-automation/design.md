# Design

## Context

The Studio server opens the database read-write on every request and DuckDB allows one writer per file. The health project already runs this pattern: the server is the only writer and scheduled jobs call it with `curl`. `studio/dist/` is not in git, so the front end is built on that machine. The laptop keeps a copied snapshot for development.

## Goals / Non-Goals

**Goals:**

- Fresh data and a queued card every morning with no manual step.
- A missed run is noticed the next day.

**Non-Goals:**

- Automated posting.
- Per-game cards (phase 6d).

## Decisions

- Jobs call the API with `curl`. A job that opened the database itself would fight the server for the write lock.
- A sleeping Mac blows through `curl -m`, so the machine must be set never to sleep and the jobs must not assume a timeout bounds their runtime.
- The tunnel is an SSH forward or private network. The Studio has no login and has write actions.

## Risks / Trade-offs

- Not yet checked: whether that machine has the repo, `uv` and Chromium, and whether it is set never to sleep.
- `launchctl bootout` returns before the job is gone; a bootstrap right after it fails and leaves nothing running. Poll between them.
