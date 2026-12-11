#!/usr/bin/env bash
# Speech to text script using WhisperLiveKit
# chmod +x live.sh
# Usage:  ./live.sh [preset] [--lang CODE] [--speaker NAME] [flags]
#
# Presets (for accents/ different needs):
# turbo      Whisper large-v3-turbo
# fast       Whisper small.en (small for other languages)
# max        Whisper large-v3
# turbo-ct2  turbo with a faster-whisper (CTranslate2) encoder, lower latency; needs CUDA 12 libs (see below), no --speaker
# max-ct2    large-v3 the same way
#            Both -ct2 presets need CUDA 12 cuBLAS and cuDNN in ~/.cache/s2t/cu12 (or S2T_CU12_DIR), which this
#            environment lacks; when they are missing, live.sh prints the one pip command that installs them.
# qwen3      Qwen3-ASR 1.7B through vLLM (was: accents); needs pip install vllm
# voxtral    Voxtral through transformers; needs pip install transformers
#
# --lang CODE   the language spoken: a Whisper code (en, hi, es, ...; all are listed in languages.yaml), or
#               auto to detect it in each session from its first seconds of speech. Default en. When the
#               language's profile in languages.yaml names a model, that model replaces the preset's, and
#               a live_prompt there is passed too: --lang ml gets the Malayalam + English fine-tune and a
#               Malayalam example sentence, because stock Whisper can't write Malayalam and the
#               fine-tune translates it into English when streamed without the example. Live Malayalam
#               is still rough (see languages.yaml); auto hears Malayalam as Tamil. One language per
#               server; for sentences that mix languages, record and run, in the transcriber's folder
#               beside this repo, python -m transcriber.offline REC --langs ml,en
#               --lang ml works only on the author's computer: its fine-tune's weights aren't published (the
#               transcriber's train/finetune_codeswitch.py rebuilds it).
#
# --speaker NAME  adds adapters/NAME, a LoRA fine-tune for that voice; native presets only.
#                 No voice adapter is published or in this repo, so it works only with one of your own there.
#
# server/vocab.txt, if present, biases English sessions toward your jargon: one term per line, # starts a comment;
# server/vocab.local.txt (git ignores it) adds terms of your own.
#
# Example calls:
#   ./live.sh                               # turbo, English
#   ./live.sh --lang hi                     # turbo, Hindi
#   ./live.sh --lang ml                     # Malayalam model
#   ./live.sh max --lang auto               # large-v3, language detected in each session
#   ./live.sh qwen3                         # accent robust model
#   ./live.sh turbo --speaker alice         # turbo + adapters/alice
#   ./live.sh turbo --static-init-prompt "DQN, cross-play, vimBot"  # bias jargon (what vocab.txt does)
#   ./live.sh turbo --diarization          # turbo with speaker labels
#
# Env overrides: HOST (default 127.0.0.1: this computer only), PORT (default 8001; the tracker has 8000),
#                S2T_BIN (the Python environment's bin folder; scripts/env.sh finds one),
#                WHISPER_BACKEND, S2T_OFFLINE, S2T_CU12_DIR
#
# Warmup only happened once with warmup.wav
#

set -eou pipefail


# note e = errexit, u = error for undefined variables, o = catch failures inside pipelines (like cmd1 | cmd2)
# designed to be local only (no model hub calls, no telemetry; models already cached, if not set S2T_OFFLINE=0 to
# download the new model, then change it back to 1)
if [ "${S2T_OFFLINE:-1}" = "1" ]; then
  export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1
  export WANDB_MODE=disabled WANDB_DISABLED=true
fi
# no usage reports, even while downloading. ONNX Runtime, which runs the server's voice detector, would otherwise
# report every client session to mobile.events.data.microsoft.com (found by scripts/offline_check.sh)
export ORT_DISABLE_TELEMETRY=1 HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1
# torch 2.14 sends Whisper's 1-token language-ID step (--lang auto) to a Triton kernel that needs a C compiler
export TORCH_DISABLE_NATIVE_JIT=1

HERE="$(cd "$(dirname "$0")" && pwd)"
. "$HERE/../scripts/env.sh"
need() {  # need MODULE WHO: stop unless the env has that Python package
  "$S2T_BIN/python" -I -c "import importlib.util, sys; sys.exit(importlib.util.find_spec('$1') is None)" && return
  echo "[live.sh] $2 needs the Python package $1: $S2T_BIN/python -m pip install $1" >&2
  exit 1
}
PRESET=turbo
case "${1:-}" in -*|"") ;; *) PRESET="$1"; shift ;; esac

LANG_CODE=en
SPEAKER=""
FLAGS=()
while [ $# -gt 0 ]; do
  case "$1" in
    --lang|--langs|--language|--lan) LANG_CODE="${2:?$1 needs a language code}"; shift 2 ;;
    --lang=*|--langs=*|--language=*|--lan=*) LANG_CODE="${1#*=}"; shift ;;
    --speaker) SPEAKER="${2:?--speaker needs a name}"; shift 2 ;;
    --speaker=*) SPEAKER="${1#*=}"; shift ;;
    *) FLAGS+=("$1"); shift ;;
  esac
