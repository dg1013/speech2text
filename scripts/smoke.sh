#!/usr/bin/env bash
# Smoke test for the live server: start a preset on a spare loopback port, wait until it is ready, transcribe
# server/warmup.wav over REST, over the WebSocket (raw PCM, diff protocol) and through the scribe (s2t.scribe
# --input, into a throwaway notes folder, its wake-word spotter listening along: s2t/spotter.py), check it listens
# on 127.0.0.1 only and that Windows still reaches it,
# report the speed, stop it, print PASS or FAIL. The transcripts are compared with each other, not printed
# (SMOKE_SHOW_TEXT=1 prints them).
#
# Usage:  scripts/smoke.sh [preset] [live.sh flags]        e.g.  scripts/smoke.sh turbo --speaker alice
#
# Env overrides: SMOKE_PORT (8790), SMOKE_AUDIO (server/warmup.wav), SMOKE_BOOT_TIMEOUT (300 s),
#                SMOKE_WS_TIMEOUT (60 s after the audio ends), SMOKE_MIN_FREE_MIB (4000, 6000 for max presets),
#                SMOKE_MIN_AGREE (0.6, word agreement with REST), SMOKE_API_PORT (8796, the scribe's control API),
#                SMOKE_NO_WINDOWS=1 (skip the Windows check,
#                e.g. inside scripts/offline_check.sh's sealed network), S2T_BIN
#                CUDA_VISIBLE_DEVICES= (empty) runs the server on the CPU: slow, but checks everything except speed

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$(dirname "$0")/env.sh"  # S2T_BIN: the Python environment
PORT="${SMOKE_PORT:-8790}"
AUDIO="${SMOKE_AUDIO:-$ROOT/server/warmup.wav}"
URL="http://127.0.0.1:$PORT"
PRESET=turbo
case "${1:-}" in -*|"") ;; *) PRESET="$1"; shift ;; esac

FAILS=0
ok()   { echo "  ok    $*"; }
bad()  { echo "  FAIL  $*"; FAILS=$((FAILS + 1)); }
note() { echo "  note  $*"; }

stop_server() {  # SIGTERM, then SIGKILL after 10 s; prints which one it took
  kill -0 "$SRV" 2>/dev/null || { echo "gone"; return; }
  kill "$SRV" 2>/dev/null || true
  for _ in $(seq 20); do kill -0 "$SRV" 2>/dev/null || { echo "term"; return; }; sleep 0.5; done
  kill -9 "$SRV" 2>/dev/null || true
  echo "kill"
}
cleanup() {  # keep the logs only when something failed
  local status=$?
  stop_server >/dev/null
  if [ "$status" -eq 0 ]; then rm -rf "$TMP"; else echo "logs: $TMP" >&2; fi
}

