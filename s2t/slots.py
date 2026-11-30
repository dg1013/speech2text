"""What each spoken command needs (its slots), and which reading of a phrase has it.

A phrase can match more than one rule of actions.yaml, and a rule can match words that aren't what it wants. So each
command lists its slots in intents.yaml, and a reading is checked against what was said, and what exists, before it
is acted on:

    slots:
      company: {type: company, required: true}   # named in the words, and a company in the tracker
      when:    {type: when, past: true}          # a day or time that has passed (a message logged)

A slot's words are the rule's group of that name (company, company2, ... for a slot called company), else the words
the command passes on (its text), else the whole phrase; its type's finder (TYPES) looks in them, with the finders the
commands use when they run (s2t/sinks/tracker.py, s2t/when.py, s2t/sinks/notebook.py, s2t/files.py, the review's
resume_name), so a reading that passes can't fail later for the same reason. Files are looked for among those the
last scan of their folders saw (a scan takes a second), so a file can be found that way but not ruled out. Each slot
comes out as one of:

    found       named, and it exists: a company in the tracker, a note, a day
    missing     not named (or named by "it")
    impossible  named, but there is no such thing: "Brightfield" is no company in the tracker; or there is, but not as
                the slot wants it: a day that has passed for a task's due date
    new         a note named that doesn't exist yet: naming it creates it
    unchecked   it can't be checked now: the tracker isn't running, or a file named isn't among those seen at the
                last look in the folders (it may be newer; the command looks again, and says if there is none)

The types, what each is checked against, and the keys a slot may add to sharpen the check (WORDING says each type
in a line, for refusals and the commands page; expected() adds a slot's keys to it):

    company     a company in the tracker, as its finder matches names ("frost line" finds Frostline). open: true
                wants one with an open application: a company with only archived ones is impossible ("Oldfield's
                application is archived"); archived: true wants one with an archived application.
    when        a day or time (s2t/when.py). future: true (a task's due date): a day that has passed is impossible
                ("last Friday has passed"); past: true (a message logged): the day is read before a colon, where the
                notes begin, and a day to come is impossible ("tomorrow is still to come").
    task_title  a task: what to do, in up to LONG_TASK (20) words, a day and a company said with it cut out; a
                question is impossible. Whether the words are an imperative isn't checked: there is no reliable way
                without a tagger, and a wrong refusal costs more than a loose title.
    note_text   any words: "add eggs to the shopping list" is one
    title       a note's title (taking notes): one to LONG_NAME (5) words; a day, a journal word ("the journal",
                "my notes") or a clause ("that ...") is impossible; another command's word ("the tasks") is a doubt
    note        a note to add to, by its name: found, new, or the journal
    open_note   a note to open: one there is, today's journal page, or all of them; a name none has is impossible
    file        a file as the file commands pick one (picked, the newest, the current one, or one by its name among
                the files the last scan saw). kinds: [docx, pdf, ...]: a file found of another kind is impossible.
    resume      the resume named after "using the resume", among the files the last scan saw. kinds: as for file.
    window      the window to type into ("type hello into Notepad", "type what I say into Word"): one of the open
                windows as last listed (every 15 s while the scribe runs), by the program's name or words of its
                title (every word said must be in it); none named, or "the window": the focused one (missing); named
                but not listed: unchecked, the window may be newer than the listing, and the command looks again
    said        what a command types, copies or notes. source: words (the default: the words said with it), last
                (the last thing said: "copy that", "note that") or result (the last result the bot showed: "type
                it"); with nothing of that kind yet the command can't be acted on ("nothing has been said yet")
    target      what to open in the tracker; unknown: the scribe's state, a phrase waiting to be taught

Your own commands' package (s2t/local_tools.py) adds types of its own, with what they check in the World's `extra`,
to the tables marked so below.

A reading has a defect when a slot is impossible, a required one missing, or a new note's name reads as something
else: a day ("on Monday") or another command's word ("the tasks"). Then the other readings of the phrase are tried
(Grammar.alternatives: every other rule that matches it, and the commands it is near by meaning): one without a
defect is taken instead; with several, the scribe asks which; with none, the first reading stands as before, and its
command says what it lacks, or asks for a missing company; one naming what doesn't exist is refused. A slot read
right that can't be acted on (the keys above: a day gone, an application archived; a title that is a day) settles the
reading: it is what was meant, no other is tried, and the command is refused with the reason ("last Friday has
passed, so nothing was done").
"""
import datetime
import re
from dataclasses import dataclass, field

