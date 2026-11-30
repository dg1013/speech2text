"""The tracker by voice: a web app on this computer (its folder in local.yaml) that keeps companies, their
applications, and the tasks and messages about them. This repo has its basic commands:

    "computer, tracker task: send Frostline the contract by Friday"   a task, linked to Frostline's application
    "computer, log call with Frostline: they want a second meeting"    a message on Frostline's application
    "computer, open the tracker"                                       its page brought forward from a browser that
                                                                       has it open, else opened in the browser
    "computer, open the board in the tracker"                          one of its own pages (SECTIONS), likewise
    "computer, open Frostline in the tracker"                          Frostline's application (or its company page)

The author's computer has more of them, from a folder of local commands, which gives this client more calls and its
tables (CHANNELS, KINDS, SECTIONS, TRACKER) more words (s2t/local_tools.py).

A company is recognised by its name in the tracker, whole words, though capitals, spaces, hyphens, "&" for "and",
number words for digits and a suffix such as Inc. may differ (find_company).

The tracker answers on 127.0.0.1:8000, its own default; requests from this computer need no sign-in, and, as for
the http action, no other computer is allowed. start() runs `make serve` in its folder through a login shell
(which has uv and npm on its path), building the website first; the tracker keeps running when the scribe quits.
Its log goes to ~/.cache/s2t/tracker.log. Every request carries the header X-S2T, by which the tracker can count the
scribe's requests apart from the browser's.

Its pages are titled "<page> · <its name>" (APP_NAME, unless local.yaml names it: "Board · Tracker", "Data Analyst
at Frostline · Tracker"), so one already open in a browser is found by its title and brought forward (s2t/pages.py).
A page opens at the first address in `website` that answers (website()): while `make dev` runs, its own website
(Vite, up to date with the code; the tracker's built copy may be older), else the tracker's.
"""
import asyncio
import difflib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from s2t import launch
from s2t.sinks.http import local_url

LOGS = os.path.expanduser("~/.cache/s2t")
LOG = os.path.join(LOGS, "tracker.log")
NAME = "the tracker"
GUESS = "a few minutes when the website has to be built first"
CHANNELS = {"call": "phone", "phone call": "phone", "email": "email", "message": "other", "text": "text",
            "text message": "text"}  # your own commands' package may add more (s2t/local_tools.py)
SUFFIXES = {"inc", "incorporated", "llc", "ltd", "limited", "corp", "corporation", "co", "company", "gmbh", "plc",
            "ag", "sa", "bv", "pty", "lp", "llp"}  # may be left out when saying a company's name
LEADING = re.compile(r"[\W_]*(?:(?:the|my|our)\b[\W_]*)?", re.I)
NUMBERS = {w: str(i) for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve "
                                           "thirteen fourteen fifteen sixteen seventeen eighteen nineteen twenty".split())}
APP_NAME = "Tracker"  # each page's title ends with it ("Board · Tracker"); local.yaml may name another
DEV_SITE = "http://localhost:5173"  # `make dev`'s website, as the tracker's README gives it
SECTIONS = [  # (its title before " · " and the app's name, its address, the words that name it); your own
    # commands' package may give it more of the tracker's pages (s2t/local_tools.py)
    ("Dashboard", "/", r"dashboard|home(?: ?page)?|main page|start page|front page|overview|tasks?(?: list)?|"
                       r"to[- ]?dos?|follow[- ]?ups?|reminders?|this week"),
    ("Board", "/board", r"(?:kanban )?board|kanban|pipeline"),
    ("Applications", "/applications", r"applications(?: list| table)?|(?:applications? )?table"),
    ("Companies", "/companies", r"companies|company list"),
    ("Analytics", "/analytics", r"analytics|stats|statistics|insights|charts|funnel|numbers"),
    ("Settings", "/settings", r"settings|preferences"),
]
TRACKER = r"\btrack(?:er|ing)(?:'s)?\b"  # "the tracker('s)", "tracking": not a page's name; your own commands'
# package may widen it (s2t/local_tools.py)
NOISE = (r"\b(?:the|my|a|an|in|on|of|for|to|at|from|with|and|me|page|pages|tab|view|section|screen|website|site|web|app|"
         r"application|window|server|program|please)\b")


