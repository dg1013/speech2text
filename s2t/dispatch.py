"""What happens to speech beyond the note: spoken commands (s2t/commands.py, actions.yaml) and dictation mode.

Commands at the end of a line run when the line settles, or when it turns final if it never settled (the stream
ended first); either way once, even if a reconnect brings the line again. Their sentences stay out of the note,
except "new paragraph", which becomes the note's own paragraph mark. Switches (stop, dictation on or off, yes, no, a
number, a note starting or ending) take effect at once; the rest (clipboard, typing, file, http, shell,
vim, the tracker, the notebook, and your own commands') run one at a time, in order.

A question to you takes "computer, yes" / "computer, no" or the y / n keys in the scribe's terminal; a choice
("which application?") takes "computer, one", "computer, two", ... or the number keys. Without "computer" an answer
is speech, and so is "stop recording", but since the live server sometimes writes
other words for it, a line that says nothing but such a command (alone: in actions.yaml; an answer only while the
scribe waits for one) is noted in the log as heard without the wake word and not run. Where the wake-word spotter
heard "computer" open a line (seg["wake"], s2t/spotter.py) and the server's words lack it, the wake word is put back
when that makes a command, which then runs as if the server had heard it; the log says so (_woken). A command said
while the scribe waits for an answer runs after it, and says so. "Did you mean ...?", for a command matched by
meaning only well enough to ask, waits for the long pause, as a command that takes your words does, since the
sentence may go on; and a newer command drops it, asked or still queued: you went on to something else. Words after
"computer" that nothing matched are asked of vimBot's model, when it runs or you agree to start it (_guess,
s2t/guess.py), and its pick is asked about the same way. A yes runs the command after one more question, whether to
save the words as a way to say it (_offer_to_save; nothing is learned without that yes); after a no, "computer, that
was: <the command>" saves them as another. When vimBot
asks a question, your next sentence is its answer, and that sentence stays out of the note. "Computer, new note" said
without a title asks what the text note is called (ask_words, _note_title): the answer is your next line said after
"computer" that the rules make no command of (a title may sound like a command by meaning), and it stays out of the
note too; a command of the rules said instead runs, and drops the question. Between "computer,
take notes on <name>" and "computer, end the note" (or the end of the recording) what you say is collected for
that note in the notebook folder (s2t/sinks/notebook.py); it stays in the note as well.

Audio from a file (the scribe's --input) is not you, and gives no orders: what it says after "computer" is read
and shown as a command, and not carried out (_from_a_file). The scribe may be told that a file's commands may write
notes (--file-commands notebook, with --notebook naming the folder): then the notebook's writing commands run
(FILE_NOTEBOOK), and nothing else. A file is never asked a question, so it can't say yes to one; nothing is learned
from it; dictation stays off; vimBot's model isn't asked about its words; and Windows is not touched at all
(NoWindows, s2t/sinks/windows.py). The queue and the switches refuse a file's work a second time (_put, _switch), so
that a mix-in of your own commands can't run it by another way.

A command is read with its slots checked (s2t/slots.py) against the scribe's World: the tracker's companies, kept
from the last time they were fetched, the notebook's notes, and whether a phrase waits to be taught (and what
your own commands add: _world_extra). When the rules' reading can't be what was meant and another fits, the scribe says it read the phrase so;
when several fit, it asks which ("computer, one", "computer, two", ...).
"""
import asyncio
import collections
import copy
import datetime
import os
import re
import shutil
import time

from s2t import launch, local_tools, usage
from s2t.files import REPORT_SUFFIX, Files, Snapshot
from s2t.guess import NOT_GUESSED, Guess, write as write_guess
from s2t.intents import ASK
from s2t.jobs import JobCommands, label, option
from s2t.notes import paragraphs
from s2t.sinks import file, http, shell
from s2t.sinks.detector import Detector
from s2t.notes_app import APP as NOTES, NotesApp
from s2t.pages import Pages, page_title
from s2t.sinks.tracker import find_company, generic, section, titled
from s2t.sinks.notebook import EVERYTHING, Notebook, pretty, split_named, title as note_title
from s2t.sinks.review import Review, request as review_request, resume_name
from s2t.sinks.vim import GUESS as MODEL_GUESS, NAME as MODEL_SERVER, VimBot, instruction as vim_instruction
from s2t.sinks.vim_folder import VimFolder, beside, check as folder_check
from s2t.sinks.windows import TITLE, WINDOW_STAND_INS, NoWindows, Windows, find_window
from s2t.slots import World, with_applications

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))  # the repo: relative files: folders

SWITCHES = {"stop", "new_note", "paragraph", "dictation_on", "dictation_off", "yes", "no", "choose", "learn"}
ANSWERS = {"yes", "no", "choose"}  # the switches that answer the scribe, and so leave its "Did you mean ...?" open
NUMBERS = {w: i for i, w in enumerate("one two three four five six seven eight nine".split(), 1)}
ORDINALS = {w: i for i, w in enumerate("first second third fourth fifth sixth seventh eighth ninth".split(), 1)}
SAME_LINE = 1.0  # seconds: a line seen again (settled, then final, or resent after a reconnect) starts this close
RECORDINGS_KEPT = 8  # recordings whose lines' histories are kept (History): the one recording, and older ones finishing
OPEN_LINES = 3  # lines a command may take in all, the one it begins on included
WORDS_WAIT = 60  # seconds a question answered in words (a note's title) waits for the answer
FIRST_LINE = 8.0  # seconds: a recording's first line, which may have lost "computer" to the microphone starting late
COMPANIES_AGE = 60.0  # seconds: the tracker's companies, for the slot checks, are fetched again once this old
FILES_AGE = 60.0  # seconds: the files the slot checks look among are scanned again once this old (a second, in a thread)
WINDOWS_AGE = 15.0  # seconds: the open windows the window slot is checked against are listed again once this old
ITEMS = {"type": ("type", "dictation"), "vim_reply": ("vim", "reply"), "note_start": ("notebook", "take"),
         "note_save": ("notebook", "end")}  # the worker's own actions, as the usage log names them (s2t/usage.py)
SELF_COUNTED = {("notebook", "take"), ("notebook", "end")}  # commands counted as the worker action they queue
FILE_AUDIO = "the audio is a file"  # why a command isn't carried out, when it was said in a file (--input)
FILE_NOTEBOOK = ("add", "take", "end")  # with --file-commands notebook: the notebook's actions that only write a note
FILE_ITEMS = ("note_start", "note_save", "note_title")  # and the worker's own actions those queue


def join(held, text):
    """Held words and the next line's as one: Whisper's stop at the start of a line (". So") is left out."""
    return held + " " + text.strip().lstrip(".,;:!?… ")


def number(word):
    """1 for "one", "first", "1" or "1st", and so on to nine; None for anything else."""
    word = word.lower()
    if m := re.fullmatch(r"([1-9])(?:st|nd|rd|th)?", word):
        return int(m[1])
    return NUMBERS.get(word) or ORDINALS.get(word)


