"""Named notes in a folder of Markdown files: the scribe as a note-taking application.

    "computer, note: buy milk"                        a line in today's journal page, with the time
    "computer, note that"                             the speech just before it, likewise
    "computer, add to the shopping list: eggs"        a line in that note, which is made the first time it is named
    "computer, put eggs on the shopping list"         the same
    "computer, take notes on the Frostline meeting" ... "computer, end the note"
                                                      what is said in between goes into that note, in paragraphs
    "computer, open the shopping list note"           shows it on the notes page (s2t/notes_app.py); "open my notes":
                                                      all of them there; "open the notes folder": Explorer
    "computer, list my notes"

The folder is actions.yaml's notebook: folder: (~/notes unless set). A note is a file named after it
(shopping-list.md) whose first line is its title ("# Shopping list"); journal pages are journal/YYYY-MM-DD.md.
Entries go under a heading for the day they were said (## 2026-10-23) with the time: a sentence as a list item,
dictated paragraphs under the time in bold. A note is found by its name as said, whatever the capitals or
punctuation, "the" or "my" before it or "note" after it. Nothing here leaves the computer: the files are written
here, and shown by a page served on 127.0.0.1 (s2t/notes_app.py).
"""
import datetime
import os
import re

ARTICLES = re.compile(r"^(?:(?:the|my|our|a|an|this|that)\s+)+", re.I)
TRAILING = re.compile(r"(?:\s+(?:note|notes|page|file))+$", re.I)
JOURNAL = re.compile(r"journal|diary|notes?|daily(?:\s+(?:note|notes|page|journal))?|today(?:'?s)?(?:\s+(?:note|notes|page|journal|entry))?"
                     r"|notes?\s+for\s+today", re.I)  # "add that to my notes": the journal
EVERYTHING = re.compile(r"(?:(?:all|every|each)(?: of)? )?(?:(?:the|my|our) )?(?:notes?|note ?book|everything|all|them)?"
                        r"(?: app| page| window)?(?: (?:that |which )?(?:i|i've|i have|i had)(?: have| had)?"
                        r"(?: made| written| taken| saved| got)?(?: down)?(?: so far| today)?)?")  # "open all my notes"
# when matched by meaning: no one note
CONNECTOR = r"(?:in|into|to|on|onto|under)"
# the words after "add" when matched by meaning: "to the shopping list: eggs", or "eggs to the shopping list"
DELIMITED = re.compile(rf"^{CONNECTOR} (?:(?:the|my) )?(?P<name>[^.,:;]+?)(?:[\W_]+notes?)?[\W_]*[.,:;][\W_]*(?P<text>.+)$",
                       re.I | re.S)
PREFIXED = re.compile(rf"^{CONNECTOR} (?:(?:the|my) )?(?P<rest>.+)$", re.I | re.S)
OBJECT_FIRST = re.compile(rf"^(?P<text>.+?) {CONNECTOR} (?:(?:the|my) )?(?P<name>.+?)(?:[\W_]+notes?)?$", re.I | re.S)
ENTRY = re.compile(r"^(?:- \d\d:\d\d |\*\*\d\d:\d\d\*\* )")


def title(spoken):
    """A note's title from its name as said: without "the" or "my" before it, "note" after it, or punctuation at
    either end, and with a capital first letter."""
    name = re.sub(r"^[\W_]+|[\W_]+$", "", spoken.strip())
    name = " ".join(TRAILING.sub("", ARTICLES.sub("", name)).split())
    return name[:1].upper() + name[1:]


def key(name):
    """How names are compared: the title's letters and digits in lower case, nothing else."""
    return re.sub(r"[\W_]+", "", title(name)).lower()


def slug(name):
    """The file name for a note: shopping-list."""
    return re.sub(r"[\W_]+", "-", title(name).lower()).strip("-") or "untitled"


def is_journal(name):
    """Whether the name means today's journal page: "", "the journal", "today's note", "daily note", ..."""
    return not key(name) or bool(JOURNAL.fullmatch(title(name).lower()))


def pretty(path):
    """The path with the home folder as ~."""
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path.startswith(home + os.sep) else path


def sentence(text):
    text = " ".join(text.split())
    return text[:1].upper() + text[1:]


def last_heading(text):
    return next((line.strip() for line in reversed(text.splitlines()) if line.startswith("## ")), None)


def separator(text, blank):
    """What to add to the text so that it ends with a line break, or with a blank line."""
    if not text:
        return ""
    if not text.endswith("\n"):
        return "\n\n" if blank else "\n"
    return "\n" if blank and not text.endswith("\n\n") else ""


