"""Take notes as you speak and act on spoken commands: microphone -> live server -> notes/<date>/<time>/.

Start the server first (server/live.sh), then run this and talk; it records at once (--idle waits instead). Each
stretch of speech is printed once settled, with the words still being decided in grey below. Commands start with
"computer" and run after a short pause: "computer, copy that", "computer, type ...", "computer, vim: ..." and the
rest of actions.yaml. Enter in this terminal stands in for the pause: the grey line is final at once, and a
command in it runs. A command may go on across a pause ("Computer, use vim... um... on the clipboard"): its words
wait in grey for the rest, two more lines at most.
"Computer, stop recording", Ctrl+Alt+F9 or POST /stop end the note and leave the scribe waiting; Ctrl+Alt+F9 or
POST /start begin the next one. Ctrl+C quits, after the server's last words (press it again to quit at once). If
the server isn't up yet or restarts mid-note, the scribe keeps recording, reconnects, and resends what the server
hadn't settled. With --start-server (the hotkey's scribe has it) the scribe starts the server itself when none
answers, and stops it again when it quits (s2t/live_server.py). A small keyword spotter listens to the same audio for
"computer" (s2t/spotter.py), since the server sometimes loses the first word after a long pause; --no-spotter
leaves the wake word to the transcript alone.

usage: python -m s2t.scribe [--url ws://127.0.0.1:8001/asr] [--start-server [--preset fast]] [--notes DIR]
       [--notebook DIR] [--pause 3] [--idle] [--api-port 8765] [--actions actions.yaml] [--no-spotter]
       [--input FILE [--file-commands notebook]]
With --input a file stands in for the microphone, and the scribe quits when it ends; its exit status is 1 when the
file couldn't be read or the server never finished (what was final is saved all the same). A file is not you, so
commands said in it are shown and not run, Windows is never touched, and the tracker, your files and the open
windows aren't looked at; --file-commands notebook lets a file's commands write notes, and nothing else, into the
folder --notebook names (s2t/dispatch.py). The file must be the kind of audio its name says (s2t/capture.py).
"""
import argparse
import asyncio
import collections
import datetime
import os
import shutil
import signal
import sys
import termios
import tty

from s2t import api, commands, config, usage
from s2t.capture import Capture
from s2t.client import UNREACHABLE, LiveClient
from s2t.dispatch import make as make_dispatcher
from s2t.live_server import LiveServer
from s2t.notes import CLOSING, Session, clock, paragraphs
from s2t.sinks.windows import TITLE
from s2t.spotter import WORD as SPOTTED_WORD, Heard, Spotter

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LOG = os.path.expanduser("~/.cache/s2t/scribe.log")  # the status lines ("-- ...") and commands, not the speech
GREY, BOLD, RESET, CLEAR = "\033[90m", "\033[1m", "\033[0m", "\r\033[K"


def shown(path):
    rel = os.path.relpath(path)
    return path if rel.startswith("..") else rel


class View:
    """The terminal: final segments as they settle, and on a TTY one grey status line below them with the
    recording time, the input level and the words in progress, or that the scribe is waiting."""

    def __init__(self, out=sys.stdout, log=LOG):
        self.out = out
        self.tty = out.isatty()
        self.capture = None
        self.line = self.buffer = ""
        self.file = ""  # the current file's name, chosen by voice
        self.log_path = log
        if self.tty:
            out.write(f"\033]0;{TITLE}\007")  # the window's title, by which new vim windows are put beside it
            out.flush()

    def log(self, text):
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            with open(self.log_path, "a", encoding="utf-8") as f:
                f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}  {text}\n")
        except OSError:
            pass

    def attach(self, capture):
        self.capture, self.line, self.buffer = capture, "", ""
        self.paint()

    def final(self, seg):
        text = seg["text"]
        closing = CLOSING.match(text)  # the last mark of the line already printed; note.md puts it back there
        self.say(f"[{clock(seg['start'])}] {text[closing.end() if closing else 0:].strip()}")

    def command(self, seg):
        """A command as it was heard: shown, not kept in the note ("?" when it still has to be confirmed)."""
        sign = "?" if seg.get("unsure") else "»"
        mark = f"{BOLD}{sign}{RESET}" if self.tty else sign
        self.say(f"[{clock(seg['start'])}] {mark} {seg['text'].strip()}")
        self.log(f"{sign} {seg['text'].strip()}")

    def note(self, text):
        self.say(f"{GREY}-- {text}{RESET}" if self.tty else f"-- {text}")
        self.log(text)

    def say(self, text):
        self.out.write((CLEAR if self.tty else "") + text + "\n")
        self.paint()

    def live(self, line, buffer, held=""):
        """held: the words of a command begun on an earlier line, not finished yet."""
        self.line, self.buffer = " ".join(w for w in (held.strip(), line.strip()) if w), buffer.strip()
        self.paint()

    def paint(self):
        if not self.tty:
            return
        width = shutil.get_terminal_size().columns - 1
        if self.capture is None:
            self.out.write(f"{CLEAR}{GREY}{'o waiting: Ctrl+Alt+F9 records, Ctrl+C quits'[:width]}{RESET}")
            self.out.flush()
            return
        level = "#" * int(min(self.capture.level * 5, 1.0) * 5)  # x5: speech peaks are well below full scale
        head = f"o {clock(self.capture.seconds)} {level:<5} " + (f"[{self.file}] " if self.file else "")
        words = " ".join(w for w in (self.line, self.buffer) if w)
        room = max(width - len(head), 10)
        if len(words) > room:
            words = "…" + words[-(room - 1):]
        self.out.write(f"{CLEAR}{GREY}{head}{words}{RESET}")
        self.out.flush()


