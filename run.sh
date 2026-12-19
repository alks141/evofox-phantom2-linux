#!/usr/bin/env bash
# Launcher for the EvoFox Phantom 2 Linux port.
# All flags pass through to phantom2.py:
#   --probe | --any | --device PATH | --backend auto|uinput|xtest | --selftest
set -e
cd "$(dirname "$0")/phantom2_app"
exec python3 phantom2.py "$@"
