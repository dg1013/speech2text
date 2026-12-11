#!/usr/bin/env bash
# Sets up the Windows hotkey for the scribe: a Desktop shortcut "s2t record" with Ctrl+Alt+F9 that runs
# scripts/win/s2t-toggle.ps1 (copied to %USERPROFILE%\.s2t). Pressing it starts or stops recording in the running
# scribe (python -m s2t.scribe), or starts the scribe in a terminal window if none is running, along with the live
# server if that isn't running either. Nothing to install.
#
# Usage:  scripts/install_hotkey.sh [KEYS]       KEYS like CTRL+ALT+F9 (the default)
#         scripts/install_hotkey.sh --remove
# Env overrides: S2T_BIN (the Python environment's bin folder; scripts/env.sh finds one), S2T_API_PORT (8765)

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$(dirname "$0")/env.sh"  # S2T_BIN: the Python environment
args=(-Distro "${WSL_DISTRO_NAME:?not running under WSL}" -Repo "$ROOT" -Python "$S2T_BIN/python"
      -Port "${S2T_API_PORT:-8765}")
if [ "${1:-}" = --remove ]; then args+=(-Remove); else args+=(-Keys "${1:-CTRL+ALT+F9}"); fi
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w "$ROOT/scripts/win/install-hotkey.ps1")" \
  "${args[@]}" | tr -d '\r'
