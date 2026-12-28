#!/bin/zsh
# Make a private research copy of the live database, on the machine that holds it:
#   ssh user@host 'zsh -s' < deploy/research-copy.sh             # make or refresh the copy
#   ssh user@host 'zsh -s rollback' < deploy/research-copy.sh    # swap back to the previous copy
# Never opens or writes the live file and never stops a service. The copy is an APFS clone, so it
# is one point in time and takes no extra room until the two files differ. It replaces the last
# copy only after it validates; the last copy is kept as padres.research.prev.db.
# Use it with:  PADRES_DB_PATH=~/padres-research/padres.research.db
set -eu
repo=${LIVE_REPO:-$HOME/Projects/padres-analytics}
src=${LIVE_DB:-$repo/data/duckdb/padres.db}
root=${RESEARCH_ROOT:-$HOME/padres-research}
py=${RESEARCH_PYTHON:-$repo/.venv/bin/python}
max_age=${MAX_AGE_HOURS:-48}
min_pitches=${MIN_PITCHES:-8000000}
good=$root/padres.research.db
prev=$root/padres.research.prev.db
part=$root/padres.staging.db
swap=$root/padres.swap.db

die() { echo "research-copy: $1" >&2; exit 1; }
# One run at a time: two runs share the staging file and fight over the disk.
lock() {
  mkdir -p "$root"
  chmod 700 "$root"
  mkdir "$root/lock" 2>/dev/null || die "another run holds $root/lock. If none is running, remove that folder"
}
# Set outside a function: zsh fires a function's EXIT trap when the function returns.
cleanup='rm -f "$part" "$part.wal" "$part.json"; rmdir "$root/lock"'
mv_pair() {
  mv "$1" "$2"
  if [[ -f $1.json ]]; then mv "$1.json" "$2.json"; fi
}

if [[ ${1:-} == rollback ]]; then
  [[ -f $prev ]] || die "no previous copy to go back to"
  lock
  trap "$cleanup" EXIT
  if [[ -f $good ]]; then mv_pair "$good" "$swap"; fi
  mv_pair "$prev" "$good"
  if [[ -f $swap ]]; then mv_pair "$swap" "$prev"; fi
  echo "Rolled back: $good is the previous copy"
  exit 0
fi

[[ -f $src ]] || die "no database at $src"
[[ $root != $repo && $root != $repo/* ]] || die "keep the research folder outside $repo"
schema=$(sed -n 's/^SCHEMA_VERSION = \([0-9]*\).*/\1/p' "$repo/src/padres_analytics/storage/schemas.py")
[[ -n $schema ]] || die "cannot read SCHEMA_VERSION from $repo"
lock
trap "$cleanup" EXIT
rm -f "$part" "$part.wal" "$part.json"

state() { stat -f '%i %z %m' "$src"; }
quiet() { [[ ! -e $src.wal ]] || die "the live database has unsaved writes ($src.wal). Try again later"; }

quiet
before=$(state)
cp -c "$src" "$part" || die "clone failed; the last good copy is untouched"
echo "$(date +%T) cloned, checking the copy's checksum"
sum_part=$(shasum -a 256 "$part" | cut -d' ' -f1)
echo "$(date +%T) checking the live file's checksum"
sum_src=$(shasum -a 256 "$src" | cut -d' ' -f1)
quiet
[[ $(state) == "$before" ]] || die "the live database changed during the copy. Try again"
[[ $sum_part == "$sum_src" ]] || die "checksums differ"
echo "$(date +%T) checksums match, validating the tables"

"$py" -I - "$part" "$schema" "$max_age" "$min_pitches" "$sum_part" "$src" <<'PY' || die "validation failed; the last good copy is untouched"
import json, sys
from datetime import UTC, datetime, timedelta
import duckdb

path, schema, max_age, min_pitches, sha, src = sys.argv[1:]
now = datetime.now(UTC).replace(tzinfo=None)
conn = duckdb.connect(path, read_only=True, config={"memory_limit": "2GB", "threads": 2})
problems = []
found = conn.execute("SELECT max(version) FROM schema_version").fetchone()[0]
if found != int(schema):
    problems.append(f"schema {found}, code expects {schema}")
last = conn.execute("SELECT max(finished_at) FROM ingest_runs WHERE complete").fetchone()[0]
if last is None or now - last > timedelta(hours=float(max_age)):
    problems.append(f"last finished ingest was {last}, older than {max_age} hours")
seasons = conn.execute(
    "SELECT season, count(*), count(*) FILTER (WHERE game_type = 'R'), count(DISTINCT game_pk), "
    "min(game_date)::VARCHAR, max(game_date)::VARCHAR FROM statcast_all_pitches GROUP BY 1 ORDER BY 1"
).fetchall()
total = sum(r[1] for r in seasons)
if total < int(min_pitches):
    problems.append(f"statcast_all_pitches holds {total} rows, expected at least {min_pitches}")
years = [r[0] for r in seasons]
if years and years != list(range(years[0], years[-1] + 1)):
    problems.append(f"pitch seasons have a gap: {years}")
tables = {}
for name, kind in conn.execute(
    "SELECT table_name, table_type FROM information_schema.tables WHERE table_schema = 'main' ORDER BY 1"
).fetchall():
    if kind == "BASE TABLE":
        tables[name] = conn.execute(f'SELECT count(*) FROM "{name}"').fetchone()[0]
manifest = {
    "source": src, "sha256": sha, "copied_at_utc": now.isoformat(), "duckdb": duckdb.__version__,
    "schema": found, "last_ingest": str(last), "problems": problems, "tables": tables,
    "pitch_seasons": [dict(zip(("season", "rows", "regular", "games", "first", "last"), r)) for r in seasons],
}
print(json.dumps({k: v for k, v in manifest.items() if k != "tables"}, indent=1))
if problems:
    sys.exit(1)
with open(path + ".json", "w") as f:
    json.dump(manifest, f, indent=1)
PY

if [[ -f $good ]]; then mv_pair "$good" "$prev"; fi
mv_pair "$part" "$good"
echo "Research copy ready: $good"
