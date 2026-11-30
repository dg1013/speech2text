#!/usr/bin/env bash
# vimBot's model server (vLLM on 127.0.0.1:8011, about 13.5 GB of GPU memory) for the scribe's "computer, vim: ..."
# commands. It runs vimBot's own scripts/serve/serve.sh unchanged, with vLLM kept on this computer: no usage
# reports (otherwise posted to stats.vllm.ai), no model-hub downloads, and its processes talking to each other over
# loopback (otherwise it finds its own address by "connecting" to 8.8.8.8). The scribe starts it after asking you;
# you can also run it yourself, and stop it with Ctrl+C.
#
# Audited under strace with these settings, two things remain, both inside PyTorch: its distributed
# store still listens on every interface (on WSL's default NAT network only Windows on this computer can reach it,
# as with the loopback servers), and it makes two reverse-DNS lookups of 127.0.0.1, which reach the router's DNS
# because /etc/hosts has no IPv6-style loopback entry.
#
# Usage:  scripts/vimbot_server.sh [serve.sh flags]
# Env overrides: VIMBOT_DIR (default: ../vimBot next to this repo), and serve.sh's own (PORT, GPU_UTIL, MODEL)

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
VIMBOT="${VIMBOT_DIR:-$(dirname "$ROOT")/vimBot}"
[ -f "$VIMBOT/scripts/serve/serve.sh" ] || { echo "no vimBot at $VIMBOT (set VIMBOT_DIR)" >&2; exit 2; }
export VLLM_NO_USAGE_STATS=1 DO_NOT_TRACK=1 HF_HUB_DISABLE_TELEMETRY=1 ORT_DISABLE_TELEMETRY=1
export VLLM_HOST_IP=127.0.0.1 VLLM_LOOPBACK_IP=127.0.0.1
export GLOO_SOCKET_IFNAME=lo NCCL_SOCKET_IFNAME=lo TP_SOCKET_IFNAME=lo
export HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 HF_DATASETS_OFFLINE=1
exec bash "$VIMBOT/scripts/serve/serve.sh" "$@"
