# Running xFriars on the always-on machine

Nothing here is installed or loaded by the repo. These are the files and the steps Rob runs on the machine. The pattern is the same as the health project's `deploy/`: one server is the only writer to the database, and scheduled jobs call its API with `curl`.

| File | What it is |
|---|---|
| `com.xfriars.studio.plist` | Keeps `pad serve` running, restarts it after a crash or reboot. Listens on 127.0.0.1 only. |
| `com.xfriars.sync.plist` | Runs `run-job.sh sync` at 03:30 local, after the last West Coast game. |
| `com.xfriars.daily.plist` | Runs `run-job.sh daily` at 07:00 local. |
| `run-job.sh` | Starts the job through the API, waits for it, and exits non-zero on failure. |
| `studio-tunnel.sh` | Laptop side. Forwards the Studio port over SSH. |
| `pull-snapshot.sh` | Laptop side. Copies the database down for development. |

## What the jobs do

**Sync.** `run-job.sh` picks the cadence from the date. From March 25 to November 5 it runs a full sync every night. Outside that window it pulls only roster and transactions (`?scope=moves`) each day, and a full sync on Sundays. Change `SEASON_START` and `SEASON_END` at the top of the script if the schedule moves.

**Daily.** Grades due predictions, finds the story, renders it and queues it on the Board, then queues the game and start cards for recent finals. No model is called and nothing posts to X. If the sync is still running it waits, up to two hours.

**When something breaks.** A failed or stale run makes `run-job.sh` exit non-zero, writes the reason to `~/Library/Logs/xfriars-<job>.log`, and shows in the red alert at the top of the Desk's coverage panel. The daily job also fails if last night's sync failed or is more than 36 hours old. `GET /api/runs/check` returns 503 in the same cases.

The machine has to be set never to sleep. The scripts count wall-clock time instead of trusting `curl -m`, because a sleeping Mac blows through it.

## Install (on the machine, by hand)

Check first: the repo is there, `uv` is on `~/.local/bin`, Chromium is installed for Playwright, and the machine never sleeps.

```bash
cd ~/Projects/padres-analytics
uv sync --no-dev --frozen
uv run playwright install chromium
(cd studio && npm ci && npm run build)    # studio/dist is not in git
mkdir -p ~/Library/Logs
for label in studio sync daily; do
  sed "s|__HOME__|$HOME|g" deploy/com.xfriars.$label.plist > ~/Library/LaunchAgents/com.xfriars.$label.plist
  launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.xfriars.$label.plist
done
```

To replace a job, `launchctl bootout gui/$(id -u)/com.xfriars.<label>`, then wait until `launchctl print gui/$(id -u)/com.xfriars.<label>` stops finding it. `bootout` returns before the job is gone, and a bootstrap right after it fails and leaves nothing running.

Test a job by hand before trusting the schedule: `deploy/run-job.sh daily; echo $?`.

## From the laptop

```bash
deploy/studio-tunnel.sh user@host          # then open http://localhost:7547/
deploy/pull-snapshot.sh user@host          # writes data/duckdb/padres.snapshot.db
export PADRES_DB_PATH=data/duckdb/padres.snapshot.db
```

The Studio has no login and has write actions, so it is only ever reached on the machine itself or through this tunnel.
