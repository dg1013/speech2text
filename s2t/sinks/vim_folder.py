"""Clipboard text into vim, kept to one folder ("computer, edit the clipboard"): the text goes into a new file in the
folder (actions.yaml's vim: folder:, ~/vimbot-edits unless set), and a new Windows Terminal window opens vim on it
as a vim server of its own, so vimBot's commands go to that vim while it is open, the newest one if there are
several. The window goes beside the scribe's own window when there is room on its screen (beside(); the scribe
finds its window by its title), not over it. That vim opens, reads and writes nothing outside the folder
(scripts/vim_folder.vim, restricted mode), and check() refuses vimBot commands that would get around that by other
means before they reach it.

Each save keeps a numbered copy beside the file (name.1.txt, name.2.txt, ...; name.0.txt is the text as it came)
and puts the saved text on the Windows clipboard, so Win+V history holds the original, vimBot's commands and every
saved version. When the window closes, the scribe opens Win+V history to pick one.
"""
import asyncio
import os
import re
import shutil
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LAUNCH = os.path.join(ROOT, "scripts", "vim_folder.sh")
POLL = 1.0  # seconds between looks at the file and at the vim servers running

# Ex commands that reach files, or the folder guard itself, in ways its autocommands don't see. The shell, Python
# and :terminal are out already in restricted mode; they're here too.
COMMANDS = (r"redi(?:r)?|mks(?:ession)?|mkvie(?:w)?|mkv(?:imrc)?|wv(?:iminfo)?|rv(?:iminfo)?|so(?:urce)?"
            r"|ru(?:ntime)?|au(?:tocmd)?|aug(?:roup)?|com(?:mand)?|exe(?:cute)?|cal(?:l)?|let|unl(?:et)?"
            r"|py(?:thon)?3?|pyx|pythonx|py3do|pydo|lua|luado|luafile|pe(?:rl)?|perldo|rub(?:y)?|rubydo|tc(?:l)?"
            r"|tcldo|mz(?:scheme)?|sh(?:ell)?|te(?:rminal)?|st(?:op)?|sus(?:pend)?")
SET = r"se(?:t)?|setl(?:ocal)?|setg(?:lobal)?"
OPTIONS = re.compile(r"\b(?:backup|bk|backupdir|bdir|backupext|bex|writebackup|wb|directory|dir|undodir|udir"
                     r"|undofile|udf|viewdir|vdir|viminfo|vi|viminfofile|vif|swapfile|swf|shell|sh|patchmode|pm"
                     r"|exrc|ex|secure|modeline|ml|runtimepath|rtp|packpath|pp|verbosefile|vfile)\b")
FUNCTIONS = re.compile(r"\b(?:writefile|readfile|readblob|delete|rename|mkdir|system|systemlist|libcall|libcallnr"
                       r"|job_start|term_start|ch_open|feedkeys|execute|glob|globpath|readdir|readdirex|setfperm"
                       r"|chdir|filecopy)\s*\(")
RANGE = r"[\s\d.$%,;+\-]*(?:'[a-zA-Z<>\[\]][\s\d.$%,;+\-]*)*"  # a range in front of a command
# where a command can begin: the start, after "|" or ":", or after the pattern of a :global (tried first)
STARTS = re.compile(r"(?:^|[|:])" + RANGE + r"(?:g(?:lobal)?!?|v(?:global)?)\s*([^\w\s])(?:\\.|(?!\1).)*\1|^|\||:")


def check(command):
    """Why this vimBot command must not run in a folder-kept vim, or None if it may."""
    for start in STARTS.finditer(command):
        rest = command[start.end():]
        if re.match(RANGE + r"(?:r(?:ead)?\s*|w(?:rite)?\s*)?!", rest):
            return "it runs a shell command"
        m = re.match(RANGE + r"(" + COMMANDS + r")\b", rest)
        if m:
            return f"it uses :{m[1]}, which reaches past the folder"
        m = re.match(RANGE + r"(?:" + SET + r")\b(.*)", rest)
        if m and OPTIONS.search(m[1].split("|")[0]):
            return "it changes where vim keeps its backup, swap or other files"
    if re.search(r'\\=|"=|<c-r>=', command, re.I) and FUNCTIONS.search(command):
        return "it calls a function that reaches files or programs"
    return None


