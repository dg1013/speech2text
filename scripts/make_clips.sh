#!/usr/bin/env bash
# Builds the clips in server/ from the words below, by voices of Kokoro-82M, an open speech model (scripts/speak.py).
# Nothing is played aloud.
#
#   warmup.wav      a greeting and a sentence, by the voice Heart: it warms the live server up (server/live.sh) and
#                   feeds the smoke test
#   demo.wav, demo-bella.wav, demo-puck.wav
#                   what scripts/demo.sh plays, by Heart, Bella and Puck: a dictated sentence, a pause, a notebook
#                   command, and six seconds of silence, because a command that takes words runs 4.5 s after the speech
#                   stops (actions.yaml, settle)
#
# Every clip ends in silence, as Whisper may add a word of its own to one that ends sooner. The clips are build
# outputs: change the words here, not the files. Kokoro never gives the same bytes twice, so a clip built again is a
# new take.
#
# Usage:  scripts/make_clips.sh warmup          a new take of warmup.wav into server/
#         scripts/make_clips.sh demo            new takes of the three demo clips into server/
# Both need the voice model: scripts/get_models.sh voices
# Env:    S2T_BIN
# After building: listen to each clip, run scripts/smoke.sh, and run scripts/demo.sh several times with each voice, on
# a GPU and with the fast preset. Takes differ: one is heard right every time, and the next, by the same voice, is not.
# Keep the takes that hold, and commit the clips together with SHA256SUMS. Audio is never taken from a pull request: it
# is built from this script.

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/env.sh"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

speak() {  # speak FILE VOICE SPEED PAUSE WORDS ... PAUSE
  "$S2T_BIN/python" "$ROOT/scripts/speak.py" "$2" "$3" "$TMP/$1" "${@:4}"
}
speak_demo() {  # speak_demo FILE VOICE SPEED [BREATH]: with BREATH, that many seconds of silence after "Computer"
  local command=("Computer, add eggs and coffee to the shopping list.")
  [ -z "${4:-}" ] || command=("Computer." "$4" "Add eggs and coffee to the shopping list.")
  speak "$1" "$2" "$3" \
    0.5 "Here is the plan for today. Finish the slides, and send them to the team by Friday." \
    2.5 "${command[@]}" \
    6
}

case "$#:${1:-}" in
  1:warmup)
    speak warmup.wav heart 1 \
      0.3 "Good morning." \
      0.4 "This short sentence warms up the speech recognizer before the first words are heard." \
      3 ;;
  1:demo)  # the pace and the breath are what it took for the live server not to hear other words in "Computer, add"
    speak_demo demo.wav heart 1 0.2
    speak_demo demo-bella.wav bella 0.9
    speak_demo demo-puck.wav puck 0.9 ;;
  *) echo "usage: $0 warmup|demo" >&2; exit 2 ;;
esac
for clip in "$TMP"/*.wav; do
  name="$(basename "$clip")"
  cp "$clip" "$ROOT/server/$name"
  echo "  built    server/$name"
done
(cd "$ROOT/server" && sha256sum demo.wav demo-bella.wav demo-puck.wav warmup.wav > SHA256SUMS)
echo "  server/SHA256SUMS lists them. Listen to a clip that changed, then run scripts/demo.sh and scripts/smoke.sh."
