"""Your notes in a browser: the notebook's named notes and journal pages (s2t/sinks/notebook.py), each recording's
note (notes/<date>/<time>/note.md, s2t/notes.py) and, when notebook: transcripts: names a folder, the transcripts of
audio files in it (<name>.md, there or one folder down), on a page served on this computer only (127.0.0.1).

    python -m s2t.notes_app          its page in the browser, brought forward if it is open already; when its server
                                     isn't running, it is served from here (until it stops by itself)
    python -m s2t.notes_app serve    only serve it, here
    python -m s2t.notes_app stop

"Computer, open my notes" opens it from the scribe ("open the shopping list note", "open the journal" and "show this
note" turn it to that note), and the Desktop shortcut "s2t notes" from Windows (scripts/install_notes.sh). The page
lists the notes, newest first, shows the one chosen, searches them all, and follows them as they are written: a
recording's note grows on screen while you speak.

It only reads: no request writes a note or starts a program. A request naming another host is refused, so a web page
elsewhere can't reach it under a name that leads here, so is one from another page (its Origin), and a POST needs the
X-S2T header, which a page elsewhere can't send without asking first (s2t/guard.py, as for the scribe's control
API). Asked to show a note (POST /api/show, as the scribe does), the pages open turn to it.
It stops by itself once nothing has asked it anything for STOP_AFTER seconds.
"""
import argparse
import asyncio
import hashlib
import html
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

import yaml

from s2t import guard, launch
from s2t.config import with_local
from s2t.sinks.http import local_opener

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
WEB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")  # the page: notes.html, .css, .js
APP = "s2t notes"  # the end of each page's title, by which s2t/pages.py finds an open page
NAME = "the notes page"  # in s2t/launch.py's progress lines
GUESS = "a second or two"
PORT = 8003
STOP_AFTER = 30 * 60.0  # seconds without a request before the server stops
LOGS = os.path.expanduser("~/.cache/s2t")
LOG = os.path.join(LOGS, "notes_app.log")
KINDS = ("notebook", "journal", "recording", "transcript")  # as the page lists them
DAY = re.compile(r"\d{4}-\d\d-\d\d")
SESSION = re.compile(r"\d{6}(?:-\d+)?")  # a recording's folder in its day's: HHMMSS, -2 for a second in that second
TIMES = re.compile(r"^\s*(?:- \d\d:\d\d |\*\*[\d:.]+\*\*\s*)")  # the times entries start with
MARKUP = re.compile(r"\*\*|__|`+|(?:^|(?<=\s))(?:#{1,6}|-)(?= )")  # bold, code, headings, list items: not in a snippet
HEADERS = {  # nothing from anywhere but this page's own server; nothing kept in a cache
    "Content-Security-Policy": "default-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer", "Cache-Control": "no-store"}


def markdown():
    from markdown_it import MarkdownIt
    return MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])  # html in a note shows as text


def relative(id_, depth):
    """Whether an id is a path of at most `depth` names below its folder: none empty, none starting with a dot."""
    parts = id_.split("/")
    return 0 < len(parts) <= depth and all(p and not p.startswith(".") and "\\" not in p and "\0" not in p for p in parts)


def inside(path, base):
    """Whether a file, its links followed, is in the folder (its links followed too): a note that is a link to a file
    elsewhere, or lies in a linked folder that leads elsewhere, isn't the folder's, and isn't listed, searched or
    read."""
    return os.path.realpath(path).startswith(os.path.realpath(base) + os.sep)


def mark(text, words):
    """The text, escaped for HTML, with each of the words in it marked."""
    if not words:
        return html.escape(text)
    pattern = re.compile("|".join(re.escape(w) for w in sorted(words, key=len, reverse=True)), re.I)
    out, last = [], 0
    for m in pattern.finditer(text):
        out += [html.escape(text[last:m.start()]), f"<mark>{html.escape(m.group())}</mark>"]
        last = m.end()
    return "".join(out + [html.escape(text[last:])])