def generic():
    """The tracker's name and the words around a page's name ("the", "page", "in"), as one pattern."""
    return re.compile(f"{TRACKER}|{NOISE}", re.I)


def squash(text):
    """The text's words run together in lower case, "&" as "and" and "one" as "1" (Whisper writes either way); and
    for each place in that where a word starts or ends, where that is in the text."""
    flat, starts, ends = "", {}, {}
    for m in re.finditer(r"[^\W_]+|&", text):
        word = m.group().lower()
        starts[len(flat)] = m.start()
        flat += "and" if word == "&" else NUMBERS.get(word, word)
        ends[len(flat)] = m.end()
    return flat, starts, ends


def names(name):
    """A company's name squashed, in full and without a suffix such as Inc."""
    words = re.findall(r"[^\W_]+|&", name)
    short = words[:-1] if len(words) > 1 and words[-1].lower() in SUFFIXES else words
    return {squash(" ".join(words))[0], squash(" ".join(short))[0]} - {""}


def find_company(text, companies, at_start=False):
    """(the company named in the text, where its name starts and ends there), the longest name winning;
    (None, 0, 0) if none. Spaces, hyphens and capitals don't matter, so Whisper's "Frost line" finds Frostline,
    but whole words do: it isn't found inside "Frostlines". at_start: the name opens the text, perhaps after
    "the", "my" or "our"."""
    flat, starts, ends = squash(text)
    opening = LEADING.match(text).end()
    best = None  # (length of the name, company, where the name starts and ends in the text)
    for company in companies:
        for name in names(company["name"]):
            for m in re.finditer(f"(?=({re.escape(name)}))", flat):  # overlapping too
                if m.start(1) not in starts or m.end(1) not in ends:
                    continue  # part of a longer word
                if at_start and re.search(r"[^\W_]", text[opening:starts[m.start(1)]]):
                    continue
                if best is None or len(name) > best[0]:
                    best = (len(name), company, starts[m.start(1)], ends[m.end(1)])
    return best[1:] if best else (None, 0, 0)


def titled(text, applications):
    """The applications whose title the text names, read as find_company reads names; where titles overlap
    ("Engineer", "ML Engineer"), those with the longest named."""
    spans = [(a, find_company(text, [{"name": a["title"]}])) for a in applications]
    named = [(a, end - start) for a, (found, start, end) in spans if found]
    longest = max((n for _, n in named), default=0)
    return [a for a, n in named if n == longest]


def section(words, anywhere=False):
    """(title, address) of the tracker's own page the words name ("the board", "my applications page"), or None.
    anywhere: the name may stand among other words ("show me my applications"), the longest found winning."""
    text = " ".join(re.sub(r"[^\w\s'-]+", " ", words.lower()).split())
    if not anywhere:
        text = " ".join(generic().sub(" ", text).split())
        return next(((title, path) for title, path, say in SECTIONS if re.fullmatch(say, text)), None)
    text = re.sub(TRACKER, " ", text)
    best = None  # (length of the words, title, address)
    for title, path, say in SECTIONS:
        for m in re.finditer(rf"\b(?:{say})\b", text):
            if best is None or len(m.group()) > best[0]:
                best = (len(m.group()), title, path)
    return best[1:] if best else None


# --- what spoken words name: a kind of message, the first named in the words, the longest where two begin
# together ---

KINDS = [  # (the tracker's kind of message, the words that name it); your own commands' package may add more
    ("thank_you", r"thank[\W_]*you"),
    ("follow_up", r"follow[\W_]*up"),
    ("scheduling", r"scheduling|reschedul(?:e|ing)"),
    ("question", r"question"),
]
NEAR = 0.8  # a spoken word this alike to a word of a task's or a tag's name (difflib's ratio) is that word misheard