from s2t import when as spoken_when
from s2t.sinks import tracker as jt
from s2t.sinks import notebook as nb
from s2t.sinks.windows import WINDOW_STAND_INS, find_window

FOUND, MISSING, IMPOSSIBLE, NEW, UNCHECKED = "found", "missing", "impossible", "new", "unchecked"
# words that stand for a company without naming it: "log a call with them", "link it to this one"
STAND_INS = re.compile(r"(?:(?:the|my|our|this|that|a|an)\s+)*(?:it|this|that|them|this one|that one|one|there|here|"
                       r"application|app|job|company|role|position|card)?(?:'s)?", re.I)
# a new note named with one of these words is more likely another command's: "put the plan in the tasks"; your own
# commands' package may add its own (s2t/local_tools.py)
OTHER_COMMANDS = {"task", "tasks", "todo", "todos", "to do", "tracker", "clipboard", "file", "files"}
LONG_NAME = 5  # words: a new note's name longer than this is more likely words said than a name
LONG_TASK = 20  # words: a task's title longer than this is more likely words said than a task
TEXTS = {"task_title", "note_text", "said"}  # the free-words types: quoted when a reading is described, and no
# evidence of a command in a long line; your own commands' package may add its own
UNNAMED = {"target", "unknown"}  # types a reading's description leaves out; your own commands' package may add its own
NOTHING = {"unknown"}  # types whose impossible value is "nothing to <the command>"; likewise
READING_CHECKS = []  # checks of a whole reading, (reading, its slots) -> None, after its slots: your own commands' package
# may add some
# how a question opens, as it is reported: a question word, an auxiliary, an imperative ("tell me", "describe", also
# "to describe"), or what it was about: a task's title that reads as one is a question, not a task
QUESTION = re.compile(
    r"^(?:what|why|how|when|where|which|who|whom|whose|whether|if|can|could|would|will|do|does|did|have|has|had|are|is"
    r"|was|were|should|may|might|shall|am|about|regarding|(?:to\s+)?(?:tell|describe|explain|walk|design|implement"
    r"|write|give|talk|name|list|compare|estimate|solve|discuss|share|suppose|imagine|show|draw|build|define|code"
    r"|debug|optimi[sz]e|find|calculate|derive|reverse|sort|prove))\b|\?\s*$", re.I)


@dataclass
class World:
    """What the slots are checked against: a snapshot the scribe keeps (Dispatcher._world), or a fixed one for the
    regression set."""
    companies: list | None = None  # the tracker's companies, each {"id", "name"} and, as the scribe fetches them
    # (with_applications), "applications": the open ones [{"id", "status"}] and "archived": how many are archived;
    # None when it isn't reachable: company slots unchecked
    notes: list | None = None  # the notebook's note titles; None: notes aren't checked
    unknown: bool = False  # a phrase no command, waiting to be taught ("computer, that was: ...")
    files: object = None  # the file finder over its last scan (s2t/files.py Snapshot); None: file slots unchecked
    current_file: bool = False  # a file is chosen, which "the file" means
    windows: list | None = None  # the open windows as last listed (s2t/sinks/windows.py list()); None: unchecked
    said: bool = False  # something was said before the command: the line's words before it, or an earlier line
    result: bool = False  # a result the bot showed (vimBot's last command), which "type it" types
    extra: dict = field(default_factory=dict)  # what your own commands' slot types check (Dispatcher._world_extra)


@dataclass
class Fill:
    slot: str
    type: str
    status: str
    words: str = ""  # the words that said it
    value: object = None  # what they name: the company, the status, the day


@dataclass
class Reading:
    """A command as one reading of the phrase, its slots filled and checked."""
    command: object  # the Command (s2t/commands.py)
    fills: list = field(default_factory=list)
    defects: list = field(default_factory=list)  # why it can't be what was meant, in a few words each
    doubts: list = field(default_factory=list)  # why it may not be: another reading that fits is asked about with it
    lacking: list = field(default_factory=list)  # the required slots not named: the defects that ask, not rule out
    settled: bool = False  # a slot was read right but can't be acted on (a day gone, an application archived, a


