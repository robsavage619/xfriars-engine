#!/bin/bash
# Rehearse reloading the raw history tables from their public sources, in a scratch checkout
# with its own empty data/ folder and its own scratch database. The live database is never opened.
#   deploy/reload-rehearsal.sh [scratch-root]       # default ~/reload-rehearsal
#   STEPS="negro_pull negro_load" deploy/reload-rehearsal.sh   # run only these, in script order
# Run it detached on the iMac: nohup deploy/reload-rehearsal.sh > ~/reload-rehearsal.out 2>&1 &
# Each step logs to <root>/logs/<step>.log; <root>/timings.tsv gets step, seconds, exit code;
# <root>/counts.tsv gets the row count of every rebuildable table in the scratch database.
# A failed step is recorded and the run goes on; the script exits 1 if any step failed.
# private/*.py and private/*.sh are gitignored, so they are copied from this checkout.
# SEASON (default 2026) is the live season the current-season steps pull. BACKUP_DIR (default
# the newest dated, non-failed directory in ~/lab-backups) is what restore_backup restores
# before the loads that read standings and team_rosters. CHADWICK_COMMIT pins the play-by-play
# clone; the commit actually cloned is written to <root>/chadwick_commit.txt either way.
set -u
src=$(cd "$(dirname "$0")/.." && pwd)
root=${1:-$HOME/reload-rehearsal}
case "$root" in "$src"*) echo "scratch root must be outside $src" >&2; exit 2 ;; esac
export PATH="$HOME/.local/bin:$PATH"
repo=$root/repo
mkdir -p "$root/logs" "$repo"
if [ ! -f "$repo/pyproject.toml" ]; then
  git -C "$src" archive HEAD | tar -x -C "$repo" || exit 2
  mkdir -p "$repo/private"
  cp "$src"/private/*.py "$src"/private/*.sh "$repo/private/" || exit 2
fi
cd "$repo" || exit 2
export PADRES_DB_PATH="$root/scratch.db"
case "$PADRES_DB_PATH" in */data/duckdb/padres.db) echo "refusing the live database" >&2; exit 2 ;; esac
: > "$root/timings.tsv"
failed=0
season=${SEASON:-2026}

run() {
  local name=$1; shift
  case " ${STEPS:-$ALL} " in *" $name "*) ;; *) return 0 ;; esac
  local t0 rc
  t0=$(date +%s)
  echo "$(date '+%F %T') begin $name"
  "$@" > "$root/logs/$name.log" 2>&1
  rc=$?
  printf '%s\t%s\t%s\n' "$name" "$(( $(date +%s) - t0 ))" "$rc" >> "$root/timings.tsv"
  echo "$(date '+%F %T') end $name exit=$rc"
  [ "$rc" -eq 0 ] || failed=1
}

