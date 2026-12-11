#!/usr/bin/env bash
# Microphone check: listens through WSLg's PulseAudio for a few seconds, showing the level as it goes, then
# prints peak, RMS and whether audio kept up with real time. Speak normally while it runs; nothing is saved.
# A peak above 0.05 while speaking means the scribe will hear you.
#
# Usage:  scripts/mic_check.sh [seconds]        (default 5)
# Env overrides: S2T_BIN (the Python environment's bin folder; scripts/env.sh finds one),
#                S2T_PULSE_SOURCE (a Pulse source other than the default)

set -euo pipefail
. "$(dirname "$0")/env.sh"  # S2T_BIN: the Python environment
cd "$(dirname "$0")/.."
exec "$S2T_BIN/python" -m s2t.capture --seconds "${1:-5}"
