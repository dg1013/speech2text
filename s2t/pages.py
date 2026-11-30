"""Pages of the local web apps the scribe opens: the tracker's (s2t/sinks/tracker.py) and the notes page
(s2t/notes_app.py). Every page's title ends with its app's name ("Board · Tracker", "Shopping list · s2t notes"),
and a browser window shows its tab's title, so a page already open is found by that and brought forward with its tab
chosen (s2t/sinks/windows.py); failing that, the page opens in the browser and is brought forward once its title shows.
Of several windows that have it open, one of the browser you used last wins (its window used last), not a stray window
of another browser holding only that page.

    await Pages(windows, note).open(url, "Tracker", "tracker", titles=["Board · Tracker"])
"""
import asyncio
import re
import time

from s2t.sinks.windows import BROWSERS

APPEARS, POLL = 8.0, 0.5  # seconds: a page just opened in the browser, looked for every POLL until its title shows


def page_title(name, app):
    return f"{name} · {app}"


def page_name(title, app):
    """A page's own name in its window's or tab's title: "Board" in "Board · Tracker — Mozilla Firefox"."""
    return title.split(f" · {app}")[0]


def shows(title, wanted):
    """Whether a window's or tab's title shows the page titled `wanted`: the browser may add its name, or Chrome a
    tab's memory use, after it."""
    return title == wanted or title.startswith(wanted + " ")


def pick(pages, app, wanted=None):
    """The open page to bring forward, from Windows.pages(), in the order given: the first showing the first of the
    wanted titles that any shows; with none wanted, the first page of the app's at all. None when no page fits."""
    if wanted is None:
        return next((p for p in pages if re.search(rf" · {re.escape(app)}(?:\s|$)", p["title"])), None)
    return next((p for title in wanted for p in pages if shows(p["title"], title)), None)


class Pages:
    def __init__(self, windows, note):
        self.windows, self.note = windows, note

    async def open(self, url, app, label, titles=None, reuse=True, what=None, program=None, showing=None):
        """Bring forward a page of the app's showing one of `titles` (None: any of its pages), else open `url` (with
        `program`, s2t/sinks/windows.py: browse) and bring that forward once its title shows. label starts the status
        lines ("tracker: ..."); what names the page in them; showing, for a page the app itself turns to the one
        asked for, says what it shows then. True if a page already open was used."""
        what = what or f"the {label}"
        if reuse and (page := await self.find(app, label, titles)) and await self.bring(page, app, label, showing=showing):
            return True
        before = {(p["handle"], p["title"]) for p in await self._windows(app)}
        try:
            await self.windows.browse(url, program)
        except Exception as e:  # noqa: BLE001  no powershell.exe, or no such program
            self.note(f"{label}: couldn't open the browser ({e}); {what} is at {url}")
            return False
        self.note(f"{label}: opening {what} in the browser: {url}")
        if (page := await self._appearing(app, titles, before)):
            await self.bring(page, app, label, fresh=True)
        return False

    async def find(self, app, label, titles=None):
        """Where a browser has the page open already, or None: in the browser used last if it has the page open
        (else in the others), its window used last of those that have it; there, the tab it shows if that is the
        page, else its tab with the page. When the browser window in front of the others shows the page, that is
        taken at once; otherwise the browsers' tabs are looked through (a second or two)."""
        try:
            browsers = await self.windows.browser_windows()
            if browsers and pick(browsers[:1], app, titles):
                return browsers[0]
            self.note(f"{label}: looking through the browsers' tabs for it")
            found = await self.windows.pages(app, tabs=True)
            yours = browsers[0]["process"] if browsers else None  # the browser used last
            return pick(sorted(found, key=lambda p: (p["process"] != yours, p["rank"], not p["active"])), app, titles)
        except Exception as e:  # noqa: BLE001  no powershell.exe: the page opens anew
            self.note(f"{label}: couldn't look for it among the open pages ({e})")
            return None

    async def bring(self, page, app, label, fresh=False, showing=None):
        """Bring a page from Windows.pages() to the front and say how that went; False if it couldn't be shown (its
        tab closed meanwhile)."""
        try:
            front = await self.windows.show(page)
        except Exception as e:  # noqa: BLE001
            self.note(f"{label}: couldn't switch to it ({e})")
            return False
        name = showing or f'"{page_name(page["title"], app)}"'
        browser = BROWSERS.get(page["process"], page["process"])
        said = f'{label}: {name} {"opened" if fresh else "was open"} in {browser}'
        self.note(f"{said} and is in front now" if front else
                  f"{said}, but Windows kept it behind the window in front: its taskbar button is flashing")
        return True

    async def _windows(self, app):
        try:
            return await self.windows.pages(app)
        except Exception:  # noqa: BLE001
            return []

    async def _appearing(self, app, titles, before):
        """The window of a page just opened, once its title shows the page (which that window didn't show before),
        or None after APPEARS seconds."""
        deadline = time.monotonic() + APPEARS
        while time.monotonic() < deadline:
            await asyncio.sleep(POLL)
            found = pick([p for p in await self._windows(app) if (p["handle"], p["title"]) not in before], app, titles)
            if found:
                return found
        return None
