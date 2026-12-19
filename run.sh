#!/usr/bin/env bash
# Launcher for the EvoFox Phantom 2 Linux port.
set -e
cd "$(dirname "$0")/phantom2_app"
ARGS=""
for a in "$@"; do
  case "$a" in
    --probe)   ARGS="$ARGS --probe";;
    --any)     ARGS="$ARGS --any";;
    --backend) ARGS="$ARGS --backend $2"; shift;;
    *)         ARGS="$ARGS $a";;
  esac
done
if [ "$ARGS" = "--probe" ] || [ "$ARGS" = " --probe" ]; then
  exec python3 device.py ${ARGS#--probe}
fi
exec python3 phantom2.py $ARGS