def with_applications(companies, open_apps, archived_apps):
    """The companies with what the slot checks need of their applications: the open ones' ids and statuses, and how
    many are archived; from the tracker's lists (Tracker.companies, all_applications)."""
    by_id = {c["id"]: {**c, "applications": [], "archived": 0} for c in companies}
    for a in open_apps:
        co = by_id.get((a.get("company") or {}).get("id"))
        if co is not None:
            co["applications"].append({"id": a.get("id"), "status": a.get("status")})
    for a in archived_apps:
        co = by_id.get((a.get("company") or {}).get("id"))
        if co is not None:
            co["archived"] += 1
    return list(by_id.values())


def _co(i, name, statuses, archived=0):
    return {"id": i, "name": name, "applications": [{"id": i * 10 + n, "status": s} for n, s in enumerate(statuses, 1)],
            "archived": archived}


# the sample tracker the regression set's lines are read against (tests/commands_eval.yaml): every company they name,
# and test_tracker.py's. Acme's two applications differ; Oldfield has only an archived application. Your own commands'
# package may add to it (its extra).
SAMPLE = World(
    companies=[_co(1, "Frostline", ["saved"]), _co(2, "Acme", ["applied", "screening"], archived=1),
               _co(3, "Acme Robotics", ["applied"]), _co(4, "Beaconly", ["screening"]), _co(5, "Paylark", ["applied"]),
               _co(6, "Tessel AI", ["screening"]), _co(7, "Corvane AI", ["applied"]), _co(8, "Ledgerline", ["offer"]),
               _co(9, "Oldfield", [], archived=1)],
    notes=["Shopping list", "Frostline meeting", "Project ideas", "Reading group", "Book club"],  # the examples' notes
    windows=[{"handle": 1, "process": "notepad", "title": "Untitled - Notepad", "rank": 0},
             {"handle": 2, "process": "chrome", "title": "Tracker - Google Chrome", "rank": 1},
             {"handle": 3, "process": "WINWORD", "title": "Document1 - Word", "rank": 2}],
    said=True, result=True)  # something was said before, and vimBot showed a command: "copy that", "type it" run


# --- the slot types: (status, value) or (status, value, why) for the words, as each command finds them ---

def _company(words, world, own_group, spec):
    if world.companies is None:
        return UNCHECKED, None
    said = words.strip(" ,.;:")
    if not said or STAND_INS.fullmatch(said):
        return MISSING, None
    company = jt.find_company(said, world.companies)[0]
    if not company:
        # a company's own words that name none, or a command's words in which none is named
        return (IMPOSSIBLE if own_group else MISSING), None
    return _company_state(company, spec)


def _company_state(company, spec):
    """Found, unless the slot wants a company with an open application (open: true) or an archived one
    (archived: true) and what the scribe fetched of its applications says it has none; a company fetched without
    them (an older snapshot) is found as it is."""
    apps, archived = company.get("applications"), company.get("archived")
    if spec.get("open") and apps is not None and not apps:
        return IMPOSSIBLE, company, (f"{company['name']}'s application is archived" if archived
                                     else f"{company['name']} has no open application")
    if spec.get("archived") and archived is not None and not archived:
        return IMPOSSIBLE, company, f"{company['name']} has no archived application"
    return FOUND, company


def _when(words, world, own_group, spec):
    """A day or time. future: true: a day gone is impossible; past: true (a message logged): the day is read before
    a colon, since the notes after it may say a day of their own ("they want the slides by Friday"), and weekdays
    are the last ones; a day to come is impossible."""
    past = bool(spec.get("past"))
    text = re.split(r"[:;]", words, 1)[0] if past else words
    found = spoken_when.parse(text, past=past)
    if not found.found:
        return MISSING, None
    if found.day is not None and (spec.get("future") or past):
        said, today = text[found.spans[0][0]:found.spans[0][1]], datetime.date.today()
        if spec.get("future") and found.day < today:
            return IMPOSSIBLE, found, f"{said} has passed"
        if past and found.day > today:
            return IMPOSSIBLE, found, f"{said} is still to come"
    return FOUND, found


def _without_day_and_company(words, world):
    """The words without a day and a company said in them, as the task command cuts them out."""
    found = spoken_when.parse(words)
    rest = spoken_when.without(words, found) if found.found else words
    if world.companies is not None:
        company, start, end = jt.find_company(rest, world.companies)
        if company:
            rest = rest[:start] + " " + rest[end:]
    return " ".join(rest.split()).strip(" ,.;:")


