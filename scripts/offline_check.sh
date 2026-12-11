#!/usr/bin/env bash
# Proof that the bot needs nothing beyond this computer while it runs, in two parts:
#   1. sealed  the smoke test (server, REST, WebSocket, scribe) and a 2 s microphone probe inside a network that has
#              nothing but loopback (unshare -rn), so any attempt to reach another machine fails
#   2. audit   the same on the normal network under strace, listing every address the processes connect, send or
#              bind to. It passes when each one is this computer (loopback, a local socket, the Windows host) and no
#              name is looked up: a DNS query leaves the machine even when it starts at a local resolver.
# The microphone probe listens for 2 s and keeps nothing; OFFLINE_CHECK_MIC=0 skips it. Transcripts are never printed,
# and the strace log holds addresses only (-s 0: no data).
#
# Usage:  scripts/offline_check.sh [preset] [live.sh flags]
# Env overrides: SMOKE_PORT (8790), OFFLINE_CHECK_MIC (1), S2T_BIN

set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$(dirname "$0")/env.sh"  # S2T_BIN: the Python environment
PRESET=turbo
case "${1:-}" in -*|"") ;; *) PRESET="$1"; shift ;; esac

# 2 s through WSLg's PulseAudio, the way s2t.scribe records; reports only how much audio arrived
MIC_PROBE="$(cat <<'PY'
import asyncio, sys
sys.path.insert(0, sys.argv[1])
from s2t.capture import Capture

async def listen():
    cap = Capture()  # no wav_path: nothing is written
    task = asyncio.create_task(cap.run())
    await asyncio.sleep(2.0)
    cap.stop()
    await task
    return cap

cap = asyncio.run(listen())
if not cap.head:
    sys.exit(f"  FAIL  microphone: no audio arrived ({cap.error or 'silent stream'})")
print(f"  ok    microphone: {cap.seconds:.1f}s of audio arrived through WSLg's PulseAudio (nothing kept)")
PY
)"
mic_probe() {  # mic_probe [command prefix, e.g. strace ...]
  [ "${OFFLINE_CHECK_MIC:-1}" = 1 ] || { echo "  note  microphone probe skipped (OFFLINE_CHECK_MIC=0)"; return 0; }
  "$@" "$S2T_BIN/python" -I -c "$MIC_PROBE" "$ROOT"
}

if [ "${S2T_SEALED:-0}" = 1 ]; then  # part 1, running inside the namespace that part 0 below started
  ip link set lo up
  if [ -n "$(ip route)" ] || [ "$(ip -br link | wc -l)" != 1 ]; then
    echo "  FAIL  the network isn't sealed: $(ip -br link | awk '{print $1}' | tr '\n' ' ')routes: $(ip route)"
    exit 1
  fi
  echo "  ok    sealed: loopback is the only interface, and no route leads anywhere"
  status=0
  SMOKE_NO_WINDOWS=1 "$ROOT/scripts/smoke.sh" "$PRESET" "$@" || status=1
  mic_probe || status=1
  exit $status
fi

command -v unshare >/dev/null && command -v strace >/dev/null || { echo "needs unshare and strace" >&2; exit 2; }
LOGS="$(mktemp -d)"
FAILED=""

echo "== 1. sealed: no network but loopback"
S2T_SEALED=1 unshare -rn -- "$ROOT/scripts/offline_check.sh" "$PRESET" "$@" || FAILED+=" sealed"

echo
echo "== 2. audit: every address the same run reaches on the normal network"
TRACE=(strace -f --seccomp-bpf -s 0 -e trace=execve,clone,clone3,fork,vfork,connect,sendto,sendmsg,sendmmsg,bind)
"${TRACE[@]}" -o "$LOGS/smoke.strace" -- "$ROOT/scripts/smoke.sh" "$PRESET" "$@" || FAILED+=" smoke"
mic_probe "${TRACE[@]}" -o "$LOGS/mic.strace" -- || FAILED+=" microphone"
"$S2T_BIN/python" -I - "$LOGS"/*.strace <<'PY' || FAILED+=" audit"
import collections, os, re, sys

prog, where, problems = {}, collections.defaultdict(set), []
for path in sys.argv[1:]:
    for line in open(path, errors="replace"):
        m = re.match(r"(\d+)\s+(.*)", line)
        if not m:
            continue
        pid, call = int(m[1]), m[2]
        if (ex := re.match(r'execve\("([^"]+)".*\)\s+=\s+0\s*$', call)):
            prog[pid] = os.path.basename(ex[1])
            continue
        if (child := re.match(r"(?:<\.\.\. )?(?:clone3?|v?fork)\b.*=\s+(\d+)\s*$", call)):
            prog[int(child[1])] = prog.get(pid, "?")  # threads and children start as their parent's program
            continue
        fam = re.search(r"sa_family=(AF_[A-Z0-9]+)", call)
        if not fam or fam[1] in ("AF_UNSPEC", "AF_NETLINK"):  # NETLINK: the kernel's own interface queries
            continue
        kind, who = call.split("(", 1)[0].lstrip("<. "), prog.get(pid, "?")
        port = re.search(r"sin6?_port=htons\((\d+)\)", call)
        port = int(port[1]) if port else None
        if fam[1] == "AF_INET":
            ip = (re.search(r'inet_addr\("([^"]+)"\)', call) or [None, "?"])[1]
        elif fam[1] == "AF_INET6":
            ip = (re.search(r'inet_pton\(AF_INET6, "([^"]+)"', call) or [None, "?"])[1]
        if fam[1] in ("AF_INET", "AF_INET6"):
            loopback = ip.startswith("127.") or ip in ("::1",) or ip.startswith("::ffff:127.")
            target = f"{ip}:{port}" if ":" not in ip else f"[{ip}]:{port}"
            if port == 53:
                problems.append(f"name lookup (DNS) through {target} by {who}")
            elif kind == "bind":
                if not loopback and port:
                    problems.append(f"listens on every interface at {target}: {who}")
                where[f"listens on {target}" if port else "binds a port of its own choosing"].add(who)
            elif not loopback:
                problems.append(f"{kind} to {target} by {who}")
            else:
                where[f"{target} (loopback)"].add(who)
        elif fam[1] == "AF_UNIX":
            sock = re.search(r'sun_path=(@?"[^"]*")', call)
            sock = sock[1].strip('"') if sock else "(unnamed)"
            if sock.startswith("/run/systemd/resolve/"):
                problems.append(f"name lookup through systemd-resolved by {who}")
            else:
                where[f"{sock} (local socket)"].add(who)
        elif fam[1] == "AF_VSOCK":
            where["Hyper-V socket to the Windows host (Windows interop)"].add(who)
        else:
            problems.append(f"{kind} on {fam[1]} by {who}: {call[:120]}")

for target in sorted(where):
    print(f"  seen  {target}: {', '.join(sorted(where[target]))}")
for p in dict.fromkeys(problems):
    print(f"  FAIL  {p}")
if problems:
    sys.exit(1)
print("  ok    audit: every address is this computer, and nothing looked up a name")
PY

echo
if [ -z "$FAILED" ]; then
  rm -rf "$LOGS"
  echo "PASS  nothing in the run needs or reaches another machine"
else
  echo "FAIL  ($FAILED ); strace logs kept in $LOGS"
  exit 1
fi