class Store:
    """The notes on disk, looked at afresh on every request; what is read from a file is kept until it changes."""

    def __init__(self, folder, recordings, transcripts=None):
        self.folder = os.path.expanduser(folder)  # the notebook's named notes, and journal/
        self.journal = os.path.join(self.folder, "journal")
        self.recordings = os.path.expanduser(recordings)  # the scribe's <date>/<time>/note.md
        self.offline = os.path.expanduser(transcripts) if transcripts else None  # <name>.md, there or one folder down
        self._read = {}  # path -> ((mtime, size), its text)
        self._md = markdown()

    def _notes(self):
        """(kind, id, path) of every note in its folder (inside): the same notes path() finds."""
        for kind, id_, path, base in self._found():
            if inside(path, base):
                yield kind, id_, path

    def _found(self):
        """(kind, id, path, the folder it must be in) of every file that looks like a note."""
        for path in self._files(self.folder):
            yield "notebook", os.path.basename(path)[:-3], path, self.folder
        for path in self._files(self.journal):
            if DAY.fullmatch(os.path.basename(path)[:-3]):
                yield "journal", os.path.basename(path)[:-3], path, self.folder  # journal/ is the notebook's
        for day in self._dirs(self.recordings):
            if DAY.fullmatch(day):
                for session in self._dirs(os.path.join(self.recordings, day)):
                    note = os.path.join(self.recordings, day, session, "note.md")
                    if SESSION.fullmatch(session) and os.path.isfile(note):
                        yield "recording", f"{day}/{session}", note, self.recordings
        if not self.offline:  # no folder of transcripts is set
            return
        for path in self._files(self.offline):
            yield "transcript", os.path.basename(path)[:-3], path, self.offline
        for sub in self._dirs(self.offline):
            for path in self._files(os.path.join(self.offline, sub)):
                yield "transcript", f"{sub}/{os.path.basename(path)[:-3]}", path, self.offline

    @staticmethod
    def _files(folder):
        try:
            return sorted(e.path for e in os.scandir(folder)
                          if e.is_file() and e.name.endswith(".md") and not e.name.startswith("."))
        except OSError:
            return []

    @staticmethod
    def _dirs(folder):
        try:
            return sorted(e.name for e in os.scandir(folder) if e.is_dir() and not e.name.startswith("."))
        except OSError:
            return []

    def path(self, kind, id_):
        """The file of the note of this kind and id; None if there is none, or the id would lead out of its folder."""
        if not isinstance(id_, str) or not id_:
            return None
        if kind == "notebook" and relative(id_, 1):
            base, path = self.folder, os.path.join(self.folder, id_ + ".md")
        elif kind == "journal" and DAY.fullmatch(id_):
            base, path = self.folder, os.path.join(self.journal, id_ + ".md")  # journal/ is the notebook's
        elif kind == "recording" and re.fullmatch(rf"{DAY.pattern}/{SESSION.pattern}", id_):
            base, path = self.recordings, os.path.join(self.recordings, id_, "note.md")
        elif kind == "transcript" and self.offline and relative(id_, 2):
            base, path = self.offline, os.path.join(self.offline, id_ + ".md")
        else:
            return None
        return path if inside(path, base) and os.path.isfile(path) else None

    def text(self, path):
        stat = os.stat(path)
        kept = self._read.get(path)
        if kept and kept[0] == (stat.st_mtime_ns, stat.st_size):
            return kept[1]
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
        self._read[path] = ((stat.st_mtime_ns, stat.st_size), text)
        return text

    def _item(self, kind, id_, path):
        text = self.text(path)
        lines = text.splitlines()
        if lines and lines[0].startswith("# "):
            title = lines[0][2:].strip()
        else:
            title = os.path.basename(id_).replace("-", " ").strip()
            title = title[:1].upper() + title[1:]
        body = [line for line in lines[1:] if line.strip() and not line.startswith("#")
                and not line.startswith("Languages: ")]
        preview = " ".join(TIMES.sub("", body[-1] if kind in ("notebook", "journal") and body else
                                     body[0] if body else "").split())  # a note's latest entry, else its opening
        return {"kind": kind, "id": id_, "title": title, "changed": os.stat(path).st_mtime,
                "words": len(" ".join(body).split()), "preview": preview[:160]}

    def _items(self):
        """(item, its text) for every note, those removed meanwhile left out."""
        for kind, id_, path in self._notes():
            try:
                yield self._item(kind, id_, path), self.text(path)
            except OSError:
                continue

    def items(self):
        """Every note, as the page lists them: notebook, journal, recordings, transcripts, each newest first."""
        return sorted((item for item, _ in self._items()), key=lambda i: (KINDS.index(i["kind"]), -i["changed"]))

    def read(self, kind, id_):
        """One note: as listed, with its text and the text as HTML; None if there is no such note."""
        path = self.path(kind, id_)
        if path is None:
            return None
        text = self.text(path)
        home = os.path.expanduser("~")
        where = "~" + path[len(home):] if path.startswith(home + os.sep) else path
        return {**self._item(kind, id_, path), "text": text, "html": self._md.render(text), "path": where}

    def search(self, query, limit=50):
        """The notes holding every word of the query (or with them in the title): as listed, with how often the
        words come and a snippet around the first."""
        words = [w for w in query.lower().split() if w]
        if not words:
            return []
        found = []
        for item, text in self._items():
            low = text.lower()
            if not all(w in low or w in item["title"].lower() for w in words):
                continue
            at = min((low.find(w) for w in words if w in low), default=-1)
            start = max(0, at - 60)
            snippet = " ".join(MARKUP.sub("", text[start:start + 200]).split()) if at >= 0 else item["preview"]
            found.append({**item, "count": sum(low.count(w) for w in words),
                          "snippet": ("…" if start else "") + mark(snippet, words)})
        return sorted(found, key=lambda i: (-i["count"], -i["changed"]))[:limit]

    def version(self):
        """What changes whenever a note is added, changed or removed."""
        h = hashlib.blake2b(digest_size=8)
        for kind, id_, path in self._notes():
            try:
                stat = os.stat(path)
            except OSError:
                continue
            h.update(f"{kind}\0{id_}\0{stat.st_mtime_ns}\0{stat.st_size}\n".encode())
        return h.hexdigest()

    def folders(self):
        """Where each kind of note is; a kind without a folder (transcripts, unless one is set) is left out, and so it
        is on the page."""
        home = os.path.expanduser("~")
        tilde = lambda p: "~" + p[len(home):] if p.startswith(home + os.sep) else p  # noqa: E731
        kinds = {"notebook": self.folder, "journal": self.journal, "recording": self.recordings, "transcript": self.offline}
        return {kind: tilde(folder) for kind, folder in kinds.items() if folder}


