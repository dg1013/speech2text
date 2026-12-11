#!/usr/bin/env bash
# Downloads, once, the models a fresh checkout needs, into the caches the live server and the scribe read. Nothing
# else downloads a model: the live server and the scribe run offline, and refuse to fetch what is missing.
#
#   Whisper, for the live server      ~/.cache/whisper/<model>.pt, from OpenAI, checked against its SHA-256
#   all-MiniLM-L6-v2, by meaning      the Hugging Face cache (about 90 MB), from Hugging Face
#   the wake-word spotter             ~/.cache/s2t/models/kws/, from sherpa-onnx's releases, checked against its SHA-256
#
# Usage:  scripts/get_models.sh [turbo|fast|max]
#   turbo  Whisper large-v3-turbo, 1.6 GB: the live server's default preset; real time wants a GPU
#   fast   Whisper small.en, 0.5 GB: `server/live.sh fast`, the one to use on a CPU
#   max    Whisper large-v3, 3 GB
# Env override: S2T_BIN (the Python environment's bin folder; scripts/env.sh finds one)

set -euo pipefail
. "$(dirname "$0")/env.sh"
case "${1:-turbo}" in
  turbo) MODEL=large-v3-turbo ;;
  fast)  MODEL=small.en ;;
  max)   MODEL=large-v3 ;;
  *) echo "usage: $0 [turbo|fast|max]" >&2; exit 2 ;;
esac
export HF_HUB_DISABLE_TELEMETRY=1 DO_NOT_TRACK=1 HF_HUB_OFFLINE=0 TRANSFORMERS_OFFLINE=0

echo "1/3 Whisper $MODEL, for the live server"
"$S2T_BIN/python" -I - "$MODEL" <<'PY'
import os, sys
from whisperlivekit.whisper import _MODELS, _download  # checks the file against the SHA-256 in its address
root = os.path.join(os.getenv("XDG_CACHE_HOME", os.path.expanduser("~/.cache")), "whisper")
print("    " + _download(_MODELS[sys.argv[1]], root, False))
PY

echo "2/3 all-MiniLM-L6-v2, for commands matched by meaning"
"$S2T_BIN/python" -I - <<'PY'
from sentence_transformers import SentenceTransformer
model = SentenceTransformer("sentence-transformers/all-MiniLM-L6-v2", device="cpu")
print(f"    {model.get_sentence_embedding_dimension()} numbers per sentence: ready")
PY

echo "3/3 the wake-word spotter's model (sherpa-onnx's English keyword spotter, 3.3M parameters)"
"$S2T_BIN/python" -I - <<'PY'
import hashlib, os, tarfile, tempfile, urllib.request
NAME = "sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
URL = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/kws-models/{NAME}.tar.bz2"
SHA256 = "f170013b4716e41b62b9bfd809687c207cef798ef9bc6534d524e17af9b6561a"
home = os.path.expanduser("~/.cache/s2t/models/kws")
if os.path.isfile(os.path.join(home, NAME, "tokens.txt")):
    print(f"    {os.path.join(home, NAME)}: there already")
    raise SystemExit
os.makedirs(home, exist_ok=True)
with tempfile.TemporaryDirectory(dir=home) as tmp:
    archive = os.path.join(tmp, NAME + ".tar.bz2")
    urllib.request.urlretrieve(URL, archive)
    with open(archive, "rb") as f:
        got = hashlib.sha256(f.read()).hexdigest()
    if got != SHA256:
        raise SystemExit(f"    {URL} has SHA-256 {got}, not {SHA256}: not unpacked")
    with tarfile.open(archive) as tar:
        tar.extractall(tmp, filter="data")
    os.replace(os.path.join(tmp, NAME), os.path.join(home, NAME))
print(f"    {os.path.join(home, NAME)}")
PY
echo "done: the live server and the scribe now run without the network"