class Recording:
    """One note: its session folder, the capture, the connection to the server, and the wake-word spotter listening
    along. With --input, `offset` is where in the file this note begins, so a new note carries on through the file."""

    def __init__(self, scribe, offset=0.0):
        args = scribe.args
        self.offset = offset
        self.session = Session(args.notes, pause=args.pause)
        self.capture = Capture(wav_path=self.session.audio_path, source=args.input, offset=offset)
        self.heard = Heard()  # when the spotter heard "computer", for the lines that follow
        self.client = LiveClient(args.url, self.capture,
                                 on_final=lambda seg: scribe.on_final(self, self.spotted(seg)),
                                 on_live=lambda line, buffer: scribe.view.live(line, buffer,
                                                                               scribe.dispatch.holding(self.session)),
                                 on_status=scribe.server_news,
                                 on_settled=lambda seg: scribe.dispatch.settled(self.spotted(seg), self.session),
                                 settle=scribe.config["settle"])
        self.capturing = asyncio.create_task(self.capture.run())
        self.transcribing = asyncio.create_task(self.client.run())
        self.spotting = asyncio.create_task(scribe.spotter.follow(self.capture, self.heard)) if scribe.spotter else None

    def spotted(self, seg):
        """The segment, with when the spotter heard the wake word open it (seg["wake"]) if it did."""
        at = self.heard.at(seg["start"])
        return seg if at is None else {**seg, "wake": at}


