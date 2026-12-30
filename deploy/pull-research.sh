#!/bin/zsh
# Laptop side. Bring a validated research copy (made by research-copy.sh) and the trade history
# it attaches down to a fresh local folder:
#   deploy/pull-research.sh user@host DEST [REMOTE_ROOT]
# DEST must not exist yet, so an earlier good copy can never be overwritten. Your own
# data/duckdb/padres.db is never opened. Nothing is put in a shell profile; it prints the two
# settings to put in front of a command. Delete DEST to undo.
# Refuses a copy whose hash differs from the manifest, or a source that changed while copying.
set -eu
host=${1:?usage: pull-research.sh user@host DEST [REMOTE_ROOT]}
dest=${2:?usage: pull-research.sh user@host DEST [REMOTE_ROOT]}
root=${3:-padres-research}
trades=${REMOTE_TRADES:-Projects/savage-trade-evaluator/data/duckdb/trades.db}
part=$dest.part

die() { echo "pull-research: $1" >&2; exit 1; }
sum() { shasum -a 256 "$1" | cut -d' ' -f1; }
remote() { ssh -o BatchMode=yes "$host" "$1"; }

[[ ! -e $dest ]] || die "$dest exists. Name a new folder"
mkdir -p "$part"
rsync -a "$host:$root/padres.research.db.json" "$part/"
want=$(sed -n 's/^ *"sha256": "\([0-9a-f]*\)".*/\1/p' "$part/padres.research.db.json")
[[ -n $want ]] || die "the manifest has no sha256"
size=$(remote "stat -f %z $root/padres.research.db $trades | paste -sd+ - | bc")
free=$(($(df -k "$part" | awk 'NR==2 {print $4}') * 1024))
(( free > size * 2 )) || die "needs $((size * 2)) bytes free, has $free"

remote "test ! -e $trades.wal" || die "the trade history has unsaved writes. Try again later"
trades_before=$(remote "stat -f '%i %z %m' $trades")
echo "$(date +%T) copying the research database"
rsync -a --partial "$host:$root/padres.research.db" "$part/"
echo "$(date +%T) copying the trade history"
rsync -a --partial "$host:$trades" "$part/trades.db"
[[ $(remote "stat -f '%i %z %m' $trades") == "$trades_before" ]] || die "the trade history changed during the copy"
echo "$(date +%T) checking hashes"
[[ $(sum "$part/padres.research.db") == "$want" ]] || die "the research copy does not match its manifest"
trades_sum=$(remote "shasum -a 256 $trades" | cut -d' ' -f1)
[[ $(sum "$part/trades.db") == "$trades_sum" ]] || die "the trade history does not match its source"
echo "$trades_sum  trades.db" > "$part/trades.sha256"
chmod 444 "$part"/*.db
mv "$part" "$dest"
echo "Ready. In front of a command, on a throwaway clone (cp -c) if it writes:"
echo "PADRES_DB_PATH=$dest/padres.research.db PADRES_TRADES_DB_PATH=$dest/trades.db"
