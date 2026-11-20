#!/bin/sh
# Copia API/ dentro ogni agente come <agente>/agent/api/ (il Dockerfile porta sulla città solo agent/).
# Da lanciare dalla radice del repository PRIMA di ogni `city deploy`:
#   sh API/sync.sh            -> tutti e cinque gli agenti
#   sh API/sync.sh gp         -> solo quelli indicati
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
AGENTS=${*:-"gp booking_centre hospital specialist family_counseling"}
for agent in $AGENTS; do
  dest="$ROOT/$agent/agent/api"
  if [ ! -d "$ROOT/$agent/agent" ]; then
    echo "salto $agent: manca $agent/agent/" >&2
    continue
  fi
  rm -rf "$dest"
  mkdir -p "$dest"
  for file in "$ROOT"/API/*.py; do
    case "$(basename "$file")" in test_*) continue ;; esac
    cp "$file" "$dest"/
  done
  echo "ok  $agent/agent/api/ ($(ls "$dest" | wc -l | tr -d ' ') file)"
done
