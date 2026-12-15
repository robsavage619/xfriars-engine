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
chadwick_clone() { git clone --quiet https://github.com/chadwickbureau/retrosheet.git data/retrosheet_chadwick; }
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

ALL="sync init negro_pull negro_load lahman_pull lahman_load register_load retro_ref tran_unzip \
retro_tran_load gamelog_fetch gamelogs_load ingest_history mlb_backfill mlb_tx_pull ingest_transactions transactions_load \
stance_load league_seasons leaders milb lineups statcast_pull statcast_load statcast_leaders_2025 \
chadwick_clone events_load counts"

run sync uv sync --no-dev --frozen
run init init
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
run league_seasons uv run --no-dev --frozen pad ingest league-seasons --start 2015
run leaders uv run --no-dev --frozen pad ingest leaders
run milb uv run --no-dev --frozen pad ingest milb
run lineups uv run --no-dev --frozen pad ingest lineups
run statcast_pull py private/statcast_league_backfill.py
run statcast_load py private/statcast_history_load.py
run statcast_leaders_2025 uv run --no-dev --frozen pad ingest statcast --season 2025
run chadwick_clone chadwick_clone
run events_load py private/events_load.py
run counts counts
echo "$(date '+%F %T') finished, failed=$failed"
exit "$failed"
