"""A file chosen by voice for the next command: "computer, choose a file" lists the newest ones
in the folders actions.yaml names (files: folders:), numbered; "computer, use the file quarterly report" finds it
by name, letters only, so "quarterly report" finds Quarterly-Report_v2.docx; "computer, pick a file" opens the
Windows Open File dialog (s2t/sinks/windows.py). The choice is the dispatcher's current file, shown in the
status line, used by commands that take a file ("computer, check the file for AI") when none is named in them.
"""
import difflib
import os
import re
import time
from dataclasses import dataclass

KINDS = (".txt", ".md", ".markdown", ".csv", ".rtf", ".docx", ".pdf")
REPORT_SUFFIX = ".ai-check.pdf"  # an AI check's report, saved beside the file checked: never a file to choose (else
# a check of the newest download, asked for while another runs, would check that one's report)
FOLDER_WORDS = {"download": "download", "downloaded": "download", "downloads": "download", "document": "document",
                "documents": "document", "note": "note", "notes": "note", "edit": "edit", "edited": "edit",
                "edits": "edit", "vim": "edit"}  # what a folder is called in speech -> letters in its name
FOLDER = "|".join(sorted(FOLDER_WORDS, key=len, reverse=True))
IN_FOLDER = re.compile(rf"\b(?:(?:(?:which|that|it)\s+(?:is|was|s)\s+)?(?:(?:located|saved|stored|kept)\s+)?"  # "which is in"
                       rf"(?:from|in|inside|within|under)\s+(?:the\s+|my\s+)?(?:vim\s+)?(?P<a>{FOLDER})"
                       rf"(?:\s+(?:folder|directory))?|(?:the\s+|my\s+)?(?:vim\s+)?(?P<b>{FOLDER})\s+(?:folder|directory))\b")
RECENT = re.compile(r"\b(?:most recent(?:ly)?|latest|newest|last)\b")
DIALOG = re.compile(r"\b(?:pick|browse|dialog|dialogue|mouse|explorer)\b")
LIST = re.compile(r"\b(?:choose|select|list|show)\b")
NAMED = re.compile(r"\b(?:file|document)\b(?:\s+(?:called|named))?\s+(?P<name>.+?)(?:\s+(?:for|with|to|and|then)\b.*)?$")
NOISE = {"the", "this", "that", "current", "file", "document", "it", "a", "an", "my", "for", "with", "ai", "check",
         "written", "text", "on", "to", "do", "run", "scan", "test", "detector", "detection", "please", "i", "want"}
DEFAULT_FOLDERS = ("~/Documents", "~/Downloads", "notes", "~/vimbot-edits")  # unless files: folders: names others
NEAR = 0.8  # a spoken word this alike to a word of a file's name (difflib's ratio) is that word misheard
DEPTH = 2  # folders within the folders are looked into this deep
MOST = 4000  # files looked at per folder, at most: Downloads can be large


def letters(text):
    return "".join(ch for ch in text.lower() if ch.isalnum())


def words(text):
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if w]


def near(word, names):
    """Whether a spoken word is one of these words of a file's name heard a letter or two off ("gordan" for
    "jordan"); a word under four letters, or a number, has to be exact."""
    return len(word) >= 4 and not word.isdigit() and any(
        len(name) >= 4 and difflib.SequenceMatcher(None, word, name).ratio() >= NEAR for name in names)


def in_folder(spoken):
    """(the words less a folder they name, that folder's key): "Budget sheet 3. In my downloads folder." -> ("budget
    sheet 3", "download"); (the words, None) when they name none."""
    t = " ".join(re.sub(r"[^\w\s]+", " ", spoken.lower()).split())
    if not (m := IN_FOLDER.search(t)):
        return spoken, None
    return " ".join((t[:m.start()] + " " + t[m.end():]).split()), FOLDER_WORDS[m["a"] or m["b"]]


@dataclass
class Found:
    path: str
    folder: str  # the configured folder it is in
    label: str  # that folder's short name
    modified: float
    size: int

    @property
    def name(self):
        return os.path.basename(self.path)

    def describe(self):
        """quarterly-report.docx (Documents, 2 days ago)"""
        return f"{self.name} ({self.label}, {ago(self.modified)})"


