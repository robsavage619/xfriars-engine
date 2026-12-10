#!/bin/zsh
# Runs one scheduled job against the Studio server: run-job.sh sync|daily
#
# The server is the only writer to the database, so this only calls its API. It
# starts the job, waits for it to finish, and exits non-zero if the job failed,
# could not start, or (for daily) if either scheduled job is failed or stale.
# Nothing here calls a model or posts to X.
#
# The wait has no short timeout on purpose: a sleeping Mac blows through `curl -m`,
# so the loops count wall-clock seconds ($SECONDS) and the machine must never sleep.
set -u
job=${1:?usage: run-job.sh sync|daily}
base=${XFRIARS_URL:-http://127.0.0.1:7547}
log=$HOME/Library/Logs/xfriars-$job.log
# launchd gives a bare PATH.
export PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin

# In-season window, month and day. Outside it the sync is the offseason cadence.
SEASON_START=0325
SEASON_END=1105

say() { echo "$(date '+%F %T') $*" >> "$log"; }
field() { /usr/bin/python3 -c 'import json,sys; print(json.load(sys.stdin).get(sys.argv[1]))' "$1"; }
die() { say "FAILED: $1"; echo "$1" >&2; exit "${2:-1}"; }

case $job in
  sync)
    md=$(date +%m%d)
    if [[ $md -ge $SEASON_START && $md -le $SEASON_END ]]; then
      query=""; say "in season: full sync"
    elif [[ $(date +%u) -eq 7 ]]; then
      query="?scope=full"; say "offseason Sunday: full sync"
    else
      query="?scope=moves"; say "offseason: roster and transactions only"
    fi ;;
  daily) query="" ;;
  *) die "unknown job: $job" 2 ;;
esac

say "=== $job start"

# Give the server three minutes to come up (launchd restarts it).
for i in {1..18}; do
  curl -s -m 5 -f -o /dev/null "$base/api/runs" && break
  [[ $i -eq 18 ]] && die "Studio server not answering on $base" 2
  sleep 10
done

# Another job holds the writer slot: wait for it, up to two hours.
start=$SECONDS
while true; do
  resp=$(curl -s -m 30 -X POST "$base/api/actions/$job$query") || die "could not call $job"
  [[ $(echo "$resp" | field started) == True ]] && break
  blocker=$(echo "$resp" | field blocked_by)
  [[ $blocker == None ]] && die "$job did not start: $resp"
  (( SECONDS - start > 7200 )) && die "$blocker still running after two hours, $job skipped"
  say "waiting on $blocker"
  sleep 30
done

# Poll until it finishes, up to six hours. A few failed polls in a row means the server died.
start=$SECONDS; misses=0
while true; do
  sleep "${XFRIARS_POLL:-20}"
  st=$(curl -s -m 30 -f "$base/api/actions/$job") || { (( ++misses > 15 )) && die "lost the server while $job ran"; continue; }
  misses=0
  [[ $(echo "$st" | field running) == True ]] || break
  (( SECONDS - start > 21600 )) && die "$job still running after six hours"
done

summary=$(echo "$st" | field summary)
if [[ $(echo "$st" | field ok) != True ]]; then
  failed=$(echo "$st" | /usr/bin/python3 -c 'import json,sys; print(", ".join(s["name"] + ": " + s["detail"] for s in json.load(sys.stdin)["steps"] if s["ok"] is False))')
  die "$job failed: $failed"
fi
say "$job ok: $summary"

# The morning run also fails when last night's sync failed or went stale.
if [[ $job == daily ]]; then
  curl -s -m 30 -f -o /dev/null "$base/api/runs/check" || die "a scheduled run is failed or stale, see the coverage panel"
fi
say "=== $job done"