class State:
    """What the server keeps between requests."""

    def __init__(self, port):
        self.port = port
        self.hosts = guard.hosts(port)  # the names it answers to
        self.seen = time.monotonic()  # the last request
        self.show = {"seq": 0, "kind": None, "id": None}  # the note the open pages are to turn to
        self.server = None


def build(store, state):
    from fastapi import FastAPI, HTTPException, Request
    from fastapi.responses import FileResponse, PlainTextResponse

    app = FastAPI(title=APP, docs_url=None, redoc_url=None, openapi_url=None)

    @app.middleware("http")
    async def checked(request, call_next):
        if guard.refused(request.headers, state.port):
            return PlainTextResponse("This server answers its own pages only.", status_code=403, headers=HEADERS)
        state.seen = time.monotonic()
        response = await call_next(request)
        response.headers.update(HEADERS)
        return response

    def page(name, media):
        return FileResponse(os.path.join(WEB, name), media_type=media)

    @app.get("/")
    async def index():
        return page("notes.html", "text/html; charset=utf-8")

    @app.get("/notes.js")
    async def script():
        return page("notes.js", "text/javascript; charset=utf-8")

    @app.get("/notes.css")
    async def style():
        return page("notes.css", "text/css; charset=utf-8")

    @app.get("/api/state")
    async def get_state():
        return {"version": await asyncio.to_thread(store.version), "show": state.show}

    @app.get("/api/notes")
    async def notes():
        items = await asyncio.to_thread(store.items)
        return {"items": items, "version": await asyncio.to_thread(store.version), "folders": store.folders()}

    @app.get("/api/note")
    async def note(kind: str, id: str):  # noqa: A002  the page's own name for it
        found = await asyncio.to_thread(store.read, kind, id)
        if found is None:
            raise HTTPException(404, "no such note")
        return found

    @app.get("/api/search")
    async def search(q: str = ""):
        return {"query": q, "results": await asyncio.to_thread(store.search, q)}

    def ours(request):
        if guard.refused(request.headers, state.port, changes=True):
            raise HTTPException(403, "only the scribe asks this")

    @app.post("/api/show")
    async def show(request: Request):
        ours(request)
        body = await request.json()
        if store.path(body.get("kind"), body.get("id")) is None:
            raise HTTPException(404, "no such note")
        state.show = {"seq": state.show["seq"] + 1, "kind": body["kind"], "id": body["id"]}
        return state.show

    @app.post("/api/stop")
    async def stop(request: Request):
        ours(request)
        if state.server:
            state.server.should_exit = True
        return {"stopping": True}

    return app