class Scribe:
    def __init__(self, args):
        self.args = args
        self.config, self.grammar = commands.load(args.actions, local=True)  # with local.yaml's folders
        if getattr(args, "notebook", None):  # the notebook's folder for this run, in place of the settings' one
            self.config["notebook"] = {**(self.config.get("notebook") or {}), "folder": args.notebook}
        self.view = View()
        self.dispatch = make_dispatcher(self.config, self.grammar, self)
        self.spotter = None if getattr(args, "no_spotter", False) or self.grammar.wake_word.lower() != SPOTTED_WORD \
            else Spotter()  # its model knows "computer" only
        server_args = list((self.config.get("server") or {}).get("args") or [])
        if getattr(args, "preset", None):  # live.sh's first argument
            server_args = [args.preset] + server_args
        self.server = LiveServer(args.url, server_args)
        self.rec = None  # the recording in progress
        self.recent = collections.deque(maxlen=100)  # final segments, for GET /last
        self.subscribers = set()  # queues of the API's /stream clients
        self.api_server = None
        self.failed = None  # what stopped an --input run
        self.quit, self.quit_now = asyncio.Event(), asyncio.Event()
        self._finishing = set()
        self._tasks = set()
        self._lock = asyncio.Lock()
        self._tty = None
        self.hung_up = False  # the terminal closed

    # --- state, for the dispatcher and the API ---

    @property
    def recording(self):
        return self.rec is not None

    def status(self):
        rec = self.rec
        return {"recording": rec is not None, "session": rec.session.dir if rec else None,
                "seconds": round(rec.capture.seconds, 1) if rec else 0.0, "dictation": self.dispatch.dictation,
                "vimbot_model": "started by the scribe" if self.dispatch.vim.started_model else None,
                "live_server": "started by the scribe" if self.server.started else None,
                "intents": ("ready" if self.grammar.intents.ready else self.grammar.intents.error or "loading")
                if self.grammar.intents else "off",
                "spotter": ("ready" if self.spotter.ready else self.spotter.error or "loading") if self.spotter else "off",
                "file": self.dispatch.current_file.path if self.dispatch.current_file else None}

    def publish(self, event):
        for queue in list(self.subscribers):
            queue.put_nowait(event)

    def later(self, coro):
        task = asyncio.create_task(coro)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def on_final(self, rec, seg):
        for kept in self.dispatch.final(seg, rec.session):
            self._keep(rec, kept)

    def _keep(self, rec, seg):
        if seg.get("command"):
            self.view.command(seg)
            return
        seg = {k: v for k, v in seg.items() if k not in ("enter", "wake", "woken")}  # the spotter's marks aren't kept
        rec.session.add(seg)
        self.view.final(seg)
        self.recent.append(seg)
        self.publish({"type": "segment", **seg, "session": rec.session.name})

    # --- recording ---

    async def start(self, offset=0.0):
        async with self._lock:
            if self.rec or self.quit.is_set():
                return
            self.rec = rec = Recording(self, offset)
        self.view.attach(rec.capture)
        self.view.note(f"recording to {shown(rec.session.dir)}")
        if self.args.start_server:
            self.server.ensure(self.view.note)
        self.publish({"type": "state", "recording": True, "session": rec.session.name})
        self.later(self._watch(rec))
        self.later(self._live(rec))

    async def _live(self, rec):
        """Says, and beeps, once the microphone's first audio has arrived: what you say before it isn't recorded
        (the hotkey's two rising beeps only mean the scribe is starting)."""
        if self.args.input:
            return
        try:
            await asyncio.wait_for(rec.capture.started.wait(), 15)
        except asyncio.TimeoutError:
            return
        if rec.capture.error or self.rec is not rec:
            return
        self.view.note("listening: the microphone is live")
        await self._beep(880, 150)

    async def _beep(self, freq, ms):
        try:
            await self.dispatch.windows.beep(freq, ms)
        except Exception:  # no powershell.exe: no beep, nothing else lost
            pass

    def server_news(self, text):
        """The client's connection news, less its retries while the server it waits for is loading."""
        if not (self.server.loading and text.startswith(UNREACHABLE)):
            self.view.note(text)

    async def stop(self, why="stopping"):
        async with self._lock:
            rec, self.rec = self.rec, None
        if rec is None:
            return
        self.view.attach(None)
        self.view.note(f"{why}; finishing the last words")
        self.publish({"type": "state", "recording": False})
        if not self.args.input:
            self.later(self._beep(440, 150))
        rec.capture.stop()
        await self._finish(rec)
        self.dispatch.stopped()  # a note still being taken is saved (a new note keeps it open)

    async def new_note(self):
        """The next note begins when the command runs, about two seconds after it was said (the settle pause and
        the server's lag); speech started within that time still goes into the note before."""
        async with self._lock:
            old, self.rec = self.rec, None
        if old:
            old.capture.stop()  # it finishes its last words while the next note records
        await self.start(old.offset + old.capture.seconds if old and self.args.input else 0.0)
        if old:
            await self._finish(old)

    async def _watch(self, rec):
        """A recording whose capture or connection ends on its own (the end of --input, a microphone or server
        failure) is stopped and saved."""
        await asyncio.wait({rec.capturing, rec.transcribing}, return_when=asyncio.FIRST_COMPLETED)
        failed = rec.transcribing.done() and not rec.transcribing.cancelled() and rec.transcribing.exception()
        if failed:
            self._fail(f"lost the server: {failed}")
            self.view.note(f"lost the server: {failed}")
        elif rec.capture.error:
            self._fail(f"the audio input failed: {rec.capture.error}")
            self.view.note(f"audio input stopped: {rec.capture.error}")
        if self.rec is rec:
            await self.stop("the audio ended" if self.args.input else "recording stopped")
        if self.args.input and self.rec is None:  # not after "new note", which carries on through the file
            self.quit.set()

    def _fail(self, why):
        """What stopped an --input run, which then exits with a failing status (the first reason is kept). A run of the
        microphone has none: it waits for the next recording."""
        if self.args.input and self.failed is None:
            self.failed = why

    async def _finish(self, rec):
        self._finishing.add(rec)
        quitting = asyncio.create_task(self.quit_now.wait())
        try:
            await rec.capturing
            if rec.capture.error and not rec.capture.head:  # no audio came at all: nothing for the server to finish
                rec.transcribing.cancel()
                done = {rec.transcribing}
            else:
                if self.server.loading:  # the server's last words can't start before the server does
                    self.view.note("waiting for the live server to load")
                    loaded = asyncio.create_task(self.server.loaded())
                    await asyncio.wait({loaded, quitting}, return_when=asyncio.FIRST_COMPLETED)
                    loaded.cancel()
                done, _ = await asyncio.wait({rec.transcribing, quitting}, timeout=self.args.finish_timeout,
                                             return_when=asyncio.FIRST_COMPLETED)
            if rec.transcribing not in done:
                rec.transcribing.cancel()
                self.view.note("the server didn't finish; the note has everything that was final")
                if quitting not in done:
                    self._fail(f"the live server didn't finish within {self.args.finish_timeout:g} s (the note has "
                               "everything that was final)")
        finally:
            quitting.cancel()
            if rec.spotting:  # done already, unless its model never loaded
                rec.spotting.cancel()
            for seg in self.dispatch.release(rec.session):  # words held for a command that never came
                self._keep(rec, seg)
            rec.session.close()
            self._finishing.discard(rec)
        n_para = len(paragraphs(rec.session.segments, self.args.pause))
        self.view.say(f"saved {shown(rec.session.dir)}/: note.md ({n_para} paragraphs), transcript.jsonl "
                      f"({len(rec.session.segments)} segments), audio.wav ({clock(rec.capture.seconds)})")
        self.view.log(f"saved {rec.session.dir}: {len(rec.session.segments)} segments, {clock(rec.capture.seconds)}")

    # --- running ---

    def _interrupt(self):
        (self.quit_now if self.quit.is_set() else self.quit).set()

    def _keys_on(self):  # y / n answer the scribe's questions
        if not sys.stdin.isatty():
            return
        fd = sys.stdin.fileno()
        self._tty = termios.tcgetattr(fd)
        tty.setcbreak(fd)  # keys arrive one at a time, unechoed; Ctrl+C still interrupts
        asyncio.get_running_loop().add_reader(fd, lambda: self._key(os.read(fd, 1).decode(errors="ignore")))

    def _key(self, ch):
        if ch in ("\r", "\n"):
            self.end_line()
        else:
            self.dispatch.key(ch)

    def end_line(self):
        """Enter: the grey line is final now, as after a pause, and a command in it, or finished by it, runs."""
        if self.rec and self.rec.client.end_line() is None:
            self.view.note("Enter: nothing new heard yet")

    def _keys_off(self):
        if self._tty is not None:
            fd = sys.stdin.fileno()
            asyncio.get_running_loop().remove_reader(fd)
            try:
                termios.tcsetattr(fd, termios.TCSADRAIN, self._tty)
            except (termios.error, OSError):  # the terminal is gone
                pass
            self._tty = None

    def _hangup(self):
        """The terminal closed: quit as Ctrl+C does, saving the note and stopping what the scribe started, with
        nobody left to show anything to or ask."""
        self.hung_up = True
        self._keys_off()
        devnull = os.open(os.devnull, os.O_RDWR)
        for fd in (0, 1, 2):
            os.dup2(devnull, fd)
        self.quit.set()

    def _background(self):
        """What runs alongside a recording: the commands' worker and the screen, and, for the microphone only, what
        the commands' slots are checked against (the tracker's companies, the files' folders, the open windows) and
        vimBot's idle model. A file's commands aren't carried out, so nothing is looked up for them."""
        mine = [self.dispatch.run(), self._tick()]
        return mine if self.args.input else mine + [self.dispatch.watch_vim(), self.dispatch.watch_companies()]

    async def _tick(self):
        while True:
            await asyncio.sleep(0.2)
            self.view.paint()

    async def run(self):
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(sig, self._interrupt)
        loop.add_signal_handler(signal.SIGHUP, self._hangup)
        if self.args.start_server and not self.server.local:
            self.view.note(f"--start-server starts a server only on this computer, and {self.args.url} isn't")
        self._keys_on()
        if self.args.api_port:
            sock = api.listen(self.args.api_port)
            if sock:
                self.later(api.serve(self, sock))
            else:
                self.view.note(f"127.0.0.1:{self.args.api_port} is taken (another scribe?), so this one has no "
                               "control API and the hotkey won't reach it")
        if self.args.input:
            may = (f"only its notebook commands run, writing into {shown(self.dispatch.notebook.folder)}"
                   if self.dispatch.file_may == "notebook" else "commands said in it are shown, not run")
            self.view.note(f"the audio is a file, which gives no orders: {may}")
        for coro in self._background():
            self.later(coro)
        if not self.args.input:
            self.later(self.dispatch.windows.warm())
        if self.grammar.intents and not self.args.no_intents:  # the model loads in its thread; the news comes here
            self.grammar.intents.start(lambda text: loop.call_soon_threadsafe(self.view.note, text))
        if self.spotter:  # its model loads in a thread too; a recording's audio waits in memory meanwhile
            self.spotter.start(lambda text: loop.call_soon_threadsafe(self.view.note, text))
        try:
            if self.args.idle:
                self.view.attach(None)
            else:
                await self.start()
            await self.quit.wait()
            if self.rec:
                self.view.note("quitting (Ctrl+C again to quit at once)")
                await self.stop("stopping")
            while self._finishing and not self.quit_now.is_set():
                await asyncio.sleep(0.2)
            if self.dispatch.pending:
                self.view.note("finishing the last commands (Ctrl+C again to quit at once)")
                done = asyncio.create_task(self.dispatch.drain())
                quitting = asyncio.create_task(self.quit_now.wait())
                await asyncio.wait({done, quitting}, timeout=self.args.finish_timeout,
                                   return_when=asyncio.FIRST_COMPLETED)
                done.cancel()
                quitting.cancel()
            if self.dispatch.vim.started_model and not self.quit_now.is_set():
                if self.hung_up or await self.dispatch.ask("vimBot's model server, started by this scribe, is still "
                                                           "running. Shut it down?", timeout=30):
                    await self.dispatch.vim.stop_model()
                    self.view.note("vimBot's model server stopped")
                else:
                    self.view.note("vimBot's model server left running (scripts/vimbot_server.sh's process; "
                                   "pkill -f 'vllm serve' stops it)")
        finally:
            if self.server.started:
                self.view.note("stopping the live server this scribe started")
            await self.server.stop(timeout=5 if self.quit_now.is_set() else 20)
            if self.api_server:
                self.api_server.should_exit = True
            await self.dispatch.close()
            self._keys_off()
            for task in list(self._tasks):
                task.cancel()
            await asyncio.gather(*self._tasks, return_exceptions=True)
            if self.view.tty:
                self.view.out.write(CLEAR)


