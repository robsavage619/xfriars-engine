#!/bin/zsh
# Runs the loads `pad sync` leaves out, from this checkout, into the live database.
# A failed step raises a macOS notification and exits non-zero. Offseason runs do nothing.
export PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
cd "${0:A:h}/.." || exit 1
live=$HOME/Projects/padres-analytics/data
export PADRES_DB_PATH=${PADRES_DB_PATH:-$live/duckdb/padres.db}
# In season the 03:30 sync holds the database until it ends: wait for it, up to 90 minutes.
export PADRES_DB_LOCK_WAIT=5400
log=$live/nightly-loads.log
uv run --frozen python -m padres_analytics.ingest.nightly \
  --minors "${MINORS_DB:-$live/duckdb/minors_statcast.duckdb}" "$@" >> "$log" 2>&1
rc=$?
if [[ $rc -ne 0 ]]; then
  why=$(tail -1 "$log" | cut -c1-120)
  /usr/bin/osascript -e "display notification \"${why//[\"\\]/}\" with title \"padres: nightly loads failed\"" >/dev/null 2>&1
fi
exit $rc