async def serve(store, port=PORT, stop_after=STOP_AFTER, when_up=None):
    """Serve the notes page on 127.0.0.1:port until stopped, or until nothing has asked it anything for stop_after
    seconds; when_up() runs once it answers."""
    import uvicorn
    from s2t.api import listen
    sock = listen(port)
    if sock is None:
        raise RuntimeError(f"port {port} on 127.0.0.1 is taken")
    state = State(port)
    server = uvicorn.Server(uvicorn.Config(build(store, state), log_level="warning", access_log=False, lifespan="off"))
    state.server = server

    async def idle():
        while not server.should_exit:
            await asyncio.sleep(min(15.0, stop_after))
            if time.monotonic() - state.seen > stop_after:
                print(f"nothing asked for {stop_after:g}s, so stopping", file=sys.stderr, flush=True)
                server.should_exit = True

    async def started():
        while not server.started:
            await asyncio.sleep(0.05)
        await when_up()

    tasks = [asyncio.create_task(idle())] + ([asyncio.create_task(started())] if when_up else [])
    try:
        await server.serve(sockets=[sock])
    finally:
        for task in tasks:
            task.cancel()


class NotesApp:
    """The notes page as the scribe and the Desktop shortcut use it: whether its server is running, starting it apart,
    the address of a note, and asking the pages open to turn to one."""

    def __init__(self, conf, recordings=None):
        self.port = int(conf.get("port") or PORT)
        self.folder = conf.get("folder") or "~/notes"
        self.recordings = recordings or os.path.join(ROOT, "notes")
        self.transcripts = conf.get("transcripts") or ""  # a folder of transcripts to list too; "": none
        self.browser = conf.get("browser")  # [program, arguments...] to open it with, {url} the address; else the
        # default browser
        self.url = f"http://localhost:{self.port}"  # as the browser on Windows reaches it
        self.starting = False
        self._opener = local_opener()  # never through a proxy

    def address(self, kind=None, id_=None):
        """The page's address: all the notes, or one note's."""
        return f"{self.url}/" + (f"#/{kind}/{urllib.parse.quote(id_, safe='/')}" if kind else "")

    def request(self, method, path, body=None, timeout=3.0):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method,
                                         data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json", "X-S2T": "1"})
        with self._opener.open(request, timeout=timeout) as response:
            return json.loads(response.read() or b"null")

    async def up(self):
        try:
            return "version" in (await asyncio.to_thread(self.request, "GET", "/api/state") or {})
        except (OSError, ValueError, TypeError):
            return False

    async def start(self, note, timeout=60):
        """Run its server apart from the scribe (python -m s2t.notes_app serve; it stops by itself when unused), and
        wait until it answers."""
        os.makedirs(LOGS, exist_ok=True)
        self.starting = True
        try:
            with open(LOG, "ab") as log:
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", "s2t.notes_app", "serve", "--port", str(self.port), "--folder", self.folder,
                    "--recordings", self.recordings, "--transcripts", self.transcripts, cwd=ROOT,
                    stdin=asyncio.subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
            note(f"notes: starting the notes page on {self.url} (log: ~/.cache/s2t/notes_app.log); "
                 f"{launch.heads_up(NAME, guess=GUESS)}")
            await launch.watch(NAME, self.up, note, proc=proc, log=LOG, timeout=timeout, guess=GUESS)
        finally:
            self.starting = False

    async def show(self, kind, id_):
        """Have the pages open turn to this note."""
        await asyncio.to_thread(self.request, "POST", "/api/show", {"kind": kind, "id": id_})