async def amain(args):
    scribe = Scribe(args)
    await scribe.run()
    return scribe.failed


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--url", default="ws://127.0.0.1:8001/asr", help="the live server's WebSocket")
    ap.add_argument("--start-server", action="store_true",
                    help="start the live server (server/live.sh) if none answers, and stop it on quit")
    ap.add_argument("--preset", help="with --start-server: the live server's preset (server/live.sh: turbo, fast, max)")
    ap.add_argument("--notes", default=os.path.join(ROOT, "notes"), help="where sessions go")
    ap.add_argument("--notebook", help="the notebook's folder for named notes and the journal (actions.yaml: ~/notes)")
    ap.add_argument("--pause", type=float, default=3.0, help="seconds of pause that start a new paragraph")
    ap.add_argument("--idle", action="store_true", help="wait for Ctrl+Alt+F9 or POST /start instead of recording")
    ap.add_argument("--api-port", type=int, default=8765, help="the control API's port on 127.0.0.1; 0 turns it off")
    ap.add_argument("--actions", default=os.path.join(ROOT, "actions.yaml"),
                    help="the spoken commands; local.yaml beside it is read on top (this computer's folders)")
    ap.add_argument("--input", help="an audio file instead of the microphone, played at real-time pace; commands said "
                                    "in it are shown, not run")
    ap.add_argument("--file-commands", choices=("none", "notebook"), default="none",
                    help="with --input: what commands said in the file may do. none: nothing (the default); "
                         "notebook: write notes, and nothing else, into the folder --notebook names")
    ap.add_argument("--no-intents", action="store_true",
                    help="match commands by actions.yaml's phrases only, not by meaning (intents.yaml)")
    ap.add_argument("--no-spotter", action="store_true",
                    help="don't listen for the wake word in the audio (s2t/spotter.py): the transcript alone has it")
    ap.add_argument("--finish-timeout", type=float, default=60.0,
                    help="seconds to wait for the server's last words after a note stops")
    args = ap.parse_args()
    if not os.path.isfile(args.actions):
        sys.exit(f"scribe: there is no {args.actions} (the spoken commands; --actions points elsewhere)")
    if args.input and not os.path.isfile(args.input):
        sys.exit(f"scribe: there is no audio file {args.input}")
    if args.file_commands != "none" and not (args.input and args.notebook):
        sys.exit("scribe: --file-commands notebook is for --input FILE, and needs --notebook DIR: a file's commands "
                 "write notes only into a folder named for that run")
    config.offline()
    if not args.input:  # a file for the microphone is a test or a replay: not use worth counting (s2t/usage.py)
        usage.start()
    failed = asyncio.run(amain(args))
    if failed:
        sys.exit(f"scribe: {failed}")


if __name__ == "__main__":
    main()
