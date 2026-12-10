#!/bin/zsh
# Copies the always-on machine's database to this laptop for development:
#   pull-snapshot.sh user@host
# Writes data/duckdb/padres.snapshot.db and leaves your own padres.db alone. Point
# the engine at it with:  export PADRES_DB_PATH=data/duckdb/padres.snapshot.db
# Refuses while a job is running there, because a copy taken mid-write can be torn.
# The check and the copy are not atomic; if a job starts in between, copy again.
set -eu
host=${1:?usage: pull-snapshot.sh user@host}
cd "${0:A:h}/.."
remote=Projects/padres-analytics/data/duckdb/padres.db
dest=data/duckdb/padres.snapshot.db

busy=$(ssh "$host" 'for j in sync daily discover events; do
  curl -s -m 10 http://127.0.0.1:7547/api/actions/$j | /usr/bin/python3 -c "import json,sys; d=json.load(sys.stdin); print(d[\"job\"]) if d.get(\"running\") else None"
done')
if [[ -n $busy ]]; then
  echo "Not copying: $busy is running on $host. Try again when it finishes." >&2
  exit 1
fi
mkdir -p data/duckdb
# rsync to a temp name, then move, so a dropped connection never leaves a half file.
rsync -az "$host:$remote" "$dest.part"
mv "$dest.part" "$dest"
echo "Snapshot written to $dest ($(du -h "$dest" | cut -f1))"