done
set -- "${FLAGS[@]}"
case "$LANG_CODE" in
  *,*) echo "[live.sh] live captions take one language or auto, not $LANG_CODE. For sentences that mix" \
            "languages, record and run, in the transcriber's folder beside this repo:" \
            "python -m transcriber.offline REC --langs $LANG_CODE" >&2
       exit 1 ;;
esac
# the code must be one of Whisper's; the language's profile in languages.yaml may name its model and
# an example prompt (one per line)
LANG_PROFILE="$("$S2T_BIN/python" -I - "$HERE/../languages.yaml" "$LANG_CODE" <<'PY'
import os, sys, yaml
from whisperlivekit.whisper.tokenizer import LANGUAGES
config, code = sys.argv[1:3]
if code != "auto" and code not in LANGUAGES:
    sys.exit(f"[live.sh] unknown language {code!r}; use auto or one of: {' '.join(LANGUAGES)}")
profile = ((yaml.safe_load(open(config, encoding="utf-8")) or {}).get("profiles") or {}).get(code) or {}
print(os.path.expanduser(profile.get("model") or ""))
print(" ".join(str(profile.get("live_prompt") or "").split()))
PY
)"
LANG_MODEL="$(sed -n 1p <<< "$LANG_PROFILE")"
LANG_PROMPT="$(sed -n 2p <<< "$LANG_PROFILE")"

OS="$(uname -s)"

# native PyTorch Whisper: faster-whisper needs CUDA 12 libraries this env doesn't have, and only the
# native backend loads fine-tuned checkpoints (--model-path, --lora-path)
WHISPER_BACKEND="${WHISPER_BACKEND:-whisper}"
DEFAULT_HOST=127.0.0.1          # this computer only; Windows still reaches it through WSL's localhost forwarding.
                                # HOST=0.0.0.0 serves the LAN

HOST="${HOST:-$DEFAULT_HOST}"
PORT="${PORT:-8001}"

MODEL=""
case "$PRESET" in
  turbo)   MODEL=large-v3-turbo; ARGS=(--backend "$WHISPER_BACKEND" --model "$MODEL") ;;
  fast)    MODEL=small.en; [ "$LANG_CODE" = en ] || MODEL=small  # small.en knows only English
           ARGS=(--backend "$WHISPER_BACKEND" --model "$MODEL" --frame-threshold 15) ;;
  max)     MODEL=large-v3; ARGS=(--backend "$WHISPER_BACKEND" --model "$MODEL") ;;
  turbo-ct2) WHISPER_BACKEND=faster-whisper; MODEL=large-v3-turbo; ARGS=(--backend faster-whisper --model "$MODEL") ;;
  max-ct2)   WHISPER_BACKEND=faster-whisper; MODEL=large-v3; ARGS=(--backend faster-whisper --model "$MODEL") ;;
  qwen3|accents)  # qwen3-vllm-metal, the old accents backend, runs only on Apple Silicon
           need vllm "the qwen3 preset"
           ARGS=(--backend qwen3-vllm --vllm-model Qwen/Qwen3-ASR-1.7B) ;;
  voxtral) need transformers "the voxtral preset"
           ARGS=(--backend voxtral --model voxtral) ;;
  *)
    echo "Unknown preset: $PRESET  (turbo|fast|max|turbo-ct2|max-ct2|qwen3|voxtral)" >&2
    exit 1 ;;
esac

if [ -n "$LANG_MODEL" ]; then
  if [ ! -s "$LANG_MODEL" ]; then
    echo "[live.sh] $LANG_MODEL, the model languages.yaml names for $LANG_CODE, is missing" >&2
    exit 1
  fi
  MODEL=""
  WHISPER_BACKEND=whisper
  ARGS=(--backend whisper --model-path "$LANG_MODEL")
fi
[ -z "$LANG_PROMPT" ] || ARGS+=(--static-init-prompt "$LANG_PROMPT")  # a later --static-init-prompt still wins

# the native backend downloads a missing model from OpenAI's servers, which the offline switches above don't stop.
# faster-whisper presets load it too: SimulStreaming runs only the encoder in CTranslate2, the decoder in PyTorch.
if [ -n "$MODEL" ] && [ "${S2T_OFFLINE:-1}" = "1" ] && [ ! -s "$HOME/.cache/whisper/$MODEL.pt" ]; then
  echo "[live.sh] $MODEL isn't on this computer; download it once by running with S2T_OFFLINE=0" >&2
  exit 1
fi