def _task_title(words, world, own_group, spec):
    """A task: what to do, in up to LONG_TASK words, a day and a company said with it aside; a question isn't one."""
    rest = _without_day_and_company(words, world)
    if not re.search(r"\w", rest):
        return MISSING, None
    if QUESTION.search(rest):
        return IMPOSSIBLE, rest, f'"{brief(rest)}" is a question, not a task'
    if len(rest.split()) > LONG_TASK:
        return IMPOSSIBLE, rest, f"{len(rest.split())} words are more like words said than a task ({WORDING['task_title']})"
    return FOUND, rest


def _note_text(words, world, own_group, spec):
    return (FOUND, words) if re.search(r"\w", words) else (MISSING, None)


def _title(words, world, own_group, spec):
    """A note's title, for taking notes in it: one to LONG_NAME words, naming no day and no journal, and not a
    clause; found when a note has it, new when none does."""
    name = words.strip(" ,.;:")
    if not re.search(r"\w", name):
        return MISSING, None
    if nb.is_journal(name):
        return IMPOSSIBLE, name, f'"{brief(name)}" means the journal, not a note\'s title ("computer, note ..." writes in the journal)'
    said = " ".join(re.findall(r"[\w'-]+", name.lower()))
    found = spoken_when.parse(said)
    if found.found and not re.search(r"\w", spoken_when.without(said, found)):
        return IMPOSSIBLE, name, f'"{brief(name)}" is a day, not a title'
    if len(said.split()) > LONG_NAME or re.search(r"\b(?:that|to say)\b", said):
        return IMPOSSIBLE, name, f'"{brief(name)}" is more like words said than a title ({WORDING["title"]})'
    notes = world.notes() if callable(world.notes) else world.notes
    if notes is None:
        return UNCHECKED, nb.title(name)
    return (FOUND if any(nb.key(t) == nb.key(name) for t in notes) else NEW), nb.title(name)


def _note(words, world, own_group, spec):
    name = words.strip(" ,.;:")
    if not re.search(r"\w", name):
        return MISSING, None
    if nb.is_journal(name):
        return FOUND, "journal"
    notes = world.notes() if callable(world.notes) else world.notes
    if notes is None:
        return UNCHECKED, name
    if any(nb.key(t) == nb.key(name) for t in notes):
        return FOUND, nb.title(name)
    return NEW, nb.title(name)


def _open_note(words, world, own_group, spec):
    """A note to open (dispatch.py _note_open): today's journal page, all of them ("my notes"), or one that exists;
    opening makes none, so a name no note has is impossible."""
    name = " ".join(words.strip(" ,.;:").lower().split())
    if re.search(r"\w", name) and nb.EVERYTHING.fullmatch(name):
        return FOUND, "all the notes"
    status, value = _note(words, world, own_group, spec)
    return (IMPOSSIBLE, value) if status == NEW else (status, value)


def _of_kind(name, spec):
    """The file found, unless the slot wants a kind (kinds: [docx, pdf]) it isn't."""
    kinds = [str(k).lower().lstrip(".") for k in spec.get("kinds") or []]
    if kinds and not name.lower().endswith(tuple("." + k for k in kinds)):
        return IMPOSSIBLE, name, f'"{name}" is no {_or(kinds)} file'
    return FOUND, name


def _file(words, world, own_group, spec):
    """A file, as the file commands find one (dispatch.py _file_from): picked with the mouse or from a list, the
    newest (in a folder), the current one, or one by its name, looked for among the files the last scan saw (a scan
    of the Windows folders takes a second). One seen there is found; one not seen may be newer than the scan, so it
    stays unchecked, and the command, looking again, says so if there is none."""
    if world.files is None:
        return UNCHECKED, None
    kind, arg = world.files.source(words)
    if kind in ("dialog", "list"):
        return FOUND, "a file to choose"
    if kind == "current":
        return (FOUND, "the current file") if world.current_file else (MISSING, None)
    found = world.files.newest(arg) if kind == "newest" else next(iter(world.files.named(arg)), None)
    return _of_kind(found.name, spec) if found else (UNCHECKED, None)


def _resume(words, world, own_group, spec):
    """The resume a fit review names (dispatch.py _review): with none named the review takes its own; one named is
    looked for among the files the last scan saw, and one not seen stays unchecked (Claude Code looks for it)."""
    from s2t.sinks.review import resume_name  # here: the review's module brings the window launcher with it
    named = resume_name(words)
    if not named:
        return MISSING, None
    found = next(iter(world.files.named(named)), None) if world.files is not None else None
    return _of_kind(found.name, spec) if found else (UNCHECKED, None)


