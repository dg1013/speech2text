#!/usr/bin/env bash
# Starts PROGRAM (Claude Code) in DIR with the request in PROMPT_FILE as its first message: the scribe's "computer, check
# suitability for <job> using the resume <name>" runs this in a new terminal window (s2t/sinks/review.py). The
# request comes from a file so that no quoting has to survive Windows Terminal. If Claude Code can't start, the
# window stays open to show why.
#
# Usage:  scripts/review_window.sh PROGRAM DIR PROMPT_FILE

set -uo pipefail
[ $# -eq 3 ] || { echo "usage: $0 PROGRAM DIR PROMPT_FILE" >&2; exit 2; }
cd "$2" && "$1" "$(cat "$3")"
status=$?
[ "$status" -eq 0 ] && exit 0
echo
echo "s2t: Claude Code ($1, in $2) didn't run to the end (exit status $status)."
read -r -p "Press Enter to close this window. " _
