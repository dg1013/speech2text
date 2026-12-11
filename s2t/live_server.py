"""The live server (server/live.sh) for a scribe started with --start-server, as the Ctrl+Alt+F9 hotkey does: when
nothing answers at the scribe's --url as a recording starts, the scribe starts the server and records meanwhile.
Its client keeps trying and sends what it recorded once the server is up, about 15 s after the start on a free
GPU, minutes when another program has it; while it loads, a line every few seconds gives the time so far and an
estimate from its earlier starts (s2t/launch.py). A server the scribe started stops when the scribe quits (or its
window closes); one that was already running, or still loading, is left alone. live.sh gets the scribe's port and
actions.yaml's server: args; its output goes to ~/.cache/s2t/live-server.log.
"""
import asyncio
import json
import os
import signal
import sys
import time
import urllib.parse
import urllib.request

from s2t import launch
from s2t.sinks.http import local_opener

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOGS = os.path.expanduser("~/.cache/s2t")
LOG = os.path.join(LOGS, "live-server.log")
NAME = "the live server"
GUESS = "about 15 s on a free GPU, minutes when another program has it"


def serving(port):
    """Whether a WhisperLiveKit server for this port is running, perhaps still loading: it opens the port only
    once its model is loaded."""
    for pid in os.listdir("/proc"):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
        except OSError:  # not a process, or one that just ended
            continue
        if any(a.endswith(b"wlk") for a in args) and b"serve" in args \
                and any(a == b"--port" and b == str(port).encode() for a, b in zip(args, args[1:])):
            return True
    return False


class LiveServer:
    def __init__(self, url, args=(), command=None, log=LOG):
        parts = urllib.parse.urlsplit(url)
        self.local = parts.hostname in ("127.0.0.1", "localhost", "::1")
        self.host = "127.0.0.1" if parts.hostname == "localhost" else parts.hostname
        self.port = parts.port or (443 if parts.scheme == "wss" else 80)
        self.command = list(command or [os.path.join(ROOT, "server", "live.sh")]) + [str(a) for a in args]
        self.log = log
        self.loading = False  # from ensure() until a server answers on the port (or the one started stops)
        self._loaded = asyncio.Event()
        self._loaded.set()
        self._proc = None
        self._task = None
        self._stopping = False
        self._opener = local_opener()  # never through a proxy

    @property
    def started(self):
        """True while a server this scribe started is running."""
        return self._proc is not None and self._proc.returncode is None

    async def ready(self):
        def probe():
            try:
                with self._opener.open(f"http://{self.host}:{self.port}/health", timeout=2) as response:
                    return bool(json.loads(response.read() or b"{}").get("ready"))
            except (OSError, ValueError):
                return False

        return await asyncio.to_thread(probe)

    async def loaded(self):
        """Until no server is loading any more: it answers, or the one started has stopped."""
        await self._loaded.wait()

    def ensure(self, note):
        """In the background: start the server unless it is up or loading, then watch it until it's ready."""
        if self.local and (self._task is None or self._task.done()):
            self.loading = True
            self._loaded.clear()
            self._task = asyncio.create_task(self._run(note))

    async def _run(self, note):
        proc = None
        try:
            if await self.ready():
                return
            if serving(self.port):  # someone else's, still loading
                note(f"a live server for port {self.port} is still loading; recording meanwhile")
                while serving(self.port) and not await self.ready():
                    await asyncio.sleep(2)
                return
            os.makedirs(os.path.dirname(self.log), exist_ok=True)
            with open(self.log, "ab") as log:
                log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} the scribe starts: "
                          f"{' '.join(self.command)} (port {self.port})\n".encode())
                log.flush()
                self._stopping = False
                try:
                    self._proc = proc = await asyncio.create_subprocess_exec(
                        *self.command, cwd=ROOT, env={**os.environ, "HOST": self.host, "PORT": str(self.port),
                                         "S2T_BIN": os.environ.get("S2T_BIN") or os.path.dirname(sys.executable)},
                        stdin=asyncio.subprocess.DEVNULL, stdout=log, stderr=log,
                        start_new_session=True)  # its own process group: Ctrl+C in the scribe's window doesn't reach it
                except OSError as e:
                    note(f"couldn't start the live server ({e}); the scribe keeps recording to audio.wav")
                    return
            shown = " ".join([os.path.relpath(self.command[0], ROOT), *self.command[1:]])
            times = os.path.join(os.path.dirname(self.log), "startups.json")  # the start times, beside the log
            note(f"starting the live server ({shown}, port {self.port}); recording meanwhile. "
                 f"Log: ~/.cache/s2t/live-server.log; {launch.heads_up(NAME, times, GUESS)}")
            try:
                await launch.watch(NAME, self.ready, note, proc=proc, log=self.log, timeout=None, guess=GUESS,
                                   path=times)
            except RuntimeError:
                pass  # it stopped while loading: said below, once it has
        finally:
            self.loading = False
            self._loaded.set()
        await proc.wait()
        if not self._stopping:
            note(f"the live server stopped (exit {proc.returncode}; see ~/.cache/s2t/live-server.log). The scribe "
                 "keeps recording to audio.wav; the next recording starts the server again")

    async def stop(self, timeout=20):
        """Stop the server this scribe started, nothing else."""
        if self.started:
            self._stopping = True
            try:
                os.killpg(self._proc.pid, signal.SIGTERM)
                await asyncio.wait_for(self._proc.wait(), timeout)
            except asyncio.TimeoutError:
                os.killpg(self._proc.pid, signal.SIGKILL)
                await self._proc.wait()
            except ProcessLookupError:
                pass
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
