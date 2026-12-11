#!/usr/bin/env bash
# The public walkthrough in one command. The scribe plays server/demo.wav as if it were the microphone (a dictated
# sentence, a pause, then "Computer, add eggs and coffee to the shopping list.", spoken by a synthetic voice), in real
# time, to the live server, which this starts first unless one answers on the port already, and stops again at the
# end; the scribe quits at the end of the clip. Then this prints what came of it: the recording's note (note.md), its
# timestamped transcript (transcript.jsonl) and the notebook note the command wrote. Everything goes into a folder of
# its own, notes/demo/ (git ignores notes/), so nothing else is touched; the models must be downloaded first
# (scripts/get_models.sh). It exits 1 when the scribe failed, or, for one of the repo's demo clips, when the command
# wrote no note.
#
# A file is not the person at the microphone, so the scribe carries out nothing a file says, with one thing allowed
# here: commands that write a note, into this run's own notebook folder (--file-commands notebook). A clip of the
# repo's is played only if it is the one that was reviewed (s2t/clips.py, server/SHA256SUMS); a file of your own is
# played as it is.
#
# Usage:  scripts/demo.sh [preset] [voice|audio]
#           preset   turbo when PyTorch sees a GPU, else fast
#           voice    heart (the default), bella or puck: the same words by another voice (server/demo-bella.wav, ...)
#           audio    a file of your own
# Env:    DEMO_OUT (notes/demo), DEMO_PORT (8001; a live server already running there is used as it is, its preset
#         whatever it was started with), S2T_BIN

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/env.sh"
case "${1:-}" in heart|bella|puck) set -- "" "$1" ;; esac  # a voice alone: the preset is chosen here
PRESET="${1:-}"
if [ -z "$PRESET" ]; then
  if "$S2T_BIN/python" -I -c "import sys, torch; sys.exit(not torch.cuda.is_available())" 2>/dev/null; then
    PRESET=turbo
  else
    PRESET=fast
  fi
fi
case "${2:-heart}" in
  heart) CLIP="$ROOT/server/demo.wav" ;;
  bella|puck) CLIP="$ROOT/server/demo-$2.wav" ;;
  *) CLIP="$2" ;;
esac
AUDIO="$(cd "$(dirname "$CLIP")" && pwd)/$(basename "$CLIP")"
OUT="${DEMO_OUT:-$ROOT/notes/demo}"
PORT="${DEMO_PORT:-8001}"

command -v ffmpeg >/dev/null || { echo "demo: ffmpeg isn't installed (on Ubuntu or WSL: sudo apt install ffmpeg)" >&2; exit 1; }
case "$PRESET" in turbo) MODEL=large-v3-turbo ;; fast) MODEL=small.en ;; max) MODEL=large-v3 ;; *) MODEL="" ;; esac
if [ -n "$MODEL" ] && [ ! -s "${XDG_CACHE_HOME:-$HOME/.cache}/whisper/$MODEL.pt" ]; then
  echo "demo: Whisper $MODEL isn't downloaded yet; run once: scripts/get_models.sh $PRESET" >&2
  exit 1
fi
case "$AUDIO" in
  "$ROOT"/server/*)  # one of the repo's clips: the reviewed file, and plain audio, or it isn't played
    "$S2T_BIN/python" -I "$ROOT/s2t/clips.py" check "$AUDIO" || { echo "demo: not played" >&2; exit 1; } ;;
esac
mkdir -p "$OUT"
cd "$ROOT"
BEFORE="$(mktemp)"  # a note changed after this was written by this run
SRV=""
finish() {
  rm -f "$BEFORE"
  if [ -n "$SRV" ] && kill -0 "$SRV" 2>/dev/null; then
    kill "$SRV" 2>/dev/null || true
    wait "$SRV" 2>/dev/null || true
  fi
}
trap finish EXIT
ready() {  # whether a live server answers on the port, its model loaded
  "$S2T_BIN/python" -I -c "import json, sys, urllib.request as u
try: sys.exit(not json.load(u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:$PORT/health', timeout=2)).get('ready'))
except Exception: sys.exit(1)"
}
if ready; then
  echo "demo: using the live server already running on 127.0.0.1:$PORT"
else
  echo "demo: starting the live server's $PRESET preset on 127.0.0.1:$PORT (its log: ${OUT#"$ROOT"/}/live-server.log)"
  HOST=127.0.0.1 PORT="$PORT" "$ROOT/server/live.sh" "$PRESET" >"$OUT/live-server.log" 2>&1 &
  SRV=$!
  SECONDS=0
  until ready; do
    if ! kill -0 "$SRV" 2>/dev/null || [ "$SECONDS" -gt 600 ]; then
      echo "demo: the live server didn't start; the end of its log:" >&2
      tail -n 15 "$OUT/live-server.log" >&2
      exit 1
    fi
    sleep 1
  done
  echo "demo: the live server is up after ${SECONDS}s"
fi
echo "demo: $(basename "$AUDIO") played as the microphone; everything written goes into ${OUT#"$ROOT"/}/"
"$S2T_BIN/python" -m s2t.scribe --url "ws://127.0.0.1:$PORT/asr" --input "$AUDIO" --file-commands notebook \
  --notes "$OUT/recordings" --notebook "$OUT/notebook" --api-port 0

SESSION="$(ls -td "$OUT"/recordings/*/*/ | head -n 1)"
SESSION="${SESSION%/}"
show() { echo; echo "== ${1#"$ROOT"/}"; cat "$1"; }
show "$SESSION/note.md"
show "$SESSION/transcript.jsonl"
NOTES=0
for note in "$OUT"/notebook/*.md; do
  [ -e "$note" ] || continue
  show "$note"
  if [ "$note" -nt "$BEFORE" ]; then NOTES=$((NOTES + 1)); fi
done
echo
echo "demo: the recording is in ${SESSION#"$ROOT"/}/ (audio.wav beside the note); the notebook in ${OUT#"$ROOT"/}/notebook/"
case "$AUDIO" in
  "$ROOT"/server/demo*.wav)
    if [ "$NOTES" -eq 0 ]; then
      echo "demo: FAILED: the command wrote nothing to a note this time (the scribe's lines above say why)" >&2
      exit 1
    fi ;;
esac
