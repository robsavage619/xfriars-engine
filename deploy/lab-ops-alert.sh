#!/bin/zsh
# Runs `pad lab ops`; a halt or a failed run raises a macOS notification and exits non-zero.
export PATH=$HOME/.local/bin:/usr/local/bin:/usr/bin:/bin
cd "$HOME/Projects/padres-analytics" || exit 1
log=$HOME/Projects/padres-analytics/data/lab-ops.log
out=$(uv run --frozen pad lab ops 2>>"$log")
rc=$?
echo "$(date '+%F %T') rc=$rc" >> "$log"
if [[ $rc -ne 0 ]]; then
  halt=$(print -r -- "$out" | /usr/bin/python3 -c 'import json,sys; print(", ".join(json.load(sys.stdin).get("halt", [])))' 2>/dev/null)
  /usr/bin/osascript -e "display notification \"${halt:-could not run pad lab ops}\" with title \"padres lab: ops halt\"" >/dev/null 2>&1
  print -r -- "$out" >> "$log"
fi
exit $rc