def tracker_words():
    """The tracker's name, and the words around what to open in it: "open", "show me", "the page"."""
    return re.compile(jt.TRACKER + r"|\b(?:open|show|display|bring|pull|go|switch|take|launch(?:es)?|start|load|view|let|"
                      r"see|look|up|me|can|could|would|you|please|the|my|a|an|in|on|of|for|to|at|from|with|and|page|"
                      r"pages|tab|view|section|screen|website|site|web|app|window)\b", re.I)


def _target(words, world, own_group, spec):
    """What "open ... in the tracker" opens (dispatch.py _job_open): the tracker itself when the words say no more
    than that, a company, or one of the tracker's pages; read exactly as a rule's words are (own_group), loosely as by
    meaning."""
    said = words.lower()
    if not re.search(r"\w", tracker_words().sub(" ", said)):
        return FOUND, "the tracker"
    if world.companies is not None and jt.find_company(words, world.companies)[0]:
        return FOUND, said
    if jt.section(words, anywhere=not own_group):
        return FOUND, said
    return (MISSING if world.companies is not None else UNCHECKED), None


def _window(words, world, own_group, spec):
    """The window a command names to type into ("type hello into Notepad"): one of the open windows as last listed,
    by the program's name or its title's words (s2t/sinks/windows.py find_window). Not named, or "the window": the
    focused one (missing). Named but not in the listing: unchecked, since the window may be newer than the listing,
    and the command looks again; if there is none then, the words were part of what to type."""
    said = words.strip(" ,.;:!?")
    if not said or WINDOW_STAND_INS.fullmatch(said):
        return MISSING, None
    if world.windows is None:
        return UNCHECKED, None
    found = find_window(said, world.windows)
    return (FOUND, found) if found else (UNCHECKED, None)


def _said(words, world, own_group, spec):
    """What a command types, copies or notes: the words said with it (source: words, the default), the last thing
    said before it (source: last: "copy that", "note that") or the last result the bot showed (source: result:
    "type it"). Nothing of that kind yet can't be acted on."""
    source = spec.get("source", "words")
    if source == "last":
        return (FOUND, True) if world.said else (IMPOSSIBLE, None, "nothing has been said yet")
    if source == "result":
        return (FOUND, True) if world.result else (IMPOSSIBLE, None, "the bot has shown no result yet to type")
    return (FOUND, words) if re.search(r"\w", words) else (MISSING, None)


def _unknown(words, world, own_group, spec):
    return (FOUND, True) if world.unknown else (IMPOSSIBLE, None)


TYPES = {  # your own commands' package may add its own (s2t/local_tools.py)
    "company": _company,
    "when": _when,
    "task_title": _task_title,
    "note_text": _note_text,
    "title": _title,
    "note": _note,
    "open_note": _open_note,
    "file": _file,
    "resume": _resume,
    "target": _target,
    "window": _window,
    "said": _said,
    "unknown": _unknown,  # state: a phrase waiting to be taught
}


def _or(items):
    items = [str(i) for i in items]
    return items[0] if len(items) == 1 else ", ".join(items[:-1]) + " or " + items[-1]


WORDING = {  # your own commands' package adds its types' wording
    "company": "a company in the tracker",
    "when": "a day or time",
    "task_title": f"a task: what to do, in up to {LONG_TASK} words",
    "note_text": "a note's text: any words",
    "title": f"a note's title: one to {LONG_NAME} words, not a day or a journal word",
    "note": "a note's name, or the journal",
    "open_note": "a note there is, today's journal page, or all of them",
    "file": "a file: picked, the newest, the current one, or one by its name",
    "resume": 'the resume named after "using the resume"',
    "target": "what to open in the tracker: a company, or one of its pages",
    "window": "an open window, by its program's name (Notepad, Word, the browser) or its title's words; none named: "
              "the focused window",
    "said": "what to type, copy or note: the words said, the last thing said, or the last result shown",
    "unknown": "a phrase waiting to be taught",
}

CONSTRAINTS = {  # a slot's key: (the types it goes on, what it adds to their wording); your own commands' package
    # may add its own
    "future": (("when",), "to come, not past"),
    "past": (("when",), "that has passed, not to come"),
    "open": (("company",), "with an open application"),
    "archived": (("company",), "with an archived application"),
    "kinds": (("file", "resume"), None),  # said with the kinds themselves
    "source": (("said",), None),  # words (the default), last or result: said with it
}
SOURCES = ("words", "last", "result")