echo "smoke: preset=$PRESET port=$PORT audio=${AUDIO#"$ROOT"/} $*"
[ -s "$AUDIO" ] || { echo "no audio file: $AUDIO" >&2; exit 2; }
case "$AUDIO" in
  "$ROOT"/server/*)  # one of the repo's clips: the reviewed file, and plain audio, or it isn't played (s2t/clips.py)
    "$S2T_BIN/python" -I "$ROOT/s2t/clips.py" check "$AUDIO" || { echo "smoke: not played" >&2; exit 2; } ;;
esac
if ss -ltnH "sport = :$PORT" | grep -q .; then
  echo "port $PORT is already in use; pick another with SMOKE_PORT" >&2
  exit 2
fi

# A full GPU doesn't fail under WSL: it pages to system RAM and the server looks hung, so check first
if [ "${CUDA_VISIBLE_DEVICES-unset}" = "" ]; then
  note "CUDA_VISIBLE_DEVICES is empty: running on the CPU, so the speed numbers say nothing about the GPU"
elif command -v nvidia-smi >/dev/null; then
  case "$PRESET" in max*) NEED=6000 ;; *) NEED=4000 ;; esac
  NEED="${SMOKE_MIN_FREE_MIB:-$NEED}"
  FREE="$(nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | head -n 1 | tr -d ' ')"
  if [ "${FREE:-0}" -lt "$NEED" ]; then
    echo "the GPU has $FREE MiB free and $PRESET needs about $NEED. Free it, or check everything but speed" \
         "on the CPU:  CUDA_VISIBLE_DEVICES= $0 $PRESET $*" >&2
    exit 2
  fi
fi

# 1. boot
TMP="$(mktemp -d)"
SECONDS=0
HOST=127.0.0.1 PORT="$PORT" "$ROOT/server/live.sh" "$PRESET" "$@" >"$TMP/server.log" 2>&1 &
SRV=$!
disown  # no "Killed" job notice if it has to be killed
trap cleanup EXIT
READY=""
while kill -0 "$SRV" 2>/dev/null && [ "$SECONDS" -lt "${SMOKE_BOOT_TIMEOUT:-300}" ]; do
  if curl -fsS --max-time 2 "$URL/health" 2>/dev/null | grep -q '"ready": *true'; then READY=1; break; fi
  sleep 1
done
if [ -z "$READY" ]; then
  bad "server not ready after ${SECONDS}s; end of its log:"
  tail -n 25 "$TMP/server.log" | sed 's/^/        /'
  exit 1
fi
ok "server ready in ${SECONDS}s"

# 2. who can reach it: listening sockets of the server process, then Windows through WSL's localhost forwarding
SOCKS="$(ss -ltnpH | grep "pid=$SRV," | awk '{print $4}' | sort -u | tr '\n' ' ' || true)"
[ -n "$SOCKS" ] || SOCKS="$(ss -ltnH "sport = :$PORT" | awk '{print $4}' | sort -u | tr '\n' ' ')"
NONLOCAL="$(for s in $SOCKS; do case "$s" in 127.*|"[::1]":*) ;; *) echo "$s" ;; esac; done)"
if [ -z "$SOCKS" ]; then bad "can't see the server's listening sockets"
elif [ -n "$NONLOCAL" ]; then bad "listens beyond this computer: $NONLOCAL"
else ok "listens on ${SOCKS% } only"
fi
if [ "${SMOKE_NO_WINDOWS:-0}" = 1 ]; then
  note "Windows check skipped (SMOKE_NO_WINDOWS=1)"
elif command -v powershell.exe >/dev/null; then
  WIN="$(timeout 30 powershell.exe -NoProfile -Command "try { (Invoke-WebRequest -UseBasicParsing -TimeoutSec 10 \
    http://localhost:$PORT/health).StatusCode } catch { 'unreachable' }" 2>/dev/null | tr -d '\r' || true)"
  if [ "$WIN" = 200 ]; then ok "Windows reaches it at http://localhost:$PORT (the browser page)"
  else bad "Windows can't reach http://localhost:$PORT (${WIN:-no answer}), so the browser page won't work"
  fi
fi

# 3. REST, the whole file at once: its processing time gives the real-time factor
DUR="$(ffprobe -v error -show_entries format=duration -of csv=p=0 "$AUDIO")"
read -r CODE REST_S < <(curl -sS -o "$TMP/rest.json" -w '%{http_code} %{time_total}\n' --max-time 600 \
  -F "file=@$AUDIO" -F response_format=json "$URL/v1/audio/transcriptions" || echo "000 0")
[ "$CODE" = 200 ] || bad "REST answered HTTP $CODE: $(head -c 300 "$TMP/rest.json" 2>/dev/null)"

# 4. WebSocket at real-time pace, PCM frames, diff protocol; ends when the server sends ready_to_stop.
#    --verbose makes the client log when it sent the end of audio and when the server finished; its log lines carry
#    no time, so each one is stamped on arrival.
stamp() { while IFS= read -r line; do echo "$EPOCHREALTIME $line"; done; }
"$S2T_BIN/wlk-test" "$AUDIO" --url "ws://127.0.0.1:$PORT/asr" --diff --json --verbose \
  --timeout "${SMOKE_WS_TIMEOUT:-60}" 2>&1 >"$TMP/ws.jsonl" | stamp >"$TMP/ws.err" || true

# 5. the scribe on the same file, as you would run it on the microphone: a session folder with the words saved
(cd "$ROOT" && "$S2T_BIN/python" -m s2t.scribe --url "ws://127.0.0.1:$PORT/asr" --input "$AUDIO" --api-port "${SMOKE_API_PORT:-8796}" \
  --notes "$TMP/notes" --finish-timeout "${SMOKE_WS_TIMEOUT:-60}") >"$TMP/scribe.log" 2>&1 || true
SESSION="$(ls -d "$TMP"/notes/*/* 2>/dev/null | tail -n 1 || true)"

# 6. the transcripts non-empty and agreeing with REST; how long the last words took after the audio ended
"$S2T_BIN/python" -I - "$TMP/rest.json" "$TMP/ws.jsonl" "$TMP/ws.err" "${SESSION:-none}" "${SMOKE_SHOW_TEXT:-0}" \
  >"$TMP/compare.txt" <<'PY' || true
import difflib, json, os, re, sys, wave
rest_path, ws_path, err_path, session, show = sys.argv[1:6]
try:
    rest = json.load(open(rest_path)).get("text", "")
except (OSError, ValueError):
    rest = ""
ws = ""
for raw in open(ws_path):
    if not raw.startswith("{"):
        continue
    msg = json.loads(raw)
    parts = [line["text"] for line in msg.get("lines", []) if line.get("text")]
    if msg.get("buffer_transcription"):
        parts.append(msg["buffer_transcription"])
    if parts:
        ws = " ".join(parts)