py() { uv run --no-dev --frozen python "$@"; }
init() { py -c "
from padres_analytics.storage.db import connect
from padres_analytics.storage.schemas import initialize
with connect() as c:
    initialize(c)
"; }
tran_unzip() {
  local z=data/retrosheet/reference/tranDB.zip
  # the Wayback fallback in retro_ref_fetch.sh saves the zip gzip-wrapped
  [ "$(head -c2 "$z")" = PK ] || { gunzip -c "$z" > "$z.tmp" && mv "$z.tmp" "$z"; }
  mkdir -p data/retrosheet/reference/tran && unzip -oq "$z" -d data/retrosheet/reference/tran
}
gamelog_fetch() {
  local d=data/retrosheet/reference z
  z=$d/gl1871_2025.zip
  mkdir -p "$d/gamelog_all" &&
    curl -fsSL -m 600 -o "$z" "https://web.archive.org/web/20251226025940id_/https://www.retrosheet.org/gamelogs/gl1871_2025.zip" &&
    [ "$(shasum -a 1 "$z" | cut -d' ' -f1)" = 7eab9aae2072c0c3ee66238a2f7e7f2bccb4ef53 ] &&
    unzip -oq "$z" -d "$d/gamelog_all"
}
chadwick_clone() {
  git clone --quiet https://github.com/chadwickbureau/retrosheet.git data/retrosheet_chadwick || return
  [ -z "${CHADWICK_COMMIT:-}" ] || git -C data/retrosheet_chadwick checkout --quiet "$CHADWICK_COMMIT" || return
  git -C data/retrosheet_chadwick rev-parse HEAD | tee "$root/chadwick_commit.txt"
}
# ops.restore creates a missing table with CREATE TABLE AS, which drops the primary key, and
# ingest_standings then fails on ON CONFLICT. Letting the ingests create their tables first keeps the keys.
seed_keyed_tables() {
  uv run --no-dev --frozen pad ingest standings --season "$season" &&
    uv run --no-dev --frozen pad ingest roster --season "$season"
}
restore_backup() {
  local d=${BACKUP_DIR:-$(ls -d "$HOME"/lab-backups/2* 2>/dev/null | grep -v failed | tail -1)}
  [ -d "$d" ] || { echo "no backup directory to restore" >&2; return 1; }
  echo "restoring $d"
  py -c "
import duckdb, pathlib, sys
from padres_analytics.config import DUCKDB_PATH
from padres_analytics.study import ops
print(ops.restore(duckdb.connect(str(DUCKDB_PATH)), pathlib.Path(sys.argv[1])), 'rows restored')
" "$d"
}
league_pitching() { py -c "
import sys
from padres_analytics.ingest.mlb_api import ingest_pitcher_seasons, league_team_ids
from padres_analytics.storage.db import connect
last, rows, bad = int(sys.argv[1]), 0, 0
with connect() as c:
    for t in league_team_ids(c):
        try:
            rows += ingest_pitcher_seasons(c, 2010, last, t)
        except Exception as e:
            bad += 1
            print('team', t, 'failed:', e)
print('rows', rows, 'failed', bad)
sys.exit(1 if bad else 0)
" "$season"; }
league_windows() { py -c "
import sys
from padres_analytics.ingest.mlb_api import ingest_league_windows
from padres_analytics.ingest.sync import _last_game
from padres_analytics.storage.db import connect
with connect() as c:
    print('rows', ingest_league_windows(c, int(sys.argv[1]), _last_game(c, int(sys.argv[1]))))
" "$season"; }
counts() { py -I - <<'PY' > "$root/counts.tsv"
import duckdb
from padres_analytics.config import DUCKDB_PATH
from padres_analytics.study import ops

conn = duckdb.connect(str(DUCKDB_PATH), read_only=True)
for name, kind in conn.execute(
    "SELECT table_name, table_type FROM information_schema.tables WHERE table_schema = 'main' ORDER BY 1"
).fetchall():
    if ops.is_rebuildable(name):
        print(f"{name}\t{kind}\t{conn.execute(f'SELECT count(*) FROM main.\"{name}\"').fetchone()[0]}")
PY
}

ALL="sync init seed_keyed_tables restore_backup negro_pull negro_load lahman_pull lahman_load register_load retro_ref tran_unzip \
retro_tran_load gamelog_fetch gamelogs_load ingest_history mlb_backfill mlb_tx_pull ingest_transactions transactions_load \
stance_load league_seasons league_pitching mlb_backfill_season leaders milb lineups pitching_lines \
league_windows statcast_pull statcast_load statcast_leaders_2025 statcast_leaders all_events_prior all_events pitch_staff \
win_probability league_events statcast_seed statcast_cutover chadwick_clone events_load counts"

run sync uv sync --no-dev --frozen
run init init
run seed_keyed_tables seed_keyed_tables
run restore_backup restore_backup
run negro_pull py private/negro_league_pull.py
run negro_load py private/negro_league_load.py
run lahman_pull py private/lahman_pull.py
run lahman_load py private/lahman_load.py
run register_load py private/register_load.py
run retro_ref sh private/retro_ref_fetch.sh
run tran_unzip tran_unzip
run retro_tran_load py private/retrosheet_transactions_load.py
run gamelog_fetch gamelog_fetch
run gamelogs_load py private/gamelogs_load.py
run ingest_history uv run --no-dev --frozen pad ingest history
run mlb_backfill py private/mlb_history_backfill.py
run mlb_tx_pull py private/imac_queue.py
run ingest_transactions uv run --no-dev --frozen pad ingest transactions --since 2010-01-01
run transactions_load py private/transactions_load.py
run stance_load py private/stance_load.py
run league_seasons uv run --no-dev --frozen pad ingest league-seasons --start 2010
run league_pitching league_pitching
run mlb_backfill_season py private/mlb_history_backfill.py "$season" "$season"
run leaders uv run --no-dev --frozen pad ingest leaders
run milb uv run --no-dev --frozen pad ingest milb
run lineups uv run --no-dev --frozen pad ingest lineups --season "$season"
run pitching_lines uv run --no-dev --frozen pad ingest pitching-lines --season "$season"
run league_windows league_windows
run statcast_pull py private/statcast_league_backfill.py
run statcast_load py private/statcast_history_load.py
run statcast_leaders_2025 uv run --no-dev --frozen pad ingest statcast --season 2025
run statcast_leaders uv run --no-dev --frozen pad ingest statcast --season "$season"
run all_events_prior uv run --no-dev --frozen pad ingest all-events --season "$((season - 1))"
run all_events uv run --no-dev --frozen pad ingest all-events --season "$season"
run pitch_staff py -m padres_analytics.ingest.pitch_staff "$season" all
run win_probability uv run --no-dev --frozen pad ingest win-probability --season "$season"
run league_events uv run --no-dev --frozen pad ingest league-events --season "$season" --group all
run statcast_seed uv run --no-dev --frozen pad statcast seed
run statcast_cutover uv run --no-dev --frozen pad statcast cutover
run chadwick_clone chadwick_clone
run events_load py private/events_load.py
run counts counts
echo "$(date '+%F %T') finished, failed=$failed"
exit "$failed"