def keys():
    """The keys a slot may have."""
    return {"type", "required", "default", "from", "words", *CONSTRAINTS}


def expected(spec):
    """What a slot wants, in a line: its type's wording, with its keys ("a day or time (to come, not past)")."""
    extra = [CONSTRAINTS[k][1] for k in CONSTRAINTS if spec.get(k) and CONSTRAINTS[k][1]]
    if spec.get("kinds"):
        extra.append(f"a {_or(spec['kinds'])} file")
    if spec.get("source") in ("last", "result"):
        extra.append("the last thing said" if spec["source"] == "last" else "the last result the bot showed")
    return WORDING[spec["type"]] + (f" ({'; '.join(extra)})" if extra else "")


def key(rule):
    """A command's identity: what it does, the action, and where its words come from."""
    return rule.get("do"), rule.get("action"), rule.get("text")


def _find(kind, words, world, own, spec):
    """(status, value, why) from the type's finder. A finder gives a why when the words were read as the slot's
    kind of thing but it can't be acted on (a day that has passed, a company whose application is archived, a
    title that is a day, a tag the tracker lacks): the reading is then what was meant (Reading.settled). Without
    one, the words may not be the slot's thing at all ("search going overall" is no company), and the phrase's
    other readings are tried."""
    got = TYPES[kind](words, world, own, spec)
    return got if len(got) == 3 else (*got, "")


SHOWN = {}  # type -> how a reading's description names its value; your own commands' package may add its types'