class Notebook:
    def __init__(self, conf):
        self.folder = os.path.expanduser(conf.get("folder") or "~/notes")
        self.journal = os.path.join(self.folder, "journal")

    def notes(self):
        """[(title, path)] of the named notes, the most recently changed first; journal pages aren't among them."""
        if not os.path.isdir(self.folder):
            return []
        found = []
        for entry in os.scandir(self.folder):
            if entry.is_file() and entry.name.lower().endswith(".md"):
                found.append((self._title_of(entry.path), entry.path, entry.stat().st_mtime))
        return [(t, p) for t, p, _ in sorted(found, key=lambda item: -item[2])]

    @staticmethod
    def _title_of(path):
        try:
            with open(path, encoding="utf-8") as f:
                first = f.readline()
        except OSError:
            first = ""
        if first.startswith("# "):
            return first[2:].strip()
        return sentence(os.path.splitext(os.path.basename(path))[0].replace("-", " "))

    def find(self, name):
        """(title, path) of the note called so, else None."""
        k = key(name)
        if not k:
            return None
        return next(((t, p) for t, p in self.notes()
                     if key(t) == k or key(os.path.splitext(os.path.basename(p))[0]) == k), None)

    def locate(self, name, when=None):
        """(path, title, whether it exists already) for the note named so, or for today's journal page when the
        name is empty or means the journal."""
        when = when or datetime.datetime.now()
        if is_journal(name or ""):
            path = os.path.join(self.journal, f"{when:%Y-%m-%d}.md")
            return path, f"Journal {when:%Y-%m-%d}", os.path.exists(path)
        found = self.find(name)
        if found:
            return found[1], found[0], True
        return os.path.join(self.folder, slug(name) + ".md"), title(name), False

    def create(self, path, note_title):
        """The note's file with its title, if there is none yet."""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        if not os.path.exists(path):
            with open(path, "w", encoding="utf-8") as f:
                f.write(f"# {note_title}\n")

    def add(self, name, text, when=None, dictated=False):
        """Append the text to the note (made if new) as an entry with the time: a list item, or with dictated=True
        paragraphs (split by blank lines) under the time in bold. (path, title, whether the note existed)."""
        when = when or datetime.datetime.now()
        path, note_title, existed = self.locate(name, when)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        before = ""
        if existed:
            with open(path, encoding="utf-8") as f:
                before = f.read()
        tail = "" if before.strip() else f"# {note_title}\n"
        if os.path.dirname(path) != self.journal:  # a journal page is one day already
            day = f"## {when:%Y-%m-%d}"
            if last_heading(before + tail) != day:
                tail += separator(before + tail, blank=True) + day + "\n"
        so_far = before + tail
        if dictated:
            paras = [sentence(p) for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
            tail += separator(so_far, blank=True) + f"**{when:%H:%M}** " + "\n\n".join(paras) + "\n\n"
        else:
            after_item = so_far.rstrip().splitlines()[-1].startswith("- ") if so_far.strip() else False
            tail += separator(so_far, blank=not after_item) + f"- {when:%H:%M} {sentence(text)}\n"
        with open(path, "a", encoding="utf-8") as f:
            f.write(tail)
        return path, note_title, existed

    @staticmethod
    def last_entries(path, n=3):
        """The last n entries of a note, as one line each."""
        try:
            with open(path, encoding="utf-8") as f:
                lines = [line.rstrip() for line in f if ENTRY.match(line)]
        except OSError:
            return []
        return lines[-n:]


def split_named(text, notebook):
    """For words matched by meaning, which give no note name of their own ("add eggs to the shopping list",
    "add to the shopping list: eggs"): (the note's name, the words for it); (None, text) when no note is named.
    Without a comma or stop after the name, an existing note's name is recognised at the start of the words."""
    text = text.strip()
    if m := DELIMITED.match(text):
        return m["name"].strip(), m["text"].strip()
    if m := PREFIXED.match(text):
        words = m["rest"].split()
        for n in range(len(words), 0, -1):
            if notebook.find(" ".join(words[:n])):
                rest = re.sub(r"^(?:that|to say)\b\s*", "", " ".join(words[n:]), flags=re.I).strip(" :")
                return " ".join(words[:n]), rest
        if m2 := re.match(r"^(?P<name>.+?)\s+that\s+(?P<text>.+)$", m["rest"], re.I | re.S):
            return m2["name"], m2["text"]
    if m := OBJECT_FIRST.match(text):
        return m["name"].strip(), m["text"].strip()
    return None, text