def beside(window, work, cols, rows, gap=8):
    """Where a new terminal window goes next to the scribe's, on the same screen, rather than over it: (x, y,
    columns, rows). To the right of the scribe's window when there is room for 60 columns, else below it when
    there is room for 15 rows, else to its left; None when it would overlap anyway. `window` and `work` (the
    screen's work area) are (left, top, right, bottom) in pixels; cols and rows are the scribe's terminal size,
    which give the size of a cell."""
    left, top, right, bottom = window
    work_left, _, work_right, work_bottom = work
    cell_w = max(5.0, (right - left) / max(cols, 20))
    cell_h = max(10.0, (bottom - top) / max(rows, 10))
    room = work_right - right - gap
    if room >= 60 * cell_w:
        return right + gap, top, int(min(120, room // cell_w)), rows
    room = work_bottom - bottom - gap
    if room >= 15 * cell_h:
        return left, bottom + gap, cols, int(min(45, room // cell_h))
    room = left - work_left - gap
    if room >= 60 * cell_w:
        columns = int(min(120, room // cell_w))
        return left - gap - int(columns * cell_w), top, columns, rows
    return None


def terminal(script, args, title, spot=None):
    """The Windows command that opens a terminal window of its own running a script of this WSL with these
    arguments: Windows Terminal, placed at `spot` (x, y, columns, rows) when given, or else the default console."""
    distro = os.environ.get("WSL_DISTRO_NAME", "")
    inner = ["wsl.exe", *(["-d", distro] if distro else []), "-e", script, *args]
    wt = shutil.which("wt.exe")
    if not wt:
        return ["cmd.exe", "/c", "start", title, *inner]
    where = ["--pos", f"{spot[0]},{spot[1]}", "--size", f"{spot[2]},{spot[3]}"] if spot else []
    return [wt, "-w", "new", *where, "new-tab", "--title", title, *[a.replace(";", r"\;") for a in inner]]  # ";": another tab


async def open_window(command_at, spot, note, what):
    """Open the window command_at(spot) makes; if the terminal won't take that place, wherever Windows puts it."""
    if await run_windows(command_at(spot)) and spot:
        note(f"{what}: the terminal didn't take the window's position, so it opens where Windows puts it")
        await run_windows(command_at(None))


async def run_windows(command):
    """Run the Windows command that opens a window; its exit status (0 when the terminal took it)."""
    proc = await asyncio.create_subprocess_exec(*command, stdin=asyncio.subprocess.DEVNULL,
                                                stdout=asyncio.subprocess.DEVNULL,
                                                stderr=asyncio.subprocess.DEVNULL, cwd="/")
    return await proc.wait()


def launch_command(folder, path, server, title, spot=None):
    """The Windows command that opens vim on the file in a terminal window of its own (terminal())."""
    return terminal(LAUNCH, [folder, path, server], title, spot)


class Edit:
    """One clipboard edit: its file, the vim server editing it, and what has been saved so far."""

    def __init__(self, path, server, original):
        self.path, self.server = path, server
        self.stem = os.path.splitext(path)[0]
        self.crlf = "\r\n" in original
        self.ends_with_newline = original.endswith(("\n", "\r"))
        self.last = original.replace("\r\n", "\n")
        self.saves = 0
        self.commands = 0  # vimBot commands put on its command line

    def as_copied(self, text):
        """The saved text as it goes onto the clipboard: Windows line ends if the clipboard had them, and without
        the final line end vim adds when the original had none."""
        if not self.ends_with_newline and text.endswith("\n"):
            text = text[:-1]
        return text.replace("\n", "\r\n") if self.crlf else text


class VimFolder:
    def __init__(self, conf, note, saved, closed, place=None):
        """saved(edit, text) and closed(edit) are coroutines the scribe runs on each save and when vim closes;
        place() is one that says where the window goes, (x, y, columns, rows) or None for wherever Windows puts it."""
        self.folder = os.path.realpath(os.path.expanduser(conf.get("folder", "~/vimbot-edits")))
        self.note, self.saved, self.closed, self.place = note, saved, closed, place
        self.edits = []  # open, the newest last
        self._watching = set()

    def inside(self, path):
        path = os.path.realpath(path)
        return path == self.folder or path.startswith(self.folder + os.sep)

    def current(self):
        """The newest edit still open, or None."""
        return self.edits[-1] if self.edits else None

    async def start(self, text, wait=20.0):
        """A new file with the text, open in a new vim window; the Edit once its vim server answers."""
        os.makedirs(self.folder, exist_ok=True)
        stem, n = time.strftime("%Y-%m-%d_%H%M%S"), 1
        name = stem
        while os.path.exists(os.path.join(self.folder, name + ".txt")):
            n += 1
            name = f"{stem}-{n}"
        path = os.path.join(self.folder, name + ".txt")
        edit = Edit(path, "S2T" + re.sub(r"\D", "", name), text)
        for target in (path, edit.stem + ".0.txt"):
            with open(target, "w", encoding="utf-8", newline="\n") as f:
                f.write(edit.last)
        await self._open(edit)
        self.note(f"vim: opened a terminal window for {os.path.basename(path)}; waiting for its vim to answer")
        t0 = time.monotonic()
        while edit.server not in await servers():
            if time.monotonic() - t0 > wait:
                raise RuntimeError(f"vim didn't start for {path} (see scripts/vim_folder.sh)")
            await asyncio.sleep(0.3)
        self.note(f"vim: answered as the vim server {edit.server} after {time.monotonic() - t0:.1f}s")
        self.edits.append(edit)
        task = asyncio.create_task(self._watch(edit))
        self._watching.add(task)
        task.add_done_callback(self._watching.discard)
        return edit

    async def _open(self, edit):
        spot = None
        if self.place:
            try:
                spot = await self.place()
            except Exception as e:  # noqa: BLE001  the window still opens, wherever Windows puts it
                self.note(f"vim: couldn't find where to put the window ({e})")
        title = f"vimBot: {os.path.basename(edit.path)}"
        await open_window(lambda at: launch_command(self.folder, edit.path, edit.server, title, at), spot, self.note,
                          "vim")

    async def _watch(self, edit):
        while True:
            await asyncio.sleep(POLL)
            await self._check_saved(edit)
            if edit.server not in await servers():
                await self._check_saved(edit)  # :wq writes just before vim goes
                self.edits.remove(edit)
                try:
                    await self.closed(edit)
                except Exception as e:  # the watch is over either way
                    self.note(f"after {os.path.basename(edit.path)} closed: {e}")
                return

    async def _check_saved(self, edit):
        try:
            with open(edit.path, encoding="utf-8", errors="replace", newline="") as f:
                text = f.read().replace("\r\n", "\n")
        except OSError:
            return
        if text == edit.last:
            return
        edit.last = text
        edit.saves += 1
        with open(f"{edit.stem}.{edit.saves}.txt", "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        try:
            await self.saved(edit, text)
        except Exception as e:  # the copy is kept; keep watching
            self.note(f"saved {os.path.basename(edit.stem)}.{edit.saves}.txt, but: {e}")

    async def close(self):
        for task in list(self._watching):
            task.cancel()
        await asyncio.gather(*self._watching, return_exceptions=True)


async def servers():
    """The vim servers running on this display, by name."""
    try:
        proc = await asyncio.create_subprocess_exec("vim", "--serverlist", stdin=asyncio.subprocess.DEVNULL,
                                                    stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
        out, _ = await asyncio.wait_for(proc.communicate(), 5)
    except (OSError, asyncio.TimeoutError):
        return set()
    return set(out.decode(errors="replace").split())
