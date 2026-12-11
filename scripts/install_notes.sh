#!/usr/bin/env bash
# Sets up the Desktop shortcut "s2t notes": it opens your notes in the browser (python -m s2t.notes_app), the notes
# page brought forward if it is open already, its server started if it isn't running. It runs
# scripts/win/s2t-notes.ps1, copied to %USERPROFILE%\.s2t. Nothing to install.
#
# Usage:  scripts/install_notes.sh [KEYS]       KEYS: a shortcut key as well, like CTRL+ALT+F10 (none by default)
#         scripts/install_notes.sh --remove
# Env override: S2T_BIN (the Python environment's bin folder; scripts/env.sh finds one)

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$(dirname "$0")/env.sh"  # S2T_BIN: the Python environment
args=(-Distro "${WSL_DISTRO_NAME:?not running under WSL}" -Repo "$ROOT" -Python "$S2T_BIN/python")
if [ "${1:-}" = --remove ]; then args+=(-Remove); elif [ -n "${1:-}" ]; then args+=(-Keys "$1"); fi
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$(wslpath -w "$ROOT/scripts/win/install-notes.ps1")" \
  "${args[@]}" | tr -d '\r'