def wsl_path(windows_path):
    """A Windows path as this WSL sees it (D:\\work\\a.txt -> /mnt/d/work/a.txt)."""
    import subprocess
    try:
        return subprocess.run(["wslpath", "-u", windows_path], capture_output=True, text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return windows_path


def brief(text, most=60):
    return text if len(text) <= most else text[:most - 3].rstrip() + "..."


class History:
    """What was done with one recording's lines, each line known by when it starts in the recording. Times start at
    zero with every recording, so each recording has its own: a line of the next recording that starts as late as one
    of the last is another line. A reconnect to the live server keeps the recording, and so its history: a line it
    resends is still the line seen before."""

    def __init__(self):
        self.claimed = []  # (line start, phrase, rule, place in the line) of commands already acted on
        self.typed = []  # starts of lines typed in dictation mode
        self.answers = []  # starts of lines spent as answers in words (a note's title, vimBot's question)
        self.collected = {}  # line start -> [(the note or other collection it went into, its place there)]
        self.bare = []  # starts of lines taken as commands without the wake word (a recording's first)
        self.hinted = []  # starts of lines noted as a command said without the wake word, not run
        self.spotted = []  # starts of lines the spotter heard "computer" open while the server's words lacked it
        self.drops = []  # starts of lines whose passed-over commands are in the usage log


class Dispatcher(JobCommands):  # JobCommands: the tracker's task and message (s2t/jobs.py)
    ITEMS = ITEMS  # your own commands' mix-ins add the worker actions they queue (s2t/local_tools.py)

    def __init__(self, config, grammar, scribe):
        self.config, self.scribe = config, scribe
        self.grammar = copy.copy(grammar)  # its own, so its world is this scribe's
        self.grammar.world = self._world
        self.note = scribe.view.note
        args = getattr(scribe, "args", None)
        self.from_file = bool(getattr(args, "input", None))  # the audio is a file, not you: it gives no orders
        self.file_may = (getattr(args, "file_commands", None) or "none") if self.from_file else None  # or "notebook"
        self.windows = NoWindows(FILE_AUDIO) if self.from_file else Windows()  # a file never reaches Windows
        self.vim = VimBot(config.get("vim") or {})
        guess = (config.get("guess") or {}) if "guess" in config else {"enabled": False}  # off unless local.yaml has it
        self.guess = Guess(guess, self.vim.model_url)  # vimBot's model, for phrases nothing took
        if self.from_file:
            self.guess.on = False  # nor is that model asked what a file's words mean
        self._guess_declined = False  # you said no to starting vimBot's model for that: not offered again this run
        self.folder = VimFolder(config.get("vim") or {}, self.note, self._edit_saved, self._edit_closed, self._beside_scribe)
        self.jobs = local_tools.tracker(config)(config.get("tracker") or {})  # your own commands' client, else Tracker
        self.tracker_set_up = "tracker" in config  # local.yaml has its section: without it, it is never asked anything
        self.files = Files(config.get("files") or {}, root=ROOT)
        self.detector = Detector(config.get("detector") or {})
        self.review = Review(config.get("review") or {})
        self.current_file = None  # a Found (s2t/files.py) chosen by voice, for commands that take a file
        self.notebook = Notebook(config.get("notebook") or {})
        recordings = getattr(getattr(scribe, "args", None), "notes", None)  # the scribe's own notes folder
        self.notes_app = NotesApp(config.get("notebook") or {}, recordings)
        self.dictation = False
        self.result = ""  # vimBot's last command, for "type it"
        self.queue = asyncio.Queue()
        self.pending = 0  # actions queued or running
        self._idle = asyncio.Event()
        self._idle.set()
        self._histories = collections.OrderedDict()  # session -> its History, the latest used last
        self._acting = None  # the session whose line _act is acting on, for _via without one
        self._answer = None  # the future of a pending yes/no question
        self._choice = None  # the future of a pending numbered choice
        self._words = None  # the future of a pending question answered in words: a note's title (ask_words)
        self._reply_to = None  # vimBot's dialogue awaiting your next sentence
        self._taking = None  # the notebook note being dictated: its name, lines and their times, when it began
        self._open = None  # a command begun but not finished yet: its session, words so far, the lines held back
        self._last_unknown = ""  # the last wake-word phrase that was no command, for "computer, I meant ..." (_learn)
        self._traced = None  # the last consultation of vimBot's model (_guess): its trace, the words a correction of
        # it would save, and whether the trace is written yet (a correction said after that is a line of its own)
        self._commanded = 0  # commands acted on that aren't answers: a "Did you mean ...?" older than the latest is dropped
        self._confirming = False  # the question being asked is a "Did you mean ...?"
        self._undo = []  # (what the tracker commands changed, how to take it back), the latest last (s2t/jobs.py)
        self._outcome, self._error = "done", None  # how the worker's action in hand ended, for the usage log
        self._detector_users = 0  # AI checks under way, and their passages' scans not trashed yet: at 0 it stops
        self._detector_stopping = None  # the task stopping the detector, which a check begun meanwhile waits for
        self._companies = None  # the tracker's companies for the slot checks; None: not fetched, or it was down
        self._windows, self._windows_at, self._listing = None, float("-inf"), None  # the open windows, as last listed
        self._reading = None  # (seg, session) of the line being read: whether something was said before a command
        self._dictation_window = ""  # the window dictated lines go into, when one was named; "": the focused one
        self._companies_at = float("-inf")  # when they were fetched
        self._companies_on = False  # fetched only once the scribe asks (watch_companies): tests never reach a tracker
        self._fetching = None  # the task fetching them
        self._scanning = None  # the task scanning the files' folders for the slot checks (Files remembers the scan)

    # --- from the client, as speech arrives ---

    def settled(self, seg, session):
        """A line the speaker paused after: seg["wait"] says how long, in multiples of settle (1 without it). A
        command runs once the pause is as long as it waits for (_due), or on Enter (seg["enter"]), which also
        ends a command said across lines where it stands."""
        seg = self._woken(seg, session)
        self._reading = (seg, session)
        lines = self._history(session)
        if self._seen(lines.answers, seg):  # spent as an answer in words (ask_words, vimBot's question): nothing more
            return
        enter = seg.get("enter")
        level = float("inf") if enter else seg.get("wait", 1)
        pending = self._pending(session)
        if pending and self._continues(seg, session):  # this line may finish a command begun before it
            cmd, said = self._whole(pending, seg) if enter else self._best(pending, seg)
            if cmd and self._due(cmd, level):
                self._act({**seg, "start": pending["segs"][0]["start"], "text": said}, [cmd], session)
            return
        if level > 1 and not enter:
            self._act(seg, [c for c in self._commands(seg, session) if self._waits(c) and self._due(c, level)],
                      session)
            return
        cmds = self._commands(seg, session)
        rest = self.grammar.strip(seg["text"], cmds).strip()
        if self._asked_words() and not any("intent" not in c.rule for c in cmds) \
                and (said := self.grammar.said(seg["text"])):
            lines.answers.append(seg["start"])  # stays out of the note (final); a command by meaning is no bar
            self._words.set_result(said)
            return
        if self._reply_to and rest and not cmds:
            lines.answers.append(seg["start"])
            dialogue, self._reply_to = self._reply_to, None
            self._put(("vim_reply", dialogue, rest))
            return
        if self.dictation and rest and not self._seen(lines.typed, seg) and not self._said(cmds, "dictation_on"):
            lines.typed.append(seg["start"])
            self._put(("type", rest.lstrip(".,;:!?… ") + " ", self._dictation_window))  # the space keeps the next sentence apart
        self._collect(seg, rest, session)
        self._act(seg, [c for c in cmds if self._due(c, level)], session)

    def final(self, seg, session):
        """What this final line puts in the note, as segments: none, some of it, or lines held back before it too.
        A segment marked "command" shows a command as it was heard, and stays out of the note."""
        seg = self._woken(seg, session)
        self._reading = (seg, session)
        if self._seen(self._history(session).answers, seg):
            return []
        pending = self._pending(session)
        if pending is None:
            return self._line(seg, session)
        if not self._continues(seg, session):  # a command of its own follows what was held
            self._open = None
            return self._resolve(pending, session) + self._line(seg, session)
        cmd, said = self._best(pending, seg)
        pending["segs"].append(seg)
        pending["text"] = join(pending["text"], seg["text"])
        if cmd is not pending["cmd"]:  # this line completed, or went on with, a command still missing words
            pending.update(cmd=cmd, said=said, upto=len(pending["segs"]))
        started = {**seg, "start": pending["segs"][0]["start"], "text": pending["said"]}
        if seg.get("enter") or len(pending["segs"]) >= OPEN_LINES or \
                (cmd and (not self._waits(cmd) or self._acted(started, cmd, session))):
            self._open = None
            return self._resolve(pending, session, enter=seg.get("enter"))
        return []

    def _commands(self, seg, session):
        """The commands ending this line. A recording's first line is one without "computer" too, for the commands
        that can't be mistaken for speech (bare: true in actions.yaml): the word may have been said before the
        microphone was live. Any other line without it is speech, but one that says nothing but a command is noted
        (_unwoken)."""
        cmds = self.grammar.trailing(seg["text"])
        if cmds or self.grammar.find(seg["text"]):
            return cmds
        c = None if session.segments or seg["start"] > FIRST_LINE else self.grammar.bare(seg["text"])
        if c is None:
            self._unwoken(seg, session)
            return cmds
        lines = self._history(session)
        if not self._seen(lines.bare, seg):
            lines.bare.append(seg["start"])
            self.note(f'taken as "computer, {c.phrase}" although "computer" wasn\'t heard: the recording\'s first '
                      'line (speak after the beep: the microphone takes a moment)')
        return [c]

    def _lone(self, seg):
        """The command a line says on its own without the wake word (alone: in actions.yaml), which isn't run: "stop
        recording" at any time; an answer (alone: asked) only while the scribe waits for it. None for any other
        line."""
        c = None if self.grammar.find(seg["text"]) else self.grammar.alone(seg["text"])
        if c is None or (c.rule.get("alone") == "asked" and not self._asked(c.do)):
            return None
        return c

    def _unwoken(self, seg, session):
        """A line that says nothing but a command, without "computer", stays speech; the log says so, once, in case
        the wake word was forgotten, or the server wrote other words for it. Every command needs the wake word,
        answers and "stop recording" too."""
        c = self._lone(seg)
        hinted = self._history(session).hinted
        if c is None or self._seen(hinted, seg):
            return
        hinted.append(seg["start"])
        what, said = "taken as the answer" if c.rule.get("alone") == "asked" else "run", brief(c.phrase.lower())
        self.note(f'heard "{said}" without "computer", so not {what}: a command needs the wake word ("computer, '
                  f'{said}")')
        usage.record("unwoken", do=c.do, action=c.rule.get("action"))

    def _woken(self, seg, session):
        """The line as the commands read it: with "computer" put back where the spotter heard it open the line
        (seg["wake"], s2t/spotter.py) while the server's words lack it, if that makes a command (Grammar.woken), or
        a command said alone give or take two words (_lone), as the server writes them for "computer"; marked
        "woken". Otherwise the line as it came. Either way the log says so, once per line."""
        if seg.get("wake") is None or self.grammar.wakes(seg["text"]):
            return seg
        found = self.grammar.woken(seg["text"])
        if found is None and (lone := self._lone(seg)):
            found = (f" {self.grammar.wake_word.capitalize()}, {lone.phrase}.", None)
        spotted = self._history(session).spotted
        if not self._seen(spotted, seg):
            spotted.append(seg["start"])
            heard = brief(" ".join(seg["text"].split()))
            if found:
                self.note(f'heard "computer" in the audio, which the live server lost: "{heard}" read as '
                          f'"{brief(found[0].strip())}"')
            else:
                self.note(f'heard "computer" in the audio before "{heard}", which the live server lost, but no command '
                          'follows it, so the line stays as it was')
            usage.record("spotted", outcome="command" if found else "speech", replaced=found[1] if found else None)
        return {**seg, "text": found[0], "woken": True} if found else seg

    def _asked(self, do):
        """Whether the scribe waits for this answer: yes or no to a question, a number to a choice."""
        waiting = self._choice if do == "choose" else self._answer
        return bool(waiting and not waiting.done())

    def _pending(self, session):
        return self._open if self._open and self._open["session"] is session else None

    def _waits(self, c):
        """Whether a command waits for a longer pause, or Enter: it takes your words, unless its rule says
        wait: false; or it would ask "Did you mean ...?", and the sentence may not be over (a pause mid-sentence
        would ask about its first half, and the question would hold up the commands after it)."""
        return (c.free and c.rule.get("wait", True)) or c.unsure

    def _due(self, c, level):
        """Whether a command runs after a pause this long (in multiples of settle): one with a fixed phrase at
        once, one with your words after three times as long, and one still missing its words ("edit the
        clipboard" with no instruction yet) after four times."""
        return level >= (1 if not self._waits(c) else 4 if c.open_ended else 3)

    def _whole(self, pending, seg):
        """Enter: (the command everything held and this line make, and those words); failing that, the command
        the held words made on their own."""
        said = join(pending["text"], seg["text"])
        if (cmd := self.grammar.joined(said)):
            return cmd, said
        return pending["cmd"], pending["said"]

    def _best(self, pending, seg):
        """(the command the held words make with this line, and the words it was made from). A command still
        missing words takes the line in; one already whole takes it in too, as long as the line goes on with the
        same kind of command: "make the first line" / "lowercase" and "delete the line" / "so, the next topic"
        can't be told apart (Whisper writes a stop at the start of either next line), so within a command's wait
        the next words are its own, and Enter or the pause ends it. One that would ask first is read again with
        the rest of the sentence."""
        cmd, said = pending["cmd"], join(pending["text"], seg["text"])
        joined = self.grammar.joined(said)
        if joined and (cmd is None or cmd.open_ended or cmd.unsure or joined.rule is cmd.rule):
            return joined, said
        return cmd, pending["said"]

    def _continues(self, seg, session):
        """Whether this line may go on with the command begun before it: one is begun, and the line doesn't hold
        a command of its own, finished or begun, nor say one without the wake word after held words that make a
        command already ("Computer," / "Stop recording." is one command; after "computer, edit the clipboard",
        "stop recording" isn't its instruction but a line of its own, noted as a command without the wake word)."""
        pending = self._pending(session)
        return bool(pending and not self.grammar.trailing(seg["text"]) and self.grammar.opening(seg["text"]) is None
                    and (pending["cmd"] is None or self._lone(seg) is None))

    def _line(self, seg, session):
        """A final line on its own: its commands acted on and kept out of the note, and a command it begins, or
        ends with but that may take more words, held back for the lines after it."""
        cmds = self._commands(seg, session)
        paragraph = lambda c: " New paragraph." if c.do == "paragraph" else ""  # noqa: E731
        last = cmds[-1] if cmds else None
        head = seg["text"]
        if last and self._waits(last) and not seg.get("enter") and not self._acted(seg, last, session):
            cmds = cmds[:-1]
            head, tail = seg["text"][:last.span[0]], seg["text"][last.span[0]:]
            self._hold(seg, tail, session, last)
        self._collect(seg, self.grammar.strip(head, cmds).strip(), session)  # a line that never settled
        self._act(seg, cmds, session)
        text = self.grammar.strip(head, cmds, paragraph)
        at = None if cmds or self._pending(session) else self.grammar.opening(text)
        whole = None
        if at is not None and seg.get("enter"):  # Enter ends the command here: the words so far, whole, if they make one
            said = text[at:]
            if (whole := self.grammar.joined(said)):
                self._act({**seg, "text": said}, [whole], session)
                text = text[:at]
            else:
                self._not_a_command(said, seg, session)
        elif at is not None:
            self._hold(seg, text[at:], session)
            text = text[:at]
        self._dropped(seg, session)
        out = [{**seg, "text": text}] if text.strip() else []
        out += [self._shown(seg, seg["text"][c.span[0]:c.span[1]], c.unsure) for c in cmds if c.do != "paragraph"]
        return out + ([self._shown(seg, said, whole.unsure)] if whole else [])

    def _hold(self, seg, said, session, cmd=None):
        """cmd: the command the words make already, when known (one taken without the wake word can't be found
        again from the words alone)."""
        cmd = cmd or self.grammar.joined(said)
        self._open = {"session": session, "segs": [{**seg, "text": said}], "text": said.strip(), "cmd": cmd,
                      "said": said.strip() if cmd else "", "upto": 1 if cmd else 0}

    def _resolve(self, held, session, enter=False):
        """Held words no more lines will join, for the note: the command they make runs, and words after a command
        already whole go into the note as speech; with Enter, everything held is the command if it makes one."""
        segs, first = held["segs"], held["segs"][0]["start"]
        if enter and (whole := self.grammar.joined(held["text"])):
            self._act({**segs[-1], "start": first, "text": held["text"]}, [whole], session)
            return [self._shown({**segs[-1], "start": first}, held["text"], whole.unsure)]
        if held["cmd"] is None:
            if not held.get("noted"):
                self._not_a_command(held["text"], segs[0], session)
            return self._speech(segs, session)
        made = segs[held["upto"] - 1]
        self._act({**made, "start": first, "text": held["said"]}, [held["cmd"]], session)
        return [self._shown({**made, "start": first}, held["said"], held["cmd"].unsure)] + \
            self._speech(segs[held["upto"]:], session)

    def _speech(self, segs, session):
        """Held lines that turned out to be speech: into a note being taken, if one is, like any other line."""
        for seg in segs:
            self._collect(seg, seg["text"].strip(), session)
        return segs

    def _shown(self, seg, said, unsure=False):
        said = said.strip().lstrip(".,;:!?… ")  # Whisper sometimes starts a line with the last one's stop
        return {"start": seg["start"], "end": seg["end"], "speaker": seg.get("speaker", 1), "text": " " + said,
                "command": True, "unsure": unsure}

    def _not_a_command(self, said, seg=None, session=None):
        """Words after the wake word that no rule and no example took. They stay in the note; vimBot's model is asked
        what they mean, in the worker's turn (_guess), when it may be; otherwise they are no command, said so here.
        Words read as a command of a tool of the author's own that isn't set up here (Grammar.not_set_up) are as any
        others the scribe doesn't know, but the model isn't asked about them; the nearest command named is one set up
        here."""
        said = " ".join(said.split())
        self._last_unknown = said
        intents = self.grammar.intents
        near = intents.nearest(said, 1) if intents and intents.ready else []
        usage.record("unknown", near=near[0][0] if near else None, score=round(near[0][1], 2) if near else None)
        if seg is not None and session is not None and self.guess.on and intents and intents.ready \
                and not self.grammar.not_set_up(said):
            last = session.segments[-1] if session.segments else {**seg, "text": ""}  # the speech before the words
            self._put(("guess", said, near, seg, session, self._commanded, last))
            return
        self._say_unknown(said, near)

    def _say_unknown(self, said, near, aside=""):
        intents = self.grammar.intents
        nearest = f' Nearest by meaning: "{intents.label(near[0][0])}" at {near[0][1]:.2f}.' if near else ""
        aside = f" ({aside})" if aside else ""
        teach = "" if self.from_file else (' Say "computer, that was: <the command>" to teach it, e.g. "computer, that '
                                           'was: copy that"')
        self.note(f'heard "{said}", which is no command I know{aside}, so it stays in the note.{nearest}{teach}')

    def holding(self, session):
        """The words of a command begun but not finished, for the screen."""
        pending = self._pending(session)
        return pending["text"] if pending else ""

    def release(self, session):
        """The recording ended: what is held is resolved now, the note gets the rest."""
        pending, self._open = self._pending(session), None if self._pending(session) else self._open
        return self._resolve(pending, session) if pending else []

    def key(self, ch):
        if self._answer and not self._answer.done() and ch.lower() in ("y", "n"):
            self._answer.set_result(ch.lower() == "y")
        elif self._choice and not self._choice.done() and ch.isdigit() and ch != "0":
            self._choice.set_result(int(ch))

    def stopped(self):
        """The recording ended: a note still being taken is saved; a title asked for isn't waited for."""
        if self._asked_words():
            self.note("the recording stopped, so no note was started")
            self._words.set_result(None)
        if self._taking:
            self.note("the recording stopped, so the note is saved now")
            self._end_taking()

    # --- acting ---

    def _collect(self, seg, rest, session):
        """A line said while a note is taken (or anything else collects lines: _collectors) goes into it; the same
        line of the same recording again (settled early, then final) replaces its words there with the newer ones."""
        line = " ".join(rest.split()).lstrip(".,;:!?… ")  # Whisper sometimes starts a line with the last one's stop
        if not line:
            return
        line = line[:1].upper() + line[1:]
        collected = self._history(session).collected
        seen = next((start for start in collected if abs(start - seg["start"]) < SAME_LINE), None)
        if seen is not None:
            for into, k in collected[seen]:
                if any(into is open_ for open_ in self._collectors()):  # still open
                    into["lines"][k] = line
            return
        places = []
        for into in self._collectors():
            if into:
                places.append((into, len(into["lines"])))
                into["lines"].append(line)
                into.setdefault("times", []).append((seg["start"], seg.get("end", seg["start"])))
        if places:
            collected[seg["start"]] = places

    def _act(self, seg, cmds, session):
        """session: the note this line belongs to, which may already be finishing while the next one records.
        "The speech before" a command is the line's own words before it, or else the note's last segment."""
        before = seg["text"][:cmds[0].span[0]].strip() if cmds else ""
        if re.search(r"\w", before):
            last = {**seg, "text": before}
        else:
            last = session.segments[-1] if session.segments else {**seg, "text": ""}
        self._acting = session
        for c in cmds:
            if self._acted(seg, c, session):
                continue  # this line's command, seen before: perhaps with its last words heard differently
            self._history(session).claimed.append((seg["start"], c.phrase.lower(), c.rule, c.span[0]))
            barred = self._from_a_file(c)
            self.scribe.publish({"type": "command", "do": c.do, "phrase": c.phrase, "score": c.score,
                                 "unsure": c.unsure, **({"run": False} if barred else {})})
            if barred:  # said in a file: shown as it was heard, and that is all
                self.note(f'"computer, {brief(c.phrase)}" is shown, not run: {barred}')
                usage.record("command", do=c.do, action=c.rule.get("action"), via=self._via(c, seg, session),
                             outcome="refused")
                continue
            if c.do not in ANSWERS:
                self._supersede(c)
            if c.refused:  # a slot names what doesn't exist, and no other reading fits (s2t/slots.py)
                self.note(f'"computer, {brief(c.phrase)}": {c.refused}, so nothing was done')
                usage.record("command", do=c.do, action=c.rule.get("action"), via=self._via(c, seg, session),
                             outcome="refused")
                continue
            if c.why and not c.choices:  # its slots made it this command rather than the rules' first reading
                self.note(f'read as "computer, {self._label(c)}" ({c.why})')
                usage.record("reread", do=c.do, action=c.rule.get("action"), instead=c.instead)
            if c.unsure:  # matched by meaning, not nearly enough, or several readings fit: ask first
                self._put(("confirm", c, last, seg, session, self._commanded))
            elif not self._begin(c, seg, session):
                if self._asked("yes") or self._asked("choose"):
                    self.note(f'"computer, {brief(c.phrase)}" runs once the question above is answered')
                self._put(("command", c, last, seg, session))

    def _from_a_file(self, c):
        """Why a command isn't carried out when the audio is a file (--input), or None when it is carried out: always,
        for the microphone. A file is not you, so what it says is shown and no more, except "new paragraph", which is
        only the note's own punctuation, and, when the scribe was told a file may write notes (--file-commands
        notebook), the notebook's commands that do just that (FILE_NOTEBOOK), into the folder --notebook names. One of
        those that would ask first isn't run either: a file can't answer."""
        if not self.from_file or c.do == "paragraph":
            return None
        if self.file_may == "notebook" and c.do == "notebook" and c.rule.get("action", "add") in FILE_NOTEBOOK:
            return f"it would ask first, and {FILE_AUDIO}, which can't answer" if c.unsure else None
        return f"{FILE_AUDIO}, which gives no orders"

    def _file_item(self, item):
        """Whether a file's audio may queue this work: none, unless it may write notes; then the notebook's writing
        commands and what they queue."""
        if self.file_may != "notebook":
            return False
        return item[0] in FILE_ITEMS or (item[0] == "command" and self._from_a_file(item[1]) is None)

    def _begin(self, c, seg, session):
        """Do what a command does at once: a switch, or a note beginning or ending. False for any other command,
        which runs in its turn (_command); your own commands' mix-ins may take theirs first."""
        if c.do in SWITCHES:
            if c.do == "paragraph" and self._taking:  # a paragraph mark for the note being taken too
                self._taking["lines"].append("New paragraph.")
                self._taking["times"].append((seg["start"], seg.get("end", seg["start"])))
            usage.record("command", do=c.do, action=c.rule.get("action"), via=self._via(c, seg, session))
            self._switch(c)
        elif c.do == "notebook" and c.rule.get("action") in ("take", "end"):
            self._take_or_end(c, session)
        else:
            return False
        return True

    def _label(self, c):
        slots = self.grammar.slots
        return slots.label(c) if slots else c.rule.get("label", c.do)

    def _supersede(self, c):
        """A command that isn't an answer drops a "Did you mean ...?" still open, asked, queued or held for the rest of
        its sentence: you went on to say something else."""
        self._commanded += 1
        held = self._open
        if held and held["cmd"] is not None and held["cmd"] is not c and held["cmd"].unsure:
            held.update(cmd=None, said="", upto=0, noted=True)  # its lines go into the note as speech
        if self._confirming and self._asked("yes"):
            self.note(f'not waiting for that answer any more: "computer, {brief(c.phrase)}" came after it')
            self._answer.set_result(None)
        elif self._confirming and self._asked("choose"):  # which reading was meant (_choose_reading)
            self.note(f'not waiting for that choice any more: "computer, {brief(c.phrase)}" came after it')
            self._choice.set_result(None)
        elif self._asked_words():  # a note's title (_note_title)
            self.note(f'not waiting for the title any more: "computer, {brief(c.phrase)}" came after it')
            self._words.set_result(None)

    def _acted(self, seg, c, session):
        """Whether this command of this line of this recording has run already: the same words, or the same command
        at the same place (a rule's, or one matched by meaning, whose rule is made anew each time): a line read once as
        it settles and again, its words heard a little differently, as it turns final runs its command once, and so
        does a line a reconnect resends. The same words at the same time of another recording are another command."""
        does = (c.rule.get("do"), c.rule.get("action"))
        return any(abs(start - seg["start"]) < SAME_LINE
                   and (phrase == c.phrase.lower()
                        or ((rule is c.rule or (rule.get("do"), rule.get("action")) == does) and abs(at - c.span[0]) <= 3))
                   for start, phrase, rule, at in self._history(session).claimed)

    async def _confirm(self, c, last, seg, session, commanded, by=None, trace=None):
        """A command matched by meaning but not nearly enough, or picked by vimBot's model (by="model"): it runs only
        on your yes, and only after it has run are you asked whether to save the words as a way to say it
        (_offer_to_save), so the yes is to running it and nothing comes between. If it wasn't what you meant,
        "computer, I meant <the command>" (or "that was: ...") saves the words as that one, and "no, I meant ..." is
        both. commanded: the count of commands when it was queued; one said since drops the question (_supersede).
        trace: what happened, for the model's trace (s2t/guess.py). True when it ran."""
        trace = {} if trace is None else trace
        if c.choices:
            return await self._choose_reading(c, last, seg, session, commanded, by, trace)
        label = c.labels[0] if c.labels else self._label(c)
        self._last_unknown = c.phrase  # what "computer, I meant ..." saves, said instead of an answer or after a no
        if commanded != self._commanded:
            self.note(f'not asking whether you meant "computer, {label}", since a command came after it; the words go '
                      'into the note')
            yes = None
        else:
            if by == "model":
                question = f'Run "computer, {label}" for "{brief(c.phrase)}"? (vimBot\'s model\'s pick)'
            else:
                question = f'Did you mean "computer, {label}"? ' + (f"({c.why})" if c.long else
                                                                     f"(matched at {c.score:.2f})")
            self._confirming = True
            try:
                yes = await self.ask(question)
            finally:
                self._confirming = False
            if not yes:
                if by != "model":
                    said = "not done; the words go into the note"
                elif yes is False:
                    said = "not run: you said no"
                else:  # no answer in time, or a command said instead ("computer, I meant ..." among them)
                    said = "not run: a command came after it" if commanded != self._commanded else "not run: no answer"
                self.note(said + self._another(c.phrase))
        answer = {True: "yes", False: "no"}.get(yes) or ("superseded" if commanded != self._commanded else "none")
        trace["run"] = answer
        usage.record("asked", do=c.do, action=c.rule.get("action"), intent=c.rule.get("intent"), kind=by,
                     score=round(c.score, 2), answer=answer)
        if not yes:
            self._did("unconfirmed")
            if by != "model":  # words the model was asked about are in the note already, as no command's words are
                session.add({k: v for k, v in seg.items() if k in ("start", "end", "speaker", "text", "language")})
            return False
        await self._run_confirmed(c, label, last, seg, session, by, trace)
        return True

    async def _choose_reading(self, c, last, seg, session, commanded, by=None, trace=None):
        """Several readings of the phrase fit its words (s2t/slots.py): the one you pick runs, and then you are asked
        whether to save the words for it (when it is an intent's), so they read so next time. True when one ran."""
        trace = {} if trace is None else trace
        superseded = commanded != self._commanded
        picked = None
        self._last_unknown = c.phrase
        if superseded:
            self.note("not asking which command you meant, since a command came after it; the words go into the note")
        else:
            self._confirming = True
            try:
                picked = await self.choose(f'Which did you mean by "computer, {brief(c.phrase)}"? ({c.why})', c.labels)
            finally:
                self._confirming = False
        trace["run"] = "superseded" if superseded else "none" if picked is None else f"picked {picked + 1}"
        usage.record("asked", do=c.do, action=c.rule.get("action"), kind="which",
                     answer="superseded" if superseded else "none" if picked is None else str(picked + 1))
        if picked is None:
            if not superseded:
                self.note("not done; the words go into the note" + self._another(c.phrase))
            self._did("unconfirmed")
            if by != "model":
                session.add({k: v for k, v in seg.items() if k in ("start", "end", "speaker", "text", "language")})
            return False
        await self._run_confirmed(c.choices[picked], c.labels[picked], last, seg, session, by, trace)
        return True

    async def _run_confirmed(self, c, label, last, seg, session, by, trace):
        """A command you said yes to: it runs, then you are asked whether to save its words. When it fails, that is
        said and traced, and nothing is asked."""
        if by == "model":
            self.note(f'running "computer, {label}", since you said yes to vimBot\'s model\'s pick')
        trace["ran"] = True
        try:
            if not self._begin(c, seg, session):  # a switch, or a note beginning or ending, as said outright
                await self._command(c, last, seg, session)
        except Exception as e:  # noqa: BLE001  said here, in the command's own words, rather than as the worker's
            self._did("failed", e)
            self.note(f'"computer, {label}" failed: {e}')
        trace["outcome"] = self._outcome
        if self._error:
            trace["failure"] = self._error
        if self._outcome != "failed":
            await self._offer_to_save(c.phrase, c.rule.get("intent"), by, trace)

    def _another(self, phrase):
        """After a no: how to save the words as the command that was meant, unless "computer, I meant ..." (or
        "that was: ...") has saved them already, said instead of the answer."""
        if self._last_unknown != phrase:
            return ""
        return f'. If you meant another command, say "computer, I meant <the command>" and "{brief(phrase)}" is ' \
               'saved as a way to say that one'

    async def _offer_to_save(self, phrase, name, by=None, trace=None):
        """Whether to keep the words as a way to say the command you confirmed: nothing is learned without a yes, and
        the question says what saving does. Not asked when they are one of its examples already; a caution when they
        are near another command's examples too, since saving them draws such phrases toward this one."""
        trace = {} if trace is None else trace
        intents = self.grammar.intents
        if not name or intents is None or not intents.ready:
            return
        if intents.knows(phrase, name):
            trace["save"] = "known already"
            return
        near = self._near_other(phrase, name)
        caution = f'; careful: they are near "computer, {near[0]}" too ({near[1]:.2f})' if near else ""
        then = "next time those words run it without a question" + (", and without vimBot's model" if by == "model"
                                                                      else "")
        before = self._commanded
        self._confirming = True
        try:
            yes = await self.ask(f'Save "{brief(phrase)}" as a way to say "computer, {intents.label(name)}"? Then '
                                 f"{then}{caution}")
        finally:
            self._confirming = False
        superseded = yes is None and self._commanded != before  # a command said instead: _supersede said so
        trace["save"] = "superseded" if superseded else {True: "yes", False: "no"}.get(yes, "none")
        usage.record("asked", intent=name, kind="save", answer=trace["save"])
        if yes:
            trace["saved"] = self._learned(phrase, name)
        elif not superseded:
            self.note(f'"{brief(phrase)}" not saved')

    def _near_other(self, phrase, name):
        """(label, score) of the nearest other command, when the words are as near its examples as a match by
        meaning that asks (ASK); else None."""
        intents = self.grammar.intents
        for other, _, score in intents.examples_near(phrase, k=3):
            if other != name:
                return (intents.label(other), score) if score >= ASK else None
        return None

    def _learned(self, phrase, name):
        """Whether the words were added as an example of the command (intents.local.yaml)."""
        intents = self.grammar.intents
        if name and intents and intents.learn(phrase, name):
            self.note(f'learned "{phrase}" as "{intents.label(name)}" (intents.local.yaml)')
            usage.record("learned", intent=name)
            return True
        return False

    def _learn(self, said, phrase=None):
        """"computer, I meant <command>" or "computer, that was: <command>" (said: the words naming the command;
        phrase: the correction as heard, for the trace): the last unrecognized phrase is an example of that command.
        That phrase may still be held (in case more words were to follow it), since this correction came right after
        it. A correction of words vimBot's model was asked about goes into its trace (_trace_correction)."""
        intents = self.grammar.intents
        held = self._open if self._open and self._open["cmd"] is None else None
        unknown = self._last_unknown or (held["text"] if held else "")
        if not (intents and intents.ready):
            self.note("commands by meaning aren't loaded, so nothing can be learned")
        elif not unknown:
            self.note("nothing to correct: no unrecognized command before this")
        elif not (name := intents.find_intent(said)):
            self.note(f'no command is called "{said}"')
            self._trace_correction(unknown, said, phrase, None, False)
        else:
            near = self._near_other(unknown, name)
            saved = self._learned(unknown, name)
            if not saved:
                self.note(f'"{brief(unknown)}" not saved: it is a way to say "computer, {intents.label(name)}" already')
            if near:
                self.note(f'careful: "{brief(unknown)}" is near "computer, {near[0]}" too ({near[1]:.2f}), so phrases '
                          'like it may now be taken this way')
            self._trace_correction(unknown, said, phrase, name, saved, near)
            self._last_unknown = ""
            if held:
                held["noted"] = True  # into the note as speech, without the "no command" line: it is one now

    def _trace_correction(self, unknown, said, phrase, name, saved, near=None):
        """A correction of the words vimBot's model was last asked about (or would have been: not running, declined)
        goes into that consultation's trace: into its entry while its question is still open ("I meant ..." said
        instead of an answer), else as a line of its own, {"of": its id, "corrected": ...}, which s2t/guess.py reads
        back into the entry. Other corrections aren't the model's, and stay out of it."""
        traced = self._traced
        if not traced or unknown not in traced["phrases"]:
            return
        entry = {"t": datetime.datetime.now().isoformat(timespec="seconds"), "said": phrase, "named": said,
                 "intent": name}
        if name:
            entry.update(label=self.grammar.intents.label(name), saved=saved)
        if near:
            entry["near"] = [near[0], round(near[1], 2)]
        trace = traced["trace"]
        if not traced["written"]:
            trace.setdefault("corrected", []).append(entry)  # written with it, and said then ("traced in ...")
            return
        write_guess({"of": trace["id"], "corrected": entry}, self.guess.trace)
        if trace.get("asked"):
            self.note(f"traced in {pretty(self.guess.trace)}, with what vimBot's model was asked (python -m s2t.guess "
                      "shows it)")

    # --- a phrase no command matched, asked of vimBot's model (s2t/guess.py) ---

    async def _guess(self, said, near, seg, session, commanded, last):
        """vimBot's model, asked which command the words mean, when it runs (or you agree to start it). Each step is
        said as it happens: what it is asked, what it picked, then "Run ...?"; nothing runs without your yes. All of
        it, and what came of it, goes into the trace (s2t/guess.py: guess: trace:, `python -m s2t.guess`). With no
        pick the words are no command, as before; a command said meanwhile drops the question (_supersede)."""
        words = self.grammar.said(said) or said
        trace = {"id": os.urandom(4).hex(), "t": datetime.datetime.now().isoformat(timespec="seconds"),
                 "session": getattr(session, "name", None), "at": round(float(seg.get("start", 0.0)), 1), "heard": said,
                 "words": words, "nearest": [[n, round(s, 2)] for n, s in near], "asked": False}
        traced = self._traced = {"trace": trace, "phrases": {said, words}, "written": False}  # for "I meant ..."
        try:
            await self._guessing(said, words, near, seg, session, commanded, last, trace)
        finally:
            write_guess(trace, self.guess.trace)
            traced["written"] = True
            if trace["asked"]:
                self.note(f"traced in {pretty(self.guess.trace)} (python -m s2t.guess shows it)")

    async def _guessing(self, said, words, near, seg, session, commanded, last, trace):
        ready, aside = await self._guess_ready()
        if not ready or commanded != self._commanded:  # not to be asked; or you went on to another command
            trace["why"] = aside or ("a command came after it" if ready else "off")
            self._say_unknown(said, near, aside)
            return
        intents = self.grammar.intents
        count = sum(1 for name in intents.intents if name not in NOT_GUESSED and name not in intents.unset)
        nearest = f' (nearest by meaning: "{intents.label(near[0][0])}", {near[0][1]:.2f})' if near else ""
        self.note(f'no command matched "{brief(words)}"{nearest}: asking vimBot\'s model to pick one of the {count} '
                  "commands, or none")
        trace["asked"] = True
        try:
            got = await self.guess.pick(words, intents)
        except Exception as e:  # noqa: BLE001  its server stopped, or answered nonsense: no command, as before
            trace["error"] = f"{type(e).__name__}: {e}"[:200]
            usage.record("guessed", outcome="failed", error=type(e).__name__)
            self._say_unknown(said, near, f"vimBot's model couldn't be asked ({e})")
            return
        trace.update(model=got["model"], seconds=round(got["seconds"], 2), offered=got["offered"],
                     nearest=got["nearest"], pick=got["name"], answer=got["answer"], prompt=got["prompt"])
        if self.vim.started_model:
            self.vim.last_used = time.monotonic()  # a use of it, for the offer to stop it after idle_minutes
        usage.record("guessed", intent=got["name"] or "none", seconds=round(got["seconds"], 1))
        c = self.grammar.guessed(got["name"], words) if got["name"] else None
        if c is not None and self._traced and self._traced["trace"] is trace:
            self._traced["phrases"].add(c.phrase)  # the words "I meant ..." saves once "Run ...?" is asked (_confirm)
        if c is None:
            self._say_unknown(said, near, f"vimBot's model ({got['model']}) picked none of them, in "
                                          f"{got['seconds']:.1f} s")
            return
        label = c.labels[0] if c.labels else self._label(c)
        trace["label"] = label
        if c.refused:
            trace["refused"] = c.refused
            self.note(f'vimBot\'s model picked "computer, {label}", but {c.refused}, so nothing was done')
            return
        self.note(f'vimBot\'s model ({got["model"]}) picked "computer, {label}" ({got["name"]}) in {got["seconds"]:.1f} '
                  "s; nothing runs without your yes")
        began = time.monotonic()
        if await self._confirm(c, last, seg, session, commanded, by="model", trace=trace):
            usage.record("command", do=c.do, action=c.rule.get("action"), via="model", outcome=self._outcome,
                         error=self._error, seconds=round(time.monotonic() - began, 1))

    async def _guess_ready(self):
        """(whether vimBot's model can be asked, why not): it is up, or it isn't and you agree to start it, asked
        until you say no, then not again while this scribe runs."""
        if not self.guess.on:
            return False, ""
        if await self.vim.model_up():
            return True, ""
        if self.vim.starting:
            return False, "vimBot's model is still starting, so it wasn't asked"
        if self._guess_declined:
            return False, "vimBot's model isn't running, so it wasn't asked"
        idle = (self.config.get("vim") or {}).get("idle_minutes", 10)
        yes = await self.ask("That is no command I know. Start vimBot's model, to ask it what you meant? It takes about "
                             f"13.5 GB of GPU memory, {launch.heads_up(MODEL_SERVER, guess=MODEL_GUESS)}; you are asked "
                             f"about stopping it after {idle:g} minutes unused")
        if yes is False:  # a no: not offered again; no answer (or another question open) asks again next time
            self._guess_declined = True
            return False, "vimBot's model isn't running, so it wasn't asked; not offered again while this scribe runs"
        if not yes:
            return False, "vimBot's model isn't running, so it wasn't asked"
        try:
            await self.vim.start_model(self.note)
        except RuntimeError as e:
            return False, f"vimBot's model didn't start ({e})"
        return True, ""

    def _switch(self, c):
        if self.from_file:  # the second lock (_act holds the first): a file flips no switch, answers nothing, teaches
            return  # nothing
        if c.do == "learn":
            self._learn(c.args.get("text", ""), c.phrase)
        elif c.do == "stop":
            self.scribe.later(self.scribe.stop('heard "stop recording"'))
        elif c.do == "new_note":
            self.scribe.later(self.scribe.new_note())
        elif c.do in ("dictation_on", "dictation_off"):
            self.set_dictation(c.do == "dictation_on", c.args.get("window", ""))
        elif c.do in ("yes", "no") and self._answer and not self._answer.done():
            self._answer.set_result(c.do == "yes")
        elif c.do == "choose" and self._choice and not self._choice.done() and number(c.args.get("n", "")):
            self._choice.set_result(number(c.args["n"]))

    def _take_or_end(self, c, session):
        """"Computer, take notes on <name>": what is said from here on is collected for that note, until "computer,
        end the note", which with no note being taken ends the recording instead (the recording is the note then).
        "Computer, new note" with no name asks for the title first, in the worker's turn (_note_title)."""
        if c.rule.get("action") == "take":
            name = (c.args.get("name") or c.args.get("text", "")).strip(" ,.;:")
            if name:
                self._start_taking(name, session)
            else:
                self._put(("note_title", session))
        elif self._taking:
            self._end_taking()
        elif self.from_file:  # a file doesn't end its own recording
            self.note('no note is being taken, so "end the note" does nothing here')
        else:
            self.note('no note is being taken ("computer, take notes on <name>" starts one), so this ends the '
                      'recording')
            self.scribe.later(self.scribe.stop('heard "end the note"'))

    def _start_taking(self, name, session):
        if self._taking:
            self._end_taking()
        self._taking = {"name": name, "lines": [], "times": [], "pause": session.pause,
                        "since": datetime.datetime.now()}
        self._put(("note_start", self._taking))

    def _end_taking(self):
        state, self._taking = self._taking, None
        self._put(("note_save", state))

    def set_dictation(self, on, window=""):
        """window: the one dictated lines go into ("type what I say into Notepad"), brought to the front before each;
        "" (or "the window"): the focused window, as before."""
        window = "" if WINDOW_STAND_INS.fullmatch(window.strip(" ,.;:!?")) else window.strip(" ,.;:!?")
        if on and self.from_file:  # whoever asks (a line, the control API): a file's words are typed nowhere
            self.note(f"dictation mode stays off: {FILE_AUDIO}")
            return
        if on != self.dictation or (on and window != self._dictation_window):
            self.dictation, self._dictation_window = on, window if on else ""
            self.note(("dictation mode on: what you say is typed into " + (f'"{window}"' if window else "the focused window"))
                      if on else "dictation mode off")

    async def _type_into(self, named, text, into=""):
        """Type into the window named ("type hello world into Notepad"), brought to the front first, else into the
        focused window. The slot check (s2t/slots.py) found the window in the last listing, or couldn't rule it out
        (the window may be newer than the listing): looked for again here, and when no open window is called that,
        the words were part of what to type ("type I walked into the room"), typed as said; for a dictated line, or
        "type it into Notepad", nothing is typed then. A window Windows keeps behind gets nothing typed either: its
        taskbar button flashes instead."""
        named = named.strip(" ,.;:!?")
        if named and not WINDOW_STAND_INS.fullmatch(named):
            window = find_window(named, await self.windows.list())
            if window is None and into:
                text = f"{text} {into} {named}"
                self.note(f'no open window is called "{brief(named)}", so the words were typed as said')
            elif window is None:
                self.note(f'no open window is called "{brief(named)}", so nothing was typed')
                self._did("nothing")
                return
            elif not await self.windows.front(window):
                self.note(f'Windows kept "{brief(window["title"])}" behind, so nothing was typed (its taskbar button '
                          "flashes: click it)")
                self._did("nothing")
                return
        await self.windows.type(text)

    async def ask(self, question, timeout=60):
        """True or False from you, or None if nobody answered in time (or another question is still open). A file
        is never asked: it could say yes to what it asked for."""
        if self.from_file:
            return self._not_asked(question)
        if self._answer and not self._answer.done():
            return None
        self._answer = asyncio.get_running_loop().create_future()
        how = 'say "computer, yes" or "computer, no", or press y or n' if self.scribe.recording else "press y or n"
        self.note(f"{question} ({how})")
        try:
            return await asyncio.wait_for(asyncio.shield(self._answer), timeout)
        except asyncio.TimeoutError:
            self.note("no answer, so no")
            return None
        finally:
            self._answer = None

    async def choose(self, question, options, timeout=60):
        """The index of the option you pick, or None if nobody answered in time (or another choice is open); a
        file is never asked."""
        if self.from_file:
            return self._not_asked(question)
        if self._choice and not self._choice.done():
            return None
        self._choice = asyncio.get_running_loop().create_future()
        how = 'say "computer, one", "computer, two", ... or press the number' if self.scribe.recording \
            else "press the number"
        self.note(f"{question}  " + "  ".join(f"{i}. {o}" for i, o in enumerate(options, 1)) + f"  ({how})")
        try:
            picked = await asyncio.wait_for(asyncio.shield(self._choice), timeout)
        except asyncio.TimeoutError:
            self.note("no answer")
            return None
        finally:
            self._choice = None
        if picked is None:  # given up: a newer command came (_supersede)
            return None
        if 1 <= picked <= len(options):
            return picked - 1
        self.note(f"there is no number {picked}")
        return None

    async def ask_words(self, question, timeout=None):
        """Your words in answer: the next line said after "computer" that the rules make no command of (Grammar.said;
        a command by meaning is no bar, since a title may sound like one). None if nobody answered in time
        (WORDS_WAIT), the recording stopped, a newer command came (_supersede), or another such question waits; a file
        is never asked."""
        if self.from_file:
            return self._not_asked(question)
        if self._asked_words():
            return None
        self._words = asyncio.get_running_loop().create_future()
        self.note(f'{question} (say "computer," and then the words)')
        try:
            return await asyncio.wait_for(asyncio.shield(self._words), timeout or WORDS_WAIT)
        except asyncio.TimeoutError:
            self.note("no answer")
            return None
        finally:
            self._words = None

    def _not_asked(self, question):
        self.note(f'not asked, since {FILE_AUDIO}, which can\'t answer: "{brief(question, 80)}"')
        return None

    def _asked_words(self):
        return bool(self._words and not self._words.done())

    async def _note_title(self, session):
        """"Computer, new note" with no title (_take_or_end): the text note is called what you say next."""
        if not self.scribe.recording:
            self.note("the recording has stopped, so no note was started")
            return
        name = await self.ask_words("What should the text note be called?")
        usage.record("asked", do="notebook", action="take", kind="title", answer="said" if name else "none")
        if name:
            self._start_taking(name, session)

    def _put(self, item):
        if self.from_file and not self._file_item(item):  # the second lock, whatever queued it (a mix-in of yours, say)
            self.note(f'{item[0].replace("_", " ")}: not run, since {FILE_AUDIO}')
            return
        self.pending += 1
        self._idle.clear()
        self.queue.put_nowait(item)

    async def drain(self):
        """Until every queued action has run."""
        await self._idle.wait()

    async def run(self):
        """The worker: queued actions, one at a time."""
        while True:
            item = await self.queue.get()
            self._outcome, self._error, began = "done", None, time.monotonic()
            try:
                if item[0] == "type":  # a dictated line, into the window named when dictation began, else the focused one
                    await self._type_into(item[2], item[1])
                elif item[0] == "vim_reply":
                    self._aim_vim()
                    await self._vim_result(await self.vim.reply(item[1], item[2]))
                elif item[0] == "note_start":
                    await self._note_start(item[1])
                elif item[0] == "note_save":
                    await self._note_save(item[1])
                elif item[0] == "note_title":
                    await self._note_title(item[1])
                elif item[0] == "confirm":
                    await self._confirm(*item[1:])
                elif item[0] == "guess":
                    await self._guess(*item[1:])
                elif item[0] != "command":
                    await self._other_item(item)
                else:
                    await self._command(*item[1:])
            except Exception as e:  # one failed command must not stop the next
                self._did("failed", e)
                what = item[1].do if item[0] == "command" else item[0].replace("_", " ")
                self.note(f"{what} failed: {e}")
            finally:
                self._count(item, time.monotonic() - began)
                self.pending -= 1
                if not self.pending:
                    self._idle.set()

    async def _other_item(self, item):
        """A queued action of a kind this dispatcher doesn't know: your own commands' (s2t/local_tools.py) take theirs."""
        raise RuntimeError(f"nothing here runs a queued {item[0]!r}")

    def _collectors(self):
        """What lines said are collected into while it is open (a note being taken), the first first: your own
        commands' mix-ins add theirs."""
        return [self._taking]

    def _world_extra(self):
        """What your own commands' slot types check besides the World's own (World.extra): their mix-ins add it."""
        return {}

    # --- the usage log (s2t/usage.py): what was done and how it ended, never the words ---

    def _did(self, outcome, error=None):
        """How the worker's action in hand ended, when it wasn't simply done (s2t/usage.py lists the outcomes)."""
        self._outcome = outcome
        if error is not None:
            self._error = type(error).__name__

    def _via(self, c, seg, session=None):
        """How a command was matched: by a rule, by meaning, or as a recording's first line without the wake word;
        "spotter" when the wake word was the spotter's (_woken). session: the line's recording; without it, the one
        _act is acting on."""
        if seg.get("woken"):
            return "spotter"
        if self._seen(self._history(self._acting if session is None else session).bare, seg):
            return "first_line"
        return "meaning" if "intent" in c.rule else "rule"

    def _count(self, item, seconds):
        """The usage log's line for the action the worker just ran."""
        if item[0] in ("note_title", "guess"):
            return  # their own lines say how they went (_note_title; _guess, and the command it ran)
        if item[0] in ("command", "confirm"):
            c = item[1]
            if self._outcome == "unconfirmed" or (c.do, c.rule.get("action")) in SELF_COUNTED:
                return  # the question's own line says how it went; a note taken counts as its worker action
            do, action, via = c.do, c.rule.get("action"), self._via(c, item[3], item[4])
            score = round(c.score, 2) if "intent" in c.rule else None
        else:
            (do, action), via, score = self.ITEMS[item[0]], None, None
        usage.record("command", do=do, action=action, via=via, score=score, outcome=self._outcome, error=self._error,
                     seconds=round(seconds, 1))

    @staticmethod
    def _made(kind, made, **fields):
        """The usage log's line for a record voice made in the tracker: its id, for `python -m s2t.usage` to ask
        the tracker later whether it was kept."""
        if isinstance(made, dict) and made.get("id") is not None:
            usage.record("made", kind=kind, id=made["id"], **fields)

    def _dropped(self, seg, session):
        """The usage log's lines for commands this final line says with the wake word but passes over without a word
        on screen (Grammar.missed): neither run, nor held for more words, nor noted as unknown."""
        drops = self._history(session).drops
        if usage.log_path is None or self._seen(drops, seg):
            return
        missed = [(why, c, words) for why, c, words in self.grammar.missed(seg["text"])
                  if c is None or not self._acted(seg, c, session)]
        if not missed:
            return
        drops.append(seg["start"])
        intents = self.grammar.intents
        for why, c, words in missed:
            near = intents.nearest(words, 1) if c is None and intents and intents.ready else []
            usage.record("dropped", why=why, do=c.do if c else None, action=c.rule.get("action") if c else None,
                         near=near[0][0] if near else None, score=round(near[0][1], 2) if near else None)

    async def _command(self, c, last, seg, session):
        if c.do == "vim" and c.rule.get("action") == "clipboard":
            await self._edit_clipboard(c.args.get("text", "").strip())
            return
        if c.do == "files":
            await self._file_command(c.rule.get("action"), c.args.get("text", "").strip())
            return
        if c.do == "detector":
            await self._check_ai(c.rule.get("action", "file"), c.args.get("text", "").strip(), session)
            return
        if c.do == "review":
            await self._review(c.args.get("text", "").strip())
            return
        if c.do == "tracker" and c.rule.get("action") == "open":
            await self._job_open(c.args.get("text", "").strip(), exact="intent" not in c.rule)
            return
        if c.do == "tracker":
            await self._job_command(c, c.args.get("text", "").strip())
            return
        source = c.rule.get("text")
        note = "\n\n".join(text for _, text in paragraphs(session.segments, session.pause))
        text = {"last": last["text"], "note": note, "result": self.result}.get(source) if source \
            else c.args.get("text", "")
        about = last if source == "last" else seg  # whose times go with the text
        text = (text or "").strip()
        if c.do == "notebook":
            await self._notebook(c, text, session)
            return
        if not text:
            self.note(f'"{c.phrase}": nothing to {c.do}')
            self._did("nothing")
            return
        if c.do == "clipboard":
            await self.windows.copy(text)
            self.note(f"copied {len(text)} characters")
        elif c.do == "type":
            await self._type_into(c.args.get("window", ""), text, c.args.get("into", ""))
        elif c.do == "file":
            file.append(c.rule["path"], text)
            self.note(f"added to {c.rule['path']}")
        elif c.do == "http":
            status = await http.post(c.rule["url"], {**about, "text": text, "session": session.name})
            self.note(f"sent to {c.rule['url']} ({status})")
        elif c.do == "shell":
            if c.rule.get("confirm") and not await self.ask(f'run {c.rule["run"][0]} with "{text}"?'):
                self._did("declined")
                return
            out = await shell.run(c.rule["run"], text, {**about, "text": text, "session": session.name})
            self.note(f"{c.rule['run'][0]}: {out[:200]}" if out else f"ran {c.rule['run'][0]}")
        elif c.do == "vim":
            await self._vim(text)
        else:
            self.note(f'"{c.phrase}": actions.yaml says do: {c.do}, which isn\'t a known action')

    # --- the notebook: named notes as Markdown files ---

    async def _notebook(self, c, text, session):
        action = c.rule.get("action", "add")
        if action in ("take", "end"):  # matched by meaning, and confirmed
            self._take_or_end(c, session)
        elif action == "list":
            notes = self.notebook.notes()
            self.note(f"notes in {pretty(self.notebook.folder)}: " + ", ".join(t for t, _ in notes) if notes
                      else f'no notes yet in {pretty(self.notebook.folder)} ("computer, note: ..." makes the first)')
        elif action == "open":
            await self._note_open(c.args.get("name") or text, c.rule.get("journal", False), c.rule.get("folder", False),
                                  session if c.rule.get("current") else None)
        else:
            name = c.args.get("name")
            if name is None and c.rule.get("split"):  # matched by meaning: the note's name, if any, is in the words
                name, text = split_named(text, self.notebook)
            if not text:
                where = f' to "{note_title(name)}"' if name else ""
                self.note(f'"{c.phrase}": nothing to add{where} (say the words after the note\'s name and a pause)')
                self._did("nothing")
                return
            path, title, existed = self.notebook.add(name or "", text)
            self.note(f'added to {"" if existed else "the new note "}"{title}" ({pretty(path)}): '
                      f'{text[:1].upper() + text[1:]}')

    async def _note_open(self, name, journal, folder=False, session=None):
        """Show a note on the notes page (s2t/notes_app.py): the one named, today's journal page, this recording's
        note (session), or with none of them all the notes; "the notes folder" opens in Explorer instead."""
        if folder:
            os.makedirs(self.notebook.folder, exist_ok=True)
            await self._open_windows(self.notebook.folder, f"the notes folder {pretty(self.notebook.folder)}")
            return
        if session is not None:
            await self._show_notes("recording", session.name, f"this recording's note ({session.name})")
            return
        if not journal and EVERYTHING.fullmatch(" ".join(name.lower().split())):
            await self._show_notes()
            return
        path, title, exists = self.notebook.locate("" if journal else name)
        page = os.path.dirname(path) == self.notebook.journal
        if not exists and page:
            self.notebook.create(path, title)  # today's page, empty so far
        elif not exists:
            names = ", ".join(t for t, _ in self.notebook.notes()[:8])
            self.note(f'no note is called "{title}"; the notes are: {names or "none yet"}')
            return
        last = self.notebook.last_entries(path)
        self.note(f'"{title}" ({pretty(path)}), its last entries:' if last else f'"{title}" ({pretty(path)}), empty so far')
        for line in last:
            self.note("   " + line)
        await self._show_notes("journal" if page else "notebook", os.path.basename(path)[:-3], f'"{title}"')

    async def _show_notes(self, kind=None, id_=None, what="your notes"):
        """The notes page, turned to a note if one is given: its server is started first if it isn't running (no
        question: it is small and stops by itself); a page open already turns to the note and comes forward, else one
        opens at it."""
        app = self.notes_app
        if not await app.up():
            await app.start(self.note)
        if kind:
            try:
                await app.show(kind, id_)  # the pages open turn to it
            except Exception as e:  # noqa: BLE001  a page opened now goes to it by its address anyway
                self.note(f"notes: couldn't turn the open pages to it ({e})")
        await Pages(self.windows, self.note).open(app.address(kind, id_), NOTES, "notes", what=what,
                                                  program=app.browser,
                                                  showing=f"the notes page, turned to {what}," if kind else None)

    async def _open_windows(self, path, what):
        try:
            await self.windows.open(path)
            self.note(f"opened {what} on the Windows side")
        except Exception as e:  # noqa: BLE001  no powershell.exe, or nothing there to open it with
            self.note(f"couldn't open {what} on the Windows side ({e}); it is at {path}")

    async def _note_start(self, state):
        path, title, exists = self.notebook.locate(state["name"], state["since"])
        state["title"] = title
        self.note(f'taking notes in "{title}"{"" if exists else " (a new note)"}, {pretty(path)}: talk, then say '
                  '"computer, end the note" (what you say stays in this recording\'s note too)')

    async def _note_save(self, state):
        segs = [{"start": s, "end": e, "text": " " + line} for line, (s, e) in zip(state["lines"], state["times"])]
        text = "\n\n".join(p for _, p in paragraphs(segs, state["pause"]))
        if not text.strip():
            self.note(f'nothing was said for "{state.get("title") or note_title(state["name"])}", so nothing was saved')
            self._did("nothing")
            return
        path, title, _ = self.notebook.add(state["name"], text, state["since"], dictated=True)
        self.note(f'"{title}" saved: {len(text)} characters in {pretty(path)}')

    # --- vimBot ---

    def _aim_vim(self):
        """vimBot works on the newest clipboard edit's vim while one is open, else on your own."""
        edit = self.folder.current()
        self.vim.target = edit.server if edit else None

    def _editing(self):
        """The clipboard edit whose vim vimBot works on now, or None."""
        return next((e for e in self.folder.edits if e.server == self.vim.target), None)

    async def _vim(self, instruction):
        self._aim_vim()
        self.note(f"vimBot: asking it for a vim command ({instruction!r}; model server {self.vim.model_url})")
        if not await self.vim.model_up():
            if self.vim.starting:
                self.note("vimBot's model server is still starting; say it again in a minute")
                self._did("not done")
                return
            if not await self.ask("vimBot's model server isn't running. Start it? It takes about 13.5 GB of GPU "
                                  f"memory; {launch.heads_up(MODEL_SERVER, guess=MODEL_GUESS)}."):
                self._did("declined")
                return
            await self.vim.start_model(self.note)
        await self._vim_result(await self.vim.translate(instruction))

    async def _vim_result(self, result):
        if result.get("type") == "question":
            self._reply_to = result["dialogue_id"]
            self.note(f"vimBot asks: {result['question']}  (your next sentence is the answer)")
            self._did("question")
            return
        command = result.get("paste") or result.get("command", "")
        edit = self._editing()
        if edit and (why := folder_check(command)):
            self.note(f"vimBot: {command}  (not sent: {why}, and this vim stays in {self.folder.folder})")
            self._did("refused")
            return
        self.result = command
        await self.windows.copy(command)
        placed = await self.vim.to_command_line(command)
        if edit and placed:
            edit.commands += 1
        where = "on vim's command line: check it and press Enter" if placed else \
            'copied; say "computer, type it" to type it'
        if not result.get("from_vim", True):
            where += ("; vimBot didn't see the text: the edit's vim didn't answer" if edit else
                      "; vimBot didn't see your text: start vim as `vim --servername VIM` (vim-gtk3)")
        self.note(f"vimBot: {result.get('command', command)}  ({where})")

    # --- the current file ---

    async def _file_command(self, action, text):
        if action == "forget":
            self.current_file = None
            self.scribe.view.file = ""
            self.note("no current file")
        elif action == "dialog":
            await self._pick_file()
        elif action == "named" and text:
            await self._use_named(text)
        else:
            await self._choose_file(self.files.recent())

    async def _choose_file(self, found, what="file"):
        if not found:
            self.note(f"no {what} found in " + ", ".join(self.files.folders))
            return None
        if len(found) == 1:
            return self._set_file(found[0])
        picked = await self.choose(f"Which {what}?", [f.describe() for f in found[:9]])
        return self._set_file(found[picked]) if picked is not None else None

    async def _use_named(self, spoken):
        found = self.files.named(spoken)
        if not found:
            name, folders = self.files.looked_in(spoken)
            self.note(f'no file is called anything like "{name}" in ' + ", ".join(folders))
            return None
        if len(found) > 1 and self.files.letters_differ(found):
            return await self._choose_file(found, f'file called "{spoken}"')
        return self._set_file(found[0])

    async def _pick_file(self):
        self.note("the Windows Open File dialog is open (it may be behind other windows); choose a file there")
        chosen = await self.windows.pick_file()
        if not chosen:
            self.note("no file chosen")
            return None
        path = await asyncio.to_thread(wsl_path, chosen)
        found = self.files.find(path)
        if not found:
            self.note(f"can't read {chosen} from here")
            return None
        return self._set_file(found)

    def _set_file(self, found):
        self.current_file = found
        self.scribe.view.file = found.name
        self.note(f"file: {found.describe()}")
        return found

    # --- a resume's fit for a job, reviewed by Claude Code ---

    async def _review(self, words):
        """"Computer, check suitability for <job> using the resume <name>": the resume found by the name said (asked
        which when several fit), then Claude Code opened beside this window on the words as heard and that resume,
        to review it with the review skill local.yaml names, which records the review (s2t/sinks/review.py).
        Without a name, the skill takes its own default resume; with one no file fits, Claude Code looks for it."""
        named = resume_name(words)
        found = self.files.named(named) if named else []
        resume, missing = None, None
        if len(found) > 1 and self.files.letters_differ(found):
            resume = await self._choose_file(found, f'resume called "{named}"')
            if resume is None:
                self.note("no resume picked, so no review")
                self._did("not done")
                return
        elif found:
            resume = self._set_file(found[0])
        elif named:
            missing = self.files.looked_in(named)
            self.note(f'no file is called anything like "{missing[0]}" in {", ".join(missing[1])}; Claude Code will '
                      "look for it")
        text = review_request(words, self.review.skill, resume, missing)
        try:
            spot = await self._beside_scribe()
        except Exception as e:  # noqa: BLE001  the window still opens, wherever Windows puts it
            spot = None
            self.note(f"Claude Code: couldn't find where to put the window ({e})")
        try:
            path = await self.review.open(text, spot, self.note)
        except Exception as e:  # noqa: BLE001  no Claude Code, no folder, or no terminal: say so, nothing else lost
            self.note(f"Claude Code couldn't be opened for the review ({e})")
            self._did("failed", e)
            return
        self.note(f"Claude Code is opening beside this window to review {resume.name if resume else 'your resume'} "
                  f"with the {self.review.skill} skill: answer it there. Claude Code runs in the cloud, so the resume "
                  f"and the posting go to it (request: {pretty(path)})")

    # --- the AI-text detector ---

    async def _check_ai(self, what, text, session):
        """what: file (the current one, or the one the command's words say: named, the most recently downloaded,
        chosen from a list or picked with the mouse), clipboard, or transcript (this recording's so far). The
        detector stops again once the check is done (_detector_done)."""
        if what == "file" and not await self._file_from(text):
            self._did("not done")
            return
        self._detector_users += 1
        try:
            await self._scan_for_ai(what, session)
        finally:
            self._detector_done()

    async def _scan_for_ai(self, what, session):
        """The check itself: the text scored whole and in passages, the verdict on screen, the report drawn and
        opened."""
        if why := await self._detector_down():
            self.note(f"{why}; nothing checked")
            self._did("not done")
            return
        if self.vim.started_model and await self.vim.model_up():
            if await self.ask("vimBot's model server (13.5 GB of GPU memory) is running; the detector's model needs "
                              "about 8 GB more than the GPU has beside it. Stop vimBot's server first?"):
                await self.vim.stop_model()
                self.note("vimBot's model server stopped")
        if what == "file":
            source = self.current_file
            self.note(f"AI check: uploading {source.name} to the detector")
            scan_id = await self.detector.scan_file(source.path)
            beside = source.path
        else:
            body = await self.windows.clipboard() if what == "clipboard" else \
                "\n\n".join(t for _, t in paragraphs(session.segments, session.pause))
            title = "the clipboard" if what == "clipboard" else f"this recording's transcript ({session.name})"
            self.note(f"AI check: sending {title} ({len(body.split())} words) to the detector")
            scan_id = await self.detector.scan_text(body, title)
            beside = os.path.join(session.dir, "clipboard.txt" if what == "clipboard" else "note.md")
            if what == "clipboard":  # the checked text, beside its report
                with open(beside, "w", encoding="utf-8") as f:
                    f.write(body)
        scan = await self.detector.wait(scan_id, self.note)
        passages, scored = [], []
        try:  # which parts are which: the text in passages, each scored on its own
            passages, scored = await self.detector.score_passages(scan, self.note)
        except Exception as e:  # noqa: BLE001  the whole text's score stands without them
            self.note(f"the passages couldn't be scored ({e}); the report has the whole text's score only")
        if scored:  # out of the detector's history once read, a request a second meanwhile; it stays up for that
            self._detector_users += 1
            self.scribe.later(self._trash(scored))
        verdict = self.detector.verdict(scan, passages)
        self.note(f"AI check of {os.path.basename(beside)}: {verdict}")
        report = beside + REPORT_SUFFIX
        try:
            try:
                await self.detector.write_report(scan, passages, report, name=os.path.basename(beside))
            except Exception as e:  # noqa: BLE001  the detector's own report, with the whole text's score only
                self.note(f"the report with the passages marked couldn't be drawn ({e}); saving the detector's own")
                await self.detector.report(scan_id, report)
            self.note(f"report saved: {report}; opening it")
            await self.windows.open(report)
        except Exception as e:  # noqa: BLE001  the verdict stands without the report
            self.note(f"the report couldn't be saved or opened ({e})")

    async def _file_from(self, text):
        """The file a command's words point to, made the current file; None (said why) if there is none."""
        kind, arg = self.files.source(text)
        if kind == "dialog":
            return await self._pick_file()
        if kind == "newest":
            found = self.files.newest(arg)
            if not found:
                self.note("no file found" + (f" in a folder called {arg}" if arg else "") + " among "
                          + ", ".join(self.files.folders))
                return None
            return self._set_file(found)
        if kind == "list":
            return await self._choose_file(self.files.recent())
        if kind == "named":
            return await self._use_named(arg)
        if self.current_file:
            return self.current_file
        self.note('no file chosen yet: say "computer, choose a file", "use the file <name>", "pick a file", or "the '
                  'most recently downloaded file"')
        return None

    async def _detector_down(self):
        """Why the detector can't be used now, or None once it's up: started if it isn't, without a question, since
        asking for a check is asking for it."""
        if self._detector_stopping:  # still stopping after the last check: once it has, it starts anew
            await asyncio.wait({self._detector_stopping})
        if await self.detector.up():
            self.note(f"detector: reached at {self.detector.url}")
            return None
        if self.detector.starting:
            return "the detector is still starting; say it again in a minute"
        await self.detector.start(self.note)  # its start line and progress lines say what it runs, and how long
        return None

    async def _trash(self, ids):
        try:
            await self.detector.trash(ids)
        finally:
            self._detector_done()

    def _detector_done(self):
        """One use of the detector over: a check, or the trashing of its passages' scans. After the last, the
        detector is stopped, freeing the GPU memory its model holds."""
        self._detector_users -= 1
        if not self._detector_users:
            self.scribe.later(self._stop_detector())

    async def _stop_detector(self):
        """Stop the detector, unless a check has begun meanwhile (one begun while it stops waits: _detector_down)."""
        if self._detector_users or self._detector_stopping:
            return
        self._detector_stopping = asyncio.ensure_future(self.detector.stop())
        try:
            if await self._detector_stopping:
                self.note("detector: stopped now that the check is done, freeing its GPU memory")
        except Exception as e:  # noqa: BLE001  it stays up, for the next check
            self.note(f"detector: couldn't stop it ({e})")
        finally:
            self._detector_stopping = None

    # --- clipboard edits in a vim kept to one folder ---

    async def _edit_clipboard(self, instruction):
        instruction = vim_instruction(instruction)
        self.note("vimBot: reading the Windows clipboard")
        text = await self.windows.clipboard()
        if not text.strip():
            self.note("the clipboard has no text to edit")
            self._did("nothing")
            return
        edit = await self.folder.start(text)
        self.note(f"vimBot: editing {edit.path} ({len(text)} characters from the clipboard); vimBot's commands go "
                  "to that window. Each save is kept as a numbered copy and put on the clipboard; closing the "
                  "window opens Win+V to pick a version")
        if instruction:
            await self._vim(instruction)
        else:
            self.note('say "computer, vim: <what to do>" for a vim command on that text; the first one starts '
                      f"vimBot's model server if it isn't running ({launch.heads_up(MODEL_SERVER, guess=MODEL_GUESS)})")

    async def _beside_scribe(self):
        """Where a new vim window goes: beside the scribe's own window (found by its title), not over it."""
        found = await self.windows.rect(TITLE)
        if not found:
            return None
        cols, rows = shutil.get_terminal_size()
        spot = beside(found[0], found[1], cols, rows)
        if spot is None:
            self.note("the vim window will overlap this one: no room beside it on this screen (move or shrink this "
                      "window to leave some)")
        return spot

    async def _edit_saved(self, edit, text):
        await self.windows.copy(edit.as_copied(text))
        self.note(f"saved {os.path.basename(edit.stem)}.{edit.saves}.txt; that text is on the clipboard")

    async def _edit_closed(self, edit):
        name = os.path.basename(edit.path)
        if edit.saves or edit.commands:
            self.note(f"{name} closed after {edit.saves} save(s): Win+V is open to pick the version to use")
            await self.windows.history()
        else:
            self.note(f"{name} closed unchanged")

    async def watch_vim(self):
        """Offer to stop the model server this scribe started once it has gone unused for idle_minutes."""
        idle = 60 * float((self.config.get("vim") or {}).get("idle_minutes", 10))
        while True:
            await asyncio.sleep(30)
            if self.vim.started_model and self.vim.last_used and time.monotonic() - self.vim.last_used > idle:
                if await self.ask(f"vimBot's model server has gone unused for {idle / 60:g} minutes. Shut it down?"):
                    await self.vim.stop_model()
                    self.note("vimBot's model server stopped")
                else:
                    self.vim.last_used = time.monotonic()  # ask again after another idle stretch

    # --- what the spoken commands' slots are checked against (s2t/slots.py) ---

    def _world(self):
        """The World for the slot checks: the tracker's companies as last fetched (fetched again in the
        background once they are COMPANIES_AGE old, while the scribe keeps them: watch_companies), the notebook's
        notes (by title and by file name, as Notebook.find knows them), the files of the last scan of their folders
        (scanned again in a thread once FILES_AGE old) and whether one is chosen, a phrase waiting to be taught, and
        what your own commands' slot types check (_world_extra)."""
        now = time.monotonic()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:  # no loop running: they are fetched with the next command read in one
            loop = None
        if loop and self._companies_on and self.tracker_set_up and self._fetching is None \
                and now - self._companies_at > COMPANIES_AGE:
            self._fetching = loop.create_task(self._fetch_companies())
        if loop and self._companies_on and self._scanning is None and now - self.files.scanned_at > FILES_AGE:
            self._scanning = loop.create_task(self._scan_files())
        if loop and self._companies_on and self._listing is None and now - self._windows_at > WINDOWS_AGE:
            self._listing = loop.create_task(self._list_windows())
        held = self._open if self._open and self._open["cmd"] is None else None
        scanned = self.files.scanned
        files = Snapshot(self.files, scanned, self.files.scanned_at) if scanned is not None else None
        stem = lambda path: os.path.splitext(os.path.basename(path))[0]  # noqa: E731
        return World(companies=self._companies,
                     notes=lambda: [n for t, p in self.notebook.notes() for n in (t, stem(p))],
                     unknown=bool(self._last_unknown or (held and held.get("text"))),
                     files=files, current_file=self.current_file is not None,
                     windows=self._windows, said=self._said_before(), result=bool(self.result),
                     extra=self._world_extra())

    def _said_before(self):
        """Whether something was said before a command of the line being read: the line's own words before its wake
        word, or an earlier line of the recording (what "copy that" and "note that" take, _act's `last`)."""
        if not self._reading:
            return False
        seg, session = self._reading
        if session.segments:
            return True
        m = self.grammar.wake.search(seg["text"])
        return bool(re.search(r"\w", seg["text"][:m.start()] if m else ""))

    async def _list_windows(self):
        """The open windows, for the window slot (s2t/slots.py): listed again once WINDOWS_AGE old."""
        try:
            self._windows = await self.windows.list()
        except Exception:  # noqa: BLE001  powershell.exe gone: the window slot goes unchecked
            self._windows = None
        finally:
            self._windows_at, self._listing = time.monotonic(), None

    async def watch_companies(self):
        """Keep the tracker's companies for the slot checks, from now on (the scribe asks; tests don't, so they
        never reach a tracker), and a scan of the files' folders. While the tracker isn't running the companies are
        None, and company slots go unchecked; until the first scan, so do file slots. Without the tracker's settings
        (local.yaml) it is never asked: the files and windows are kept all the same."""
        self._companies_on = True
        if self._scanning is None:  # the files too, for the file slots
            self._scanning = asyncio.ensure_future(self._scan_files())
        if self._listing is None:  # and the open windows, for the window slot
            self._listing = asyncio.ensure_future(self._list_windows())
        if self._fetching is None and self.tracker_set_up:
            self._fetching = asyncio.ensure_future(self._fetch_companies())
        if self._fetching is not None:
            await self._fetching

    async def _fetch_companies(self):
        """The tracker's companies with their open applications' statuses and their archived ones counted: what the
        company slots are checked against (s2t/slots.py)."""
        try:
            if not await self.jobs.up():
                self._companies = None
            else:
                companies, open_apps, archived = await asyncio.gather(
                    self.jobs.companies(), self.jobs.all_applications(), self.jobs.all_applications(archived=True))
                self._companies = with_applications(companies, open_apps, archived)
        except Exception:  # noqa: BLE001  unreachable or broken: the slots go unchecked rather than wrong
            self._companies = None
        finally:
            self._companies_at, self._fetching = time.monotonic(), None

    async def _scan_files(self):
        """The files' folders scanned in a thread, which Files remembers for the slot checks' Snapshot."""
        try:
            await asyncio.to_thread(self.files.scan)
        except Exception:  # noqa: BLE001  a folder gone or unreadable: the file slots go on as they were
            pass
        finally:
            self._scanning = None

    # --- the tracker ---

    async def _jobs_down(self):
        """Why the tracker can't be used now, or None once it's up (started, if you agree)."""
        if await self.jobs.up():
            self.note(f"tracker: reached at {self.jobs.url}")
            return None
        if self.jobs.starting:
            return "the tracker is still starting; say it again in a minute"
        if not await self.ask(f"The tracker isn't running. Start it? It runs `{self.jobs.start_command}` in "
                              f"{self.jobs.dir}, which can take a few minutes."):
            return "the tracker isn't running"
        await self.jobs.start(self.note)
        return None

    async def _application(self, company):
        """(the company's application to use: its only one, or the one you pick, None) or (None, why there's none)."""
        apps = await self.jobs.applications(company["id"])
        if not apps:
            return None, f"{company['name']} has no open application in the tracker"
        application = await self._pick(company, apps)
        return application, None if application else "no application picked"

    async def _pick(self, company, apps):
        if len(apps) == 1:
            return apps[0]
        shown = apps[:9]  # the most recently active; numbers go up to nine
        more = f" (the {len(shown)} most recently active)" if len(apps) > len(shown) else ""
        picked = await self.choose(f"{company['name']} has {len(apps)} applications. Which one?{more}",
                                   [option(a, shown) for a in shown])
        return None if picked is None else shown[picked]

    async def _job_open(self, words, exact=True):
        """"Computer, open the tracker", or a page of it ("... the board in the tracker", "... Frostline in
        the tracker"): a browser window or tab showing the page comes to the front, its tab chosen; failing that,
        the page opens in the browser and is brought forward once it shows. A tracker that isn't running starts first,
        unasked, since opening it is what was asked. exact: the words name the page (a rule's words); else they are
        the whole phrase (matched by meaning), searched for a company or a page of the tracker's."""
        if await self.jobs.up():
            self.note(f"tracker: reached at {self.jobs.url}")
        elif self.jobs.starting:
            self.note("the tracker is still starting; say it again in a minute")
            self._did("not done")
            return
        else:
            self.note("the tracker isn't running, so it starts first, then opens")
            await self.jobs.start(self.note)
        path, titles, reuse, what = await self._job_page(words, exact)
        await Pages(self.windows, self.note).open(await self.jobs.website() + path, self.jobs.app_name, "tracker", titles,
                                                  reuse, what, self.jobs.browser)

    async def _job_page_more(self, words):
        """A page your own commands open more precisely, as _job_page gives one, or None (s2t/local_tools.py)."""
        return None

    async def _job_page(self, words, exact):
        """(its address, the titles that show it (None: any of the tracker's), whether a page already open may stand
        in, what to call it) for the page the words name: none (the tracker as it is), one of its own pages ("the
        board"), or a company named in them (s2t/sinks/tracker.py: SECTIONS, find_company)."""
        words = " ".join(words.split())
        if (more := await self._job_page_more(words)) is not None:  # your own commands' pages, opened more precisely
            return more
        own = section(words) if exact else None
        if own is None and re.search(r"\w", generic().sub(" ", words)):
            company, start, end = find_company(words, await self.jobs.companies())
            if company:
                return await self._company_page(company, words[:start] + " " + words[end:])
            own = section(words, anywhere=True)
            if own is None and exact:
                self.note(f'tracker: no page of it or company in it is called "{words}", so it opens as it is')
        if own is None:
            return "/", None, True, "the tracker"
        name, path = own
        return path, [page_title(name, self.jobs.app_name)], True, f"its {name} page"

    async def _company_page(self, company, rest):
        """A company's page: its application's, the one `rest` names by its title or the one you pick when there are
        several, or else the company's own page, which lists them all."""
        own = (f"/companies/{company['id']}", [page_title(company["name"], self.jobs.app_name)], True,
               f"{company['name']}'s company page")
        apps = await self.jobs.applications(company["id"])
        if not apps:
            self.note(f"tracker: {company['name']} has no open application, so its company page opens")
            return own
        chosen = titled(rest, apps) or apps
        application = chosen[0]
        if len(chosen) > 1:
            shown = chosen[:8]  # the most recently active; the company's own page is the ninth choice
            more = f" (the {len(shown)} most recently active)" if len(chosen) > len(shown) else ""
            picked = await self.choose(f"{company['name']} has {len(chosen)} applications. Which one?{more}",
                                       [option(a, shown) for a in shown] + [f"{company['name']}'s page, with them all"])
            if picked is None or picked == len(shown):
                return own
            application = shown[picked]
        title = page_title(f"{application['title']} at {company['name']}", self.jobs.app_name)
        alike = sum(a["title"] == application["title"] for a in apps) > 1  # their pages' titles can't be told apart
        titles = [title] + (own[1] if len(apps) == 1 else [])  # with one application, either page will do
        return f"/applications/{application['id']}", titles, not alike, label(application)

    async def close(self):
        await self.folder.close()
        await self.windows.close()
        await self.vim.close()
        if self.detector.started:  # a check cut short by quitting: the detector stops as after one
            await self.detector.stop()

    def _history(self, session):
        """The History of a recording's lines (session: its notes), made when its first line comes; only the latest
        RECORDINGS_KEPT recordings' are kept, which covers one recording finishing while the next one records."""
        lines = self._histories.get(session)
        if lines is None:
            lines = self._histories[session] = History()
            while len(self._histories) > RECORDINGS_KEPT:
                self._histories.popitem(last=False)
        else:
            self._histories.move_to_end(session)
        return lines

    @staticmethod
    def _seen(starts, seg):
        return any(abs(start - seg["start"]) < SAME_LINE for start in starts)

    @staticmethod
    def _said(cmds, do):
        return any(c.do == do for c in cmds)


def make(config, grammar, scribe):
    """The dispatcher, built with the mix-ins of your own commands' folder when local.yaml names one
    (s2t/local_tools.py); without it, the dispatcher as it is."""
    bases = local_tools.mixins(config)
    cls = type("Dispatcher", bases + (Dispatcher,), {}) if bases else Dispatcher
    return cls(config, grammar, scribe)