words = lambda s: re.findall(r"[\w']+", s.lower())
a, b = words(rest), words(ws)

def logged_at(message):  # stamped client log lines: "1792512601.123456 INFO:whisperlivekit.test_client:..."
    for raw in open(err_path, errors="replace"):
        if message in raw:
            return float(raw.split(" ", 1)[0])

sent, done = logged_at("End-of-audio signal sent"), logged_at("Server signaled ready_to_stop")
lag = f"{done - sent:.1f}" if sent and done else "-"
agree = lambda x, y: f"{difflib.SequenceMatcher(None, x, y).ratio() if x and y else 0:.2f}"
segs, wav_s = [], 0.0
if os.path.isdir(session):
    segs = [json.loads(line) for line in open(os.path.join(session, "transcript.jsonl"))]
    with wave.open(os.path.join(session, "audio.wav")) as w:
        wav_s = w.getnframes() / w.getframerate()
scribe = "".join(seg["text"] for seg in segs)
c = words(scribe)
print(len(a), len(b), agree(a, b), lag, len(c), len(segs), agree(a, c), f"{wav_s:.3f}")
if show == "1":
    print(f"REST:   {rest}\nWS:     {ws}\nscribe: {scribe}", file=sys.stderr)
PY
read -r N_REST N_WS AGREE LAG N_SCRIBE N_SEGS AGREE_SCRIBE WAV_S <"$TMP/compare.txt" || true
N_REST="${N_REST:-0}" N_WS="${N_WS:-0}" AGREE="${AGREE:-0}" LAG="${LAG:--}"
N_SCRIBE="${N_SCRIBE:-0}" N_SEGS="${N_SEGS:-0}" AGREE_SCRIBE="${AGREE_SCRIBE:-0}" WAV_S="${WAV_S:-0}"
RTF="$(awk -v t="$REST_S" -v d="$DUR" 'BEGIN { printf "%.2f", t / d }')"
if [ "$CODE" = 200 ]; then
  if [ "$N_REST" -gt 0 ]; then
    ok "REST: $N_REST words from $(printf '%.1f' "$DUR")s of audio in $(printf '%.2f' "$REST_S")s, real-time factor $RTF"
  else bad "REST returned no words"
  fi
fi
if [ "$LAG" = - ]; then bad "WebSocket: no ready_to_stop within ${SMOKE_WS_TIMEOUT:-60}s of the audio ending"
elif [ "$N_WS" -gt 0 ]; then ok "WebSocket: $N_WS words, final text ${LAG}s after the audio ended"
fi
[ "$N_WS" -gt 0 ] || bad "WebSocket returned no words"
if awk -v a="$AGREE" -v m="${SMOKE_MIN_AGREE:-0.6}" 'BEGIN { exit !(a >= m) }'; then ok "REST and WebSocket agree on $AGREE of words"
else bad "REST and WebSocket agree on only $AGREE of words"
fi
if [ -z "$SESSION" ]; then
  bad "scribe: no session folder; its log said:"
  grep -v '^\[' "$TMP/scribe.log" | tail -n 8 | sed 's/^/        /'  # status lines only, not the transcript
elif [ "$N_SCRIBE" -gt 0 ] && awk -v a="$AGREE_SCRIBE" -v m="${SMOKE_MIN_AGREE:-0.6}" -v w="$WAV_S" -v d="$DUR" \
     'BEGIN { exit !(a >= m && w - d < 0.1 && d - w < 0.1) }'; then
  ok "scribe: $N_SCRIBE words in $N_SEGS segment(s), agreeing with REST on $AGREE_SCRIBE; audio.wav ${WAV_S}s like the input"
else
  bad "scribe: $N_SCRIBE words in $N_SEGS segment(s), agreeing with REST on $AGREE_SCRIBE; audio.wav ${WAV_S}s," \
      "input $(printf '%.3f' "$DUR")s"
fi
if grep -q "wake-word spotter ready" "$TMP/scribe.log"; then ok "scribe: the wake-word spotter listened along"
elif grep -q "wake-word spotter off" "$TMP/scribe.log"; then note "scribe: $(grep -o 'wake-word spotter off.*' "$TMP/scribe.log" | head -n 1)"
else bad "scribe: no word from the wake-word spotter"
fi
if awk -v r="$RTF" 'BEGIN { exit !(r > 1) }'; then note "slower than real time: live captions would fall behind"; fi

# 7. stop: restarts and a systemd unit need a server that exits on SIGTERM
case "$(stop_server)" in
  term) ok "stopped on SIGTERM" ;;
  kill) note "ignored SIGTERM for 10s and had to be killed" ;;
  gone) bad "the server exited on its own during the test" ;;
esac

echo
if [ "$FAILS" -eq 0 ]; then echo "PASS  $PRESET"; else echo "FAIL  $PRESET ($FAILS checks)"; exit 1; fi
