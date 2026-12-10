#!/bin/zsh
# Opens the Studio from this laptop: studio-tunnel.sh user@host [local-port]
# Forwards localhost:<local-port> to the Studio on the always-on machine over SSH.
# The server listens on 127.0.0.1 there, so there is no public URL. Leave this
# running, open http://localhost:<local-port>/, and stop it with Ctrl-C.
set -eu
host=${1:?usage: studio-tunnel.sh user@host [local-port]}
port=${2:-7547}
# 7547 is also the dev server's port: stop `pad serve` on the laptop first.
if curl -s -m 2 -o /dev/null "http://127.0.0.1:$port/api/runs"; then
  echo "Something already answers on localhost:$port. Stop it or pass another port." >&2
  exit 1
fi
echo "Studio at http://localhost:$port/ (Ctrl-C to close)"
exec ssh -N -L "127.0.0.1:$port:127.0.0.1:7547" -o ExitOnForwardFailure=yes -o ServerAliveInterval=30 "$host"