def ago(stamp, now=None):
    """"just now", "5 minutes ago", "3 hours ago", "2 days ago", "3 weeks ago", else the date."""
    seconds = max(0.0, (now or time.time()) - stamp)
    if seconds < 60:
        return "just now"
    for unit, length, limit in (("minute", 60, 3600), ("hour", 3600, 86400), ("day", 86400, 7 * 86400),
                                ("week", 7 * 86400, 60 * 86400)):
        if seconds < limit:
            n = int(seconds // length)
            return f"{n} {unit}{'s' if n != 1 else ''} ago"
    return time.strftime("%Y-%m-%d", time.localtime(stamp))


class Files:
    def __init__(self, conf, root=None):
        self.folders = []
        for folder in conf.get("folders", DEFAULT_FOLDERS):
            folder = os.path.expanduser(str(folder))
            if not os.path.isabs(folder) and root:
                folder = os.path.join(root, folder)
            self.folders.append(folder)
        self.kinds = tuple(str(k).lower() for k in conf.get("kinds", KINDS))
        self.recent_count = int(conf.get("recent", 9))
        self.scanned, self.scanned_at = None, float("-inf")  # the last scan, and when (time.monotonic()): Snapshot's

    def label(self, folder):
        return os.path.basename(folder.rstrip("/")) or folder

    def scan(self):
        """Every file of the kinds wanted in the folders, newest first."""
        found = []
        for folder in self.folders:
            if not os.path.isdir(folder):
                continue
            label, count = self.label(folder), 0
            for top, dirs, names in os.walk(folder):
                depth = top[len(folder):].count(os.sep)
                dirs[:] = [] if depth >= DEPTH - 1 else [d for d in dirs if not d.startswith(".")]
                for name in names:
                    if name.startswith((".", "~$")) or not name.lower().endswith(self.kinds) \
                            or name.lower().endswith(REPORT_SUFFIX):
                        continue
                    path = os.path.join(top, name)
                    try:
                        stat = os.stat(path)
                    except OSError:
                        continue
                    found.append(Found(path, folder, label, stat.st_mtime, stat.st_size))
                    count += 1
                    if count >= MOST:
                        break
                if count >= MOST:
                    break
        found.sort(key=lambda f: -f.modified)
        self.scanned, self.scanned_at = found, time.monotonic()
        return found

    def recent(self, n=None):
        return self.scan()[:n or self.recent_count]

    def named(self, spoken, n=None, scanned=None):
        """The files whose names the spoken words fit, best first: the name's letters equal to the spoken ones,
        then containing them in a row, then containing each spoken word, then each one or a near one (near():
        Whisper may write a name a letter off, "Gordan" for "Jordan"); newest first among equals. A folder the
        words name ("... from the download folder") holds the search to it, rather than being taken for part of
        the name."""
        spoken, key = in_folder(spoken)
        wanted, parts = letters(spoken), words(spoken)
        if not wanted:
            return []
        ranked = []
        for f in self.scan() if scanned is None else scanned:
            if key and key not in letters(f.label):
                continue
            stem = letters(os.path.splitext(f.name)[0])
            if stem == wanted:
                rank = 0
            elif wanted in stem:
                rank = 1
            elif parts and all(p in stem for p in parts):
                rank = 2
            elif parts and all(p in stem or near(p, words(os.path.splitext(f.name)[0])) for p in parts):
                rank = 3
            else:
                continue
            ranked.append((rank, -f.modified, f))
        ranked.sort(key=lambda item: item[:2])
        return [f for _, _, f in ranked[:n or self.recent_count]]

    def looked_in(self, spoken):
        """(the name the spoken words give, the folders named() looks in for it), to say where it isn't."""
        name, key = in_folder(spoken)
        return name, [f for f in self.folders if not key or key in letters(self.label(f))]

    @staticmethod
    def letters_differ(found):
        """Whether the files found have different names (a choice is needed), not the same name in two folders."""
        return len({letters(f.name) for f in found}) > 1

    def newest(self, folder_key=None, scanned=None):
        """The newest file, in the folder whose name holds folder_key ("download") or anywhere."""
        for f in self.scan() if scanned is None else scanned:
            if not folder_key or folder_key in letters(f.label):
                return f
        return None

    def source(self, text):
        """How a phrase says which file to use: ("dialog", None) to pick with the mouse; ("newest", folder key or
        None) for "the most recently downloaded file"; ("list", None) to choose from the recent ones; ("named",
        name) for "the file quarterly report"; ("current", None) when it just says "the file" or nothing."""
        t = " ".join(re.sub(r"[^\w\s]+", " ", text.lower()).split())
        if DIALOG.search(t):
            return "dialog", None
        if RECENT.search(t):
            key = next((FOLDER_WORDS[w] for w in t.split() if w in FOLDER_WORDS), None)
            return "newest", key
        if (m := NAMED.search(t)) and m["name"] and set(m["name"].split()) - NOISE:
            return "named", m["name"]
        if LIST.search(t):
            return "list", None
        if set(t.split()) - NOISE:  # words that are nothing else: a name on its own
            return "named", " ".join(w for w in t.split() if w not in NOISE)
        return "current", None

    def find(self, path):
        """A Found for a path chosen another way (the dialog), or None if it isn't a file."""
        try:
            stat = os.stat(path)
        except OSError:
            return None
        folder = next((f for f in self.folders if path.startswith(f.rstrip("/") + os.sep)), os.path.dirname(path))
        return Found(path, folder, self.label(folder), stat.st_mtime, stat.st_size)


class Snapshot:
    """The finder over a scan already made, for the slot checks (s2t/slots.py), which can't wait the second a scan
    of the Windows folders takes: they ask whether a file the words name is among the files seen then."""

    def __init__(self, files, scanned, at):
        self.files, self.scanned, self.at = files, scanned, at

    def named(self, spoken):
        return self.files.named(spoken, scanned=self.scanned)

    def newest(self, folder_key=None):
        return self.files.newest(folder_key, scanned=self.scanned)

    def source(self, text):
        return self.files.source(text)