def first(text, table):
    """(what the words name, (start, end) of the words) from a table of (name, pattern): the first named in the
    text, the longest where two begin together; (None, None) when none is."""
    best = None
    for name, pattern in table:
        m = re.search(rf"\b(?:{pattern})\b", text, re.I)
        if m and (best is None or m.start() < best[1][0] or (m.start() == best[1][0] and m.end() > best[1][1])):
            best = (name, m.span())
    return best or (None, None)


def kind_in(text):
    return first(text, KINDS)


def by_name(spoken, items):
    """The items (contacts, and the like) whose name the spoken words give, the nearest first: the same letters, or near
    enough (NEAR); a contact by first name too."""
    want = squash(spoken)[0]
    found = []
    for item in items:
        have = squash(item["name"])[0]
        head = squash(item["name"].split()[0])[0] if item["name"].split() else ""
        score = 1.0 if want and want in (have, head) else difflib.SequenceMatcher(None, want, have).ratio()
        if score >= NEAR:
            found.append((score, item))
    return [item for _, item in sorted(found, key=lambda s: -s[0])]


class Tracker:
    def __init__(self, conf):
        self.url = conf.get("url", "http://127.0.0.1:8000").rstrip("/")
        self.app_name = conf.get("app_name", APP_NAME)  # the end of its pages' titles
        self.dir = os.path.expanduser(conf["dir"]) if conf.get("dir") else None  # local.yaml's tracker: dir:
        self.start_command = conf.get("start", "make serve")
        sites = conf.get("website") or [DEV_SITE, self.url]
        self.sites = [sites] if isinstance(sites, str) else list(sites)
        self.browser = conf.get("browser")  # [program, arguments...] to open pages with, {url} the address; else the
        # default browser
        self.starting = False
        self._proc = None
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy

    def _request(self, method, path, body=None, params=None, missing_ok=False):
        """The tracker's answer; with missing_ok, None for one that isn't there (404) rather than an error."""
        url = f"{local_url(self.url)}/api/v1{path}" + ("?" + urllib.parse.urlencode(params, doseq=True) if params else "")
        data = json.dumps(body).encode() if body is not None else None
        headers = {"X-S2T": "1", **({"Content-Type": "application/json"} if data else {})}
        request = urllib.request.Request(url, data=data, method=method, headers=headers)
        try:
            with self._opener.open(request, timeout=20) as response:
                raw = response.read()
        except urllib.error.HTTPError as e:
            if e.code == 404 and missing_ok:
                return None
            raise RuntimeError(f"the tracker answered {e.code}: {e.read().decode(errors='replace')[:300]}") from None
        return json.loads(raw) if raw else None

    async def _call(self, method, path, body=None, params=None, missing_ok=False):
        return await asyncio.to_thread(self._request, method, path, body, params, missing_ok)

    async def up(self):
        local_url(self.url)  # a tracker off this computer is refused, not taken for one that isn't running
        try:
            return (await self._call("GET", "/health") or {}).get("status") == "ok"
        except (OSError, RuntimeError, ValueError):
            return False

    async def website(self):
        """The address to open its pages at: the first in `website` that answers, else the tracker's own."""
        for site in self.sites:
            if await asyncio.to_thread(self._answers, site):
                return site.rstrip("/")
        return self.url

    def _answers(self, site):
        try:
            with self._opener.open(local_url(site.rstrip("/") + "/"), timeout=2) as response:
                return response.status < 400
        except (OSError, ValueError):  # not running, or not on this computer (refused, like a tracker that isn't)
            return False

    async def start(self, note, timeout=900):
        """Run the start command in the tracker's folder and wait until it answers, with a progress line every few
        seconds (s2t/launch.py)."""
        if not self.dir:
            raise RuntimeError("the tracker's folder isn't set: give it as tracker: dir: in local.yaml")
        os.makedirs(LOGS, exist_ok=True)
        port = urllib.parse.urlsplit(self.url).port or 8000
        self.starting = True
        try:
            with open(LOG, "ab") as log:
                self._proc = await asyncio.create_subprocess_exec(
                    "bash", "-lc", self.start_command, cwd=self.dir, env={**os.environ, "JT_PORT": str(port)},
                    stdin=asyncio.subprocess.DEVNULL, stdout=log, stderr=log, start_new_session=True)
            note(f"starting the tracker ({self.start_command} in {self.dir}; log: ~/.cache/s2t/tracker.log); "
                 f"{launch.heads_up(NAME, guess=GUESS)}")
            await launch.watch(NAME, self.up, note, proc=self._proc, log=LOG, timeout=timeout, guess=GUESS)
        finally:
            self.starting = False

    async def _all(self, path, params=None):
        """Every row of a list, page by page (the tracker sends at most 500 at a time)."""
        rows, page = [], 1
        while True:
            got = await self._call("GET", path, params={**(params or {}), "page": page, "page_size": 500})
            rows += got["items"]
            if not got["items"] or len(rows) >= got["total"]:
                return rows
            page += 1

    async def companies(self):
        return await self._all("/companies")

    async def active_companies(self, most=9):
        """The companies with an application not archived, the most recently active first, at most `most`: what a
        command that needs a company and heard none offers to choose from."""
        got = await self._call("GET", "/applications", params={"sort": "-last_activity_at", "page": 1, "page_size": 100})
        found = {}
        for application in (got or {}).get("items", []):
            company = application.get("company") or {}
            if company.get("id") is not None:
                found.setdefault(company["id"], company)
            if len(found) >= most:
                break
        return list(found.values())

    async def all_applications(self, archived=False):
        """Every application not archived (with archived=True, every archived one), the most recently active first:
        what the spoken commands' slots are checked against (s2t/slots.py with_applications)."""
        return await self._all("/applications", {"sort": "-last_activity_at", **({"archived": "true"} if archived else {})})

    async def applications(self, company_id, archived=False):
        """The company's applications not archived (the tracker's default), the most recently active first; with
        archived=True, the archived ones instead."""
        return await self._all("/applications", {"company_id": company_id, "sort": "-last_activity_at",
                                                 **({"archived": "true"} if archived else {})})

    async def add_task(self, title, application_id=None, due_on=None):
        """due_on: a datetime.date, or None for no due date."""
        return await self._call("POST", "/tasks", {"title": title[:300], "application_id": application_id,
                                                   "due_on": due_on.isoformat() if due_on else None})

    async def log_message(self, application_id, direction, channel, notes, kind="other", subject=None, body=None,
                          occurred_at=None, contact_id=None):
        """occurred_at: an aware datetime, or None for now."""
        return await self._call("POST", f"/applications/{application_id}/communications",
                                {"direction": direction, "channel": channel, "kind": kind, "notes": notes or None,
                                 "subject": (subject or None) and subject[:300], "body": body or None,
                                 "occurred_at": occurred_at.isoformat() if occurred_at else None,
                                 "contact_id": contact_id})

    async def tasks(self):
        """Every task, open and done (a round's prep checklist aside)."""
        return await self._call("GET", "/tasks") or []

    async def communications(self, application_id):
        """The application's messages; none once the application is gone."""
        return await self._call("GET", f"/applications/{application_id}/communications", missing_ok=True) or []

    async def delete_task(self, task_id):
        return await self._call("DELETE", f"/tasks/{task_id}", missing_ok=True)

    async def delete_message(self, message_id):
        return await self._call("DELETE", f"/communications/{message_id}", missing_ok=True)

    async def contacts(self, company_id):
        return await self._call("GET", f"/companies/{company_id}/contacts") or []
