#!/bin/zsh
# Copies the newest lab backup from the always-on machine to this laptop and proves the copy:
#   pull-backup.sh user@host [dest] [keep]
# dest defaults to ~/lab-backups-mirror, keep to 7. Copies only a backup whose restore
# rehearsal passed there (no -failed suffix, manifest present), then restores the copy into a
# scratch database and compares every table to the manifest. A copy that fails is renamed
# -failed and nothing is pruned. Run it after the 13:00 backup.
set -eu
host=${1:?usage: pull-backup.sh user@host [dest] [keep]}
dest=${2:-$HOME/lab-backups-mirror}
keep=${3:-7}
cd "${0:A:h}/.."
mkdir -p "$dest"

latest=$(ssh -o BatchMode=yes -o ConnectTimeout=20 "$host" \
  'cd ~/lab-backups && ls | grep -E "^[0-9]{8}-[0-9]{6}$" | while read d; do [ -f "$d/manifest.json" ] && echo "$d"; done | sort | tail -1') || {
  echo "Cannot reach $host" >&2; exit 1; }
[[ -n $latest ]] || { echo "No backup found on $host" >&2; exit 1; }
if [[ -f $dest/$latest/manifest.json ]]; then
  echo "Already have $latest"; exit 0
fi

rsync -a --delete "${host}:lab-backups/${latest}/" "${dest}/${latest}.part/"
mv "$dest/$latest.part" "$dest/$latest"

scratch=$(mktemp -d)/restore.duckdb
verdict=$(uv run --frozen python -I - "$dest/$latest" "$scratch" <<'PY'
import json, sys
from pathlib import Path
from padres_analytics.study import ops
r = ops.rehearse_restore(Path(sys.argv[1]), Path(sys.argv[2]))
print(json.dumps({k: r[k] for k in ("verdict", "tables", "rows", "problems")}))
PY
) || verdict='{"verdict": "fail", "problems": ["rehearsal crashed"]}'
rm -rf "${scratch:h}"
echo "$latest $verdict"
if [[ $verdict != *'"verdict": "pass"'* ]]; then
  mv "$dest/$latest" "$dest/$latest-failed"
  echo "Copy failed its restore check; kept as $latest-failed" >&2
  exit 1
fi
ls "$dest" | grep -E '^[0-9]{8}-[0-9]{6}$' | sort -r | tail -n +$((keep + 1)) | while read -r old; do
  rm -rf "${dest:?}/$old"; echo "pruned $old"
done
