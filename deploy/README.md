# Running xFriars on the always-on machine

Nothing here is installed or loaded by the repo. These are the files and the steps Rob runs on the machine. The pattern is the same as the health project's `deploy/`: one server is the only writer to the database, and scheduled jobs call its API with `curl`.

| File | What it is |
|---|---|
| `com.xfriars.studio.plist` | Keeps `pad serve` running, restarts it after a crash or reboot. Listens on 127.0.0.1 only. |
| `com.xfriars.sync.plist` | Runs `run-job.sh sync` at 03:30 local, after the last West Coast game. |
| `com.xfriars.daily.plist` | Runs `run-job.sh daily` at 07:00 local. |
| `com.savage.padres-lab-backup.plist` | Runs `pad lab backup-run` at 13:00 local: back up, rehearse the restore, store the result, keep the newest seven. Install it by hand as shown under Install. |
| `com.savage.padres-lab-backup-pull.plist` | Laptop side. Runs `pull-backup.sh` at 13:30 local: copies the newest backup down, restores the copy into a scratch database, keeps the newest seven. |
| `pull-backup.sh` | Laptop side. The copy and its restore check. Retries rsync three times, 60 seconds apart, and shows a macOS notification on any failure. |
| `com.savage.padres-rights-import.plist` | Runs `pad lab import-trade-lab` Sundays at 06:00 against the Trade Lab checkout beside this one. Rows already stored add nothing; a missing or locked Trade Lab file exits 2 into `data/rights-import.log`. |
| `com.savage.padres-league-transactions.plist` | Runs `pad lab load-transactions --days 7` at 05:30. Copy of the file installed on the machine. |
| `com.savage.padres-milb-daily.plist` | Runs `pad lab load-milb --days 3` at 06:30 into `data/milb-daily.log`. Copy of the installed file. |
| `com.savage.padres-nightly-loads.plist` | Runs `nightly-loads.sh` at 04:30: the feeds the sync leaves out (leaders, lineups, affiliate hitting, daily stance and arm angle, minor-league pitches; more on Sundays and in October). It runs from a second checkout, `~/Projects/padres-loads`, and writes to the live database. Last, and all year, it compares each club's stored season totals with MLB's and fails on any mismatch. From November 11 to March 14 that check is all it does. Log in `data/nightly-loads.log`. |
| `com.savage.padres-lab-ops.plist` | Runs `deploy/lab-ops-alert.sh` at 08:00: `pad lab ops`, then a macOS notification and a non-zero exit when any feed, snapshot or backup is stale. Log in `data/lab-ops.log`. |
| `com.savage.padres-roster-snapshot.plist`, `com.savage.padres-roster-snapshot-all.plist` | Run `pad roster snapshot` and `pad roster snapshot-all` twice a day (10:00 and 16:00; 10:20 and 16:20). Copies of the installed files. |
| `com.savage.padres-availability-freeze.plist` | Runs `pad lab freeze-availability` at 11:00. Copy of the installed file. |
| `run-job.sh` | Starts the job through the API, waits for it, and exits non-zero on failure. |
| `studio-tunnel.sh` | Laptop side. Forwards the Studio port over SSH. |
| `pull-snapshot.sh` | Laptop side. Copies the database down for development. |
| `research-copy.sh` | Runs on the machine over SSH. Clones the live database to `~/padres-research` for experiments, validates it, keeps the previous copy, and can roll back. Nothing lands on the laptop. |
| `pull-research.sh` | Laptop side. Brings a validated research copy and the trade history down to a new folder, checks both hashes, and prints the two settings to use. Never touches your own database or an earlier copy. |
| `housekeeping.py` | Lists old database copies, package installs and finished research folders, with sizes. Removes only paths you name that it lists as safe. Run it on either machine. |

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

The lab backup is installed the same way, with its own label:

```bash
sed "s|__HOME__|$HOME|g" deploy/com.savage.padres-lab-backup.plist > ~/Library/LaunchAgents/com.savage.padres-lab-backup.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.savage.padres-lab-backup.plist
```

The nightly loads run from their own checkout, so updating them does not change the engine the Studio runs:

```bash
git clone ~/Projects/padres-analytics ~/Projects/padres-loads
cd ~/Projects/padres-loads && uv sync --no-dev --frozen
sed "s|__HOME__|$HOME|g" deploy/com.savage.padres-nightly-loads.plist > ~/Library/LaunchAgents/com.savage.padres-nightly-loads.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.savage.padres-nightly-loads.plist
```

After a schema change, update this checkout together with the engine: a write to a store on another schema is refused.

The weekly rights import installs the same way with the label `com.savage.padres-rights-import`; check first that the Trade Lab file in the plist exists on the machine.

It writes to `~/lab-backups` and `data/lab-backup.log`. `pad lab ops` lists `backup_missing` or `backup_stale` when no restore rehearsal has passed in 48 hours.

To replace a job, `launchctl bootout gui/$(id -u)/com.xfriars.<label>`, then wait until `launchctl print gui/$(id -u)/com.xfriars.<label>` stops finding it. `bootout` returns before the job is gone, and a bootstrap right after it fails and leaves nothing running.

Test a job by hand before trusting the schedule: `deploy/run-job.sh daily; echo $?`.

## From the laptop

The off-machine backup copy lands in `~/lab-backups-mirror`. A copy that fails its restore check is kept as `<name>-failed` and nothing is pruned. Install the schedule on the laptop, with the iMac's address in place of `HOST`:

```bash
sed -e "s|__HOME__|$HOME|g" -e "s|__HOST__|rob.savage@HOST|" deploy/com.savage.padres-lab-backup-pull.plist > ~/Library/LaunchAgents/com.savage.padres-lab-backup-pull.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/com.savage.padres-lab-backup-pull.plist
```

Try it first by hand: `deploy/pull-backup.sh rob.savage@HOST`.

```bash
deploy/studio-tunnel.sh user@host          # then open http://localhost:7547/
deploy/pull-snapshot.sh user@host          # writes data/duckdb/padres.snapshot.db
export PADRES_DB_PATH=data/duckdb/padres.snapshot.db
```

The Studio has no login and has write actions, so it is only ever reached on the machine itself or through this tunnel.