# faster-whisper (CTranslate2 4.8) is a CUDA 12 build and torch here is CUDA 13, so CUDA 12's cuBLAS and cuDNN live
# in a folder of their own: pip-installing nvidia-cudnn-cu12 into the env would overwrite torch's cuDNN, which
# nvidia-cudnn-cu13 keeps under the same nvidia/cudnn/lib file names
if [ "$WHISPER_BACKEND" = faster-whisper ]; then
  CU12="${S2T_CU12_DIR:-$HOME/.cache/s2t/cu12}"
  if [ ! -e "$CU12/nvidia/cublas/lib/libcublas.so.12" ]; then
    echo "[live.sh] faster-whisper needs CUDA 12 cuBLAS + cuDNN in $CU12; install them once with" >&2
    echo "  $S2T_BIN/python -m pip install --target $CU12 nvidia-cublas-cu12 nvidia-cudnn-cu12" >&2
    exit 1
  fi
  export LD_LIBRARY_PATH="$CU12/nvidia/cublas/lib:$CU12/nvidia/cudnn/lib${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi

# --speaker NAME: WhisperLiveKit merges the adapter into the native PyTorch weights at load, so it needs a native
# preset, and switching speakers means restarting the server
if [ -n "$SPEAKER" ]; then
  ADAPTER="$(cd "$HERE/.." && pwd)/adapters/$SPEAKER"
  if [ "$WHISPER_BACKEND" != whisper ] || [ -z "$MODEL$LANG_MODEL" ]; then
    echo "[live.sh] --speaker needs a native whisper preset (turbo, fast, max), not $PRESET" >&2
    exit 1
  fi
  if [ ! -s "$ADAPTER/adapter_config.json" ]; then
    echo "[live.sh] no adapter for $SPEAKER: $ADAPTER/adapter_config.json is missing" >&2
    exit 1
  fi
  if [ -s "$ADAPTER/adapter_model.safetensors" ]; then
    need safetensors "--speaker $SPEAKER"
  elif [ ! -s "$ADAPTER/adapter_model.bin" ]; then
    echo "[live.sh] $ADAPTER has no adapter_model.safetensors or adapter_model.bin" >&2
    exit 1
  fi
  ARGS+=(--lora-path "$ADAPTER")
fi

# server/vocab.txt, and vocab.local.txt after it when there is one, stay in the prompt for the whole session. English
# sessions only: an English prompt pulls Whisper toward writing English.
case " $* " in
  *" --static-init-prompt "*) ;;
  *) if [ -n "$MODEL" ] && [ "$LANG_CODE" = en ] && [ -s "$HERE/vocab.txt" ]; then
       VOCAB="$( { cat "$HERE/vocab.txt"; [ ! -f "$HERE/vocab.local.txt" ] || cat "$HERE/vocab.local.txt"; } | awk '/^[[:space:]]*#/ {next} {gsub(/^[[:space:]]+|[[:space:]]+$/, "")} NF {printf "%s%s", (n++ ? ", " : ""), $0}')"
       [ -z "$VOCAB" ] || ARGS+=(--static-init-prompt "$VOCAB")
     fi ;;
esac

# A new transcript line after a 1.5 s pause instead of WhisperLiveKit's 5 s. It changes only how the text is split,
# not what is heard: the scribe saves a line once the next one starts, so this saves speech a sentence or two at
# a time, with its own time, and keeps lines under the 30 s that fine-tuning clips allow
case " $* " in
  *" --pause-segmentation-seconds "*) ;;
  *) ARGS+=(--pause-segmentation-seconds 1.5) ;;
esac

# WhisperLiveKit warms the model at startup with by using the local warmup.wav clip instead of downloading it online.
# Without it the first MLX inference kills the server with "There is no Stream(gpu, 1) in current thread".
case " $* " in
  *" --warmup-file "*) ;;                                  # local clip instead of online
  *) if [ -s "$HERE/warmup.wav" ] && "$S2T_BIN/python" -I "$HERE/../s2t/clips.py" check "$HERE/warmup.wav"; then
       ARGS+=(--warmup-file "$HERE/warmup.wav")  # the clip that was reviewed, and plain audio (s2t/clips.py)
     elif [ -s "$HERE/warmup.wav" ]; then  # changed or replaced: not played
       echo "[live.sh] $HERE/warmup.wav failed its check; starting without warmup" >&2
       ARGS+=(--warmup-file "")
     else  # an empty --warmup-file skips warmup; leaving it out would download a clip from GitHub
       echo "[live.sh] $HERE/warmup.wav is missing; starting without warmup" >&2
       ARGS+=(--warmup-file "")
     fi ;;
esac

case "$HOST" in
  127.*|localhost|::1) ;;
  *) echo "[live.sh] warning: HOST=$HOST lets other computers reach this server" >&2 ;;
esac

echo "[live.sh] preset=$PRESET language=$LANG_CODE backend+model: ${ARGS[*]} host=$HOST port=$PORT extra: $*" >&2

# --pcm-input: clients send raw s16le 16 kHz mono (the scribe, wlk-test); the browser page switches to AudioWorklet
exec "$S2T_BIN/wlk" serve --language "$LANG_CODE" --host "$HOST" --port "$PORT" --pcm-input "${ARGS[@]}" "$@"