def settings(actions):
    """actions.yaml's notebook: settings, with local.yaml's read on top (s2t/config.py)."""
    try:
        with open(actions, encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
    except OSError:
        return {}
    return dict(with_local(config, actions).get("notebook") or {})


async def open_here(app, store, stop_after=STOP_AFTER, note=None):
    """The notes page in the browser, brought forward if it is open already; served from here if its server isn't
    running."""
    note = note or (lambda text: print(f"-- {text}", flush=True))

    async def bring():
        from s2t.pages import Pages
        from s2t.sinks.windows import Windows
        windows = Windows()
        try:
            await Pages(windows, note).open(app.address(), APP, "notes", what="your notes", program=app.browser)
        finally:
            await windows.close()

    if await app.up():
        await bring()
    else:
        note(f"notes: serving the notes page on {app.url} from here; it stops after {stop_after / 60:.0f} min unused")
        await serve(store, app.port, stop_after, when_up=bring)


def main(argv=None):
    ap = argparse.ArgumentParser(description="your notes in a browser, served on 127.0.0.1 only")
    ap.add_argument("cmd", nargs="?", choices=("open", "serve", "stop"), default="open",
                    help="open (the default): bring its page forward or open it, serving it from here if need be")
    ap.add_argument("--actions", default=os.path.join(ROOT, "actions.yaml"), help="where notebook: settings are read")
    ap.add_argument("--port", type=int, help=f"its port on 127.0.0.1 (notebook: port:, else {PORT})")
    ap.add_argument("--folder", help="the notebook's folder (notebook: folder:, else ~/notes)")
    ap.add_argument("--recordings", default=os.path.join(ROOT, "notes"), help="the scribe's notes folder (--notes)")
    ap.add_argument("--transcripts", help="a folder of transcripts to list too (notebook: transcripts:, else none)")
    ap.add_argument("--stop-after", type=float, default=STOP_AFTER, help="seconds unused before it stops")
    args = ap.parse_args(argv)
    conf = settings(args.actions)
    given = (("port", args.port), ("folder", args.folder), ("transcripts", args.transcripts))
    conf.update({k: v for k, v in given if v})
    app = NotesApp(conf, args.recordings)
    store = Store(app.folder, app.recordings, app.transcripts)
    if args.cmd == "serve":
        asyncio.run(serve(store, app.port, args.stop_after))
    elif args.cmd == "stop":
        try:
            app.request("POST", "/api/stop")
            print(f"the notes page on {app.url} is stopping")
        except (OSError, ValueError):
            print(f"no notes page answers on {app.url}")
    else:
        asyncio.run(open_here(app, store, args.stop_after))


if __name__ == "__main__":
    main()