class Slots:
    """intents.yaml's `slots:` by command. An intent without them shares those of another intent of the same
    command (notebook/journal: notebook/add's); a command none gives has no slots, and every reading of it passes."""

    def __init__(self, intents):
        self.specs, self.labels = {}, {}
        for intent in intents or []:
            k = key(intent.get("rule") or {})
            name = intent.get("label") or intent.get("intent", "")
            if intent.get("slots") and k not in self.specs:
                self.specs[k] = dict(intent["slots"])
                self.labels[k] = name  # a rule's reading is called what the intent with the slots calls it
            self.labels.setdefault(k, name)
        for spec in self.specs.values():
            for name, slot in spec.items():
                if slot.get("type") not in TYPES:
                    raise ValueError(f"slot {name}: unknown type {slot.get('type')!r} (one of {', '.join(TYPES)})")
                if set(slot) - keys():
                    raise ValueError(f"slot {name}: unknown keys {sorted(set(slot) - keys())} (one of {', '.join(sorted(keys()))})")
                for k, (types, _) in CONSTRAINTS.items():
                    if k in slot and slot["type"] not in types:
                        raise ValueError(f"slot {name}: {k} goes on {_or(types)}, not {slot['type']}")
                if slot.get("source", "words") not in SOURCES:
                    raise ValueError(f"slot {name}: source is one of {_or(SOURCES)}, not {slot['source']!r}")

    def of(self, c):
        return self.specs.get(key(c.rule), {})

    def label(self, c):
        return c.rule.get("label") or self.labels.get(key(c.rule)) or c.do

    @staticmethod
    def words(c, name, slot):
        """(the words the slot is looked for in, whether they are the slot's own): the rule's group `from:` names
        ("open <target> in the tracker": from: text), else the rule's group of the slot's name (company, company2, ...), else
        with `words: phrase` the whole phrase (a status said in the rule's own words: "Frostline rejected me"), else
        the words the command passes on, as its handler gets them."""
        if slot.get("from"):  # a rule's own cut; by meaning, the argument is a guess at it
            return c.args.get(slot["from"], ""), "intent" not in c.rule
        groups = [g for g in (name, *(f"{name}{i}" for i in range(2, 5))) if c.args.get(g)]
        if groups:
            return c.args[groups[0]], True
        if slot.get("words") == "phrase":
            return c.phrase, False
        return c.args.get("text", ""), False

    def read(self, c, world):
        """The Reading of the command: each slot filled and checked, and its defects. A rule may give a slot's
        value itself ("<company> rejected me": status: rejected)."""
        reading = Reading(c)
        spec = self.of(c)
        for name, slot in spec.items():
            if c.rule.get(name) not in (None, ""):
                reading.fills.append(Fill(name, slot["type"], FOUND, "", c.rule[name]))
                continue
            words, own = self.words(c, name, slot)
            status, value, why = _find(slot["type"], words, world, own, slot)
            if status == MISSING and slot.get("default") and _find(slot["default"], "", world, False, {})[0] == FOUND:
                status, value, words = FOUND, slot["default"], ""
            fill = Fill(name, slot["type"], status, words if status != MISSING else "", value)
            reading.fills.append(fill)
            if status == IMPOSSIBLE:
                called = {"company": "company", "open_note": "note"}.get(slot["type"])
                reading.defects.append(why or (f'no {called} called "{brief(words)}"' if called
                                               else f"nothing to {self.label(c)}" if slot["type"] in NOTHING
                                               else f'no {slot["type"]} in "{brief(words)}"')
                                       + (notes_known(world) if slot["type"] == "open_note" else ""))
                reading.settled = reading.settled or bool(why)
            elif status == MISSING and slot.get("required") == "doubt":  # it does something even so
                reading.doubts.append(f'nothing named in "{brief(words)}"' if words.strip() else f"no {name} named")
            elif status == MISSING and slot.get("required"):
                reading.defects.append(f"no {name} named")
                reading.lacking.append(name)
            elif status == NEW and slot["type"] in ("note", "title") and (odd := odd_name(value)):
                why, sure = odd
                (reading.defects if sure else reading.doubts).append(f'a new note called "{value}" ({why})')
        for check in READING_CHECKS:
            check(reading, spec)
        return reading

    @staticmethod
    def impossible(reading):
        """Whether a slot of the reading names what doesn't exist: such a command isn't run on a guess."""
        return any(f.status == IMPOSSIBLE for f in reading.fills)

    def describe(self, reading):
        """The reading in a few words, for a question about it: its command and what its slots name ("log a message
        in the tracker: Frostline"), a note not there yet marked as new, the words it passes on last, quoted."""
        named = []
        for f in reading.fills:
            if f.status not in (FOUND, NEW) or f.type in TEXTS or f.type in UNNAMED:
                continue
            if f.type in SHOWN:
                named.append(SHOWN[f.type](f))
            elif f.type == "window":
                named.append(f"into {f.value['title'] or f.value['process']}")
            elif isinstance(f.value, dict):
                named.append(f.value["name"])
            elif f.type in ("note", "open_note", "title"):
                named.append((f.words or str(f.value)) + (" (a new note)" if f.status == NEW else ""))
            elif f.type in ("file", "resume"):
                named.append(str(f.value))
            elif f.type == "when":
                named.append(spoken_when.said(f.value))
            elif f.words:
                named.append(str(f.value).replace("_", " "))
        text = next((f for f in reading.fills if f.type in TEXTS and f.status == FOUND), None)
        quoted = (text.value if text.type == "task_title" else text.words) if text else ""
        bits = [self.label(reading.command)] + [", ".join(dict.fromkeys(brief(n, 30) for n in named))] * bool(named)
        return ": ".join(bits) + (f' "{brief(quoted, 40)}"' if quoted else "")


def notes_known(world, most=6):
    """ " (the notes: ...)": the notes there are, each once (a note is known by its title and its file's name)."""
    notes = (world.notes() if callable(world.notes) else world.notes) or []
    names = list({nb.key(n): n for n in reversed(notes)}.values())[::-1]  # the first name of each, in order
    return f" (the notes: {', '.join(names[:most])}{', ...' if len(names) > most else ''})" if names \
        else " (there are no notes yet)"


def odd_name(name):
    """(why a new note's name looks like words of another kind, whether that rules it out), or None. A day ("on
    Monday") or a clause ("journal that buy milk") is never a note's name; another command's word ("the archive")
    may be one."""
    said = " ".join(re.findall(r"[\w'-]+", name.lower()))
    found = spoken_when.parse(said)
    if found.found and not re.search(r"\w", spoken_when.without(said, found)):
        return "a day", True
    if len(said.split()) > LONG_NAME or re.search(r"\b(?:that|to say)\b", said):
        return "more like words said than a name", True
    if said in OTHER_COMMANDS or (said.split() and said.split()[-1] in OTHER_COMMANDS and len(said.split()) <= 2):
        return "another command's word", False
    return None


def brief(text, most=40):
    text = " ".join(str(text).split())
    return text if len(text) <= most else text[:most - 1].rstrip() + "…"
