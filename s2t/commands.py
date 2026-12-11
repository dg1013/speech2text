"""Spoken commands: the wake word at the start of a sentence, then a phrase from actions.yaml.

    "... that's the plan. Computer, copy that."   copies the speech before the command
    "Computer. Type hello world."                  types "hello world" into the focused window

A command runs from the wake word to the next full stop, question or exclamation mark. Whisper sometimes ends a
sentence right after the wake word ("Computer. Copy that."), so when the wake word starts a sentence the phrase
may start in the next one. Whisper also leaves punctuation out ("... the clipboard computer copy that"), so the
wake word may stand mid-sentence too, but then the phrase must follow in the same sentence: "I like my computer.
Copy that." is not a command. The phrase must match a rule's `say` pattern entirely, case aside, and rules are
tried in order: "Computer science is fun." matches none and stays ordinary speech. Whisper may also cut a phrase
into sentences ("Computer. Vim. Delete the current line."), so a phrase that matches nothing is tried again with
the next sentence and the one after, and the shortest version that matches is the command.

Before any rule sees it, a phrase has each thing it names put in one spelling (s2t/canon.py): "the most recently
copied item", "what I just copied" and Whisper's "flip board" are all "the clipboard", so one rule covers them.
The words a command passes on are restored as they were said.

A phrase no rule matches is tried by meaning next (s2t/intents.py, intents.yaml), once that model has loaded:
the nearest example's command, marked unsure when the match is only middling, so the scribe asks first. A rule
may say it is a catch-all (score: 0.8 in actions.yaml, less than CERTAIN): then what the phrase means is weighed
against it, and wins when it scores higher and brings the words the rule didn't cut out. A rule that says defer: true
takes nothing: a phrase it matches is left to what it means, as if neither it nor any rule after it had matched.

A command needs the wake word, but on a recording's first line (bare: in actions.yaml; Grammar.bare). The live
server sometimes writes other words for it ("come on stop recording"), so a short line that says nothing but a
command marked alone: in actions.yaml is found too (Grammar.alone), not to run it but for the scribe to say in its
log that it heard that command without "computer". When the wake-word spotter heard "computer" open a line whose
words lack it (s2t/spotter.py), the wake word is put back, in front of the words or in place of the first one or
two, if that makes a command (Grammar.woken).

A command's reading is checked against what it needs (its slots in intents.yaml, s2t/slots.py) before it is taken:
"how is my search going overall" matches the rule for where an application stands, but no company is called "search
going overall", so the phrase's other readings are tried (every other rule that matches it, and the commands it is
near by meaning), and the one without such a defect is taken, here "my numbers"; when several fit, the scribe asks
which. The check needs the scribe's World (Grammar.world): without it, the rules decide alone, as before.

`python -m s2t.commands test "<line>"` shows what a line as Whisper writes it makes, and `eval` runs the
regression set in tests/commands_eval.yaml (lines as Whisper writes them, made up for the tests, with the command
each must make, and lines that must stay speech), both against the sample tracker of s2t/slots.py (SAMPLE).

Only commands at the end of a line count, since the scribe acts once the speaker has paused after them. Words
spoken right after a command, without that pause, make it part of the dictation instead, unless its rule says
runs_on: then the command's text goes on to the pause, up to three sentences in all ("Computer, log call with
Frostline. They want a second meeting."), since Whisper may end a sentence where the speaker only took a breath.

The author's own tools (OWN_TOOLS: vimBot, the tracker, the AI-text detector, the resume review)
are set up in local.yaml, which isn't published. Where a tool's section is missing, its rules and intents are there
all the same, so a line is read exactly as on the author's computer; when that reading is one of that tool's
commands, it is no command (Grammar.unset, Grammar.here): its words stay in the note, as any words the scribe doesn't
know do, nothing asks about them, and vimBot's model is neither asked about them nor offered that tool's commands.
"""
import copy
import dataclasses
import os
import re
import sys
from dataclasses import dataclass, replace

import yaml

from s2t import local_tools
from s2t.canon import canonical, canonicalize, restore
from s2t.config import with_local
from s2t.slots import SAMPLE, TEXTS, Slots, brief
from s2t.slots import key as command_of

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVAL = os.path.join(ROOT, "tests", "commands_eval.yaml")
EXAMPLE = os.path.join(ROOT, "local.example.yaml")  # the author's local.yaml as published; the tests read it
# The author's own tools, each a section of local.yaml and the `do:` of its commands. Where the settings have no such
# section, as on any computer but the author's, that tool isn't set up: a line is read as on the author's computer,
# and one read as that tool's command is no command (Grammar.unset).
OWN_TOOLS = ("tracker", "detector", "vim", "review")
CERTAIN = 1.0  # a rule's score unless it says less: a catch-all's command (score: 0.8) can lose to the phrase's meaning
NEXT_SENTENCE = re.compile(r"[^.!?…]*[.!?…]*[\"'”’)\]]*")
FILLERS = re.compile(r"\b(?:u+m+|u+h+m*|e+r+m+|a+h+|h+m+|m{2,})\b[\s.,!?…]*", re.I)  # "um", "uh", "hmm", ...
SENTENCE_BREAK = re.compile(r"\s*[.!?…]+\s*")
OPEN_WORDS = 16  # at most this many words after a wake word that match no rule yet may be a command still going
ALONE_EXTRA = 2  # words a line may have besides a command said without the wake word: what the server wrote for it
WAKE_NEAR = 6  # words: a line with the wake word among its first this many has the one the spotter heard already
FIT_MARGIN = 0.08  # readings that fit, kept when this near the best (s2t/intents.py's MARGIN): the others are farther
# from what was said
GREETING = r"(?:okay|ok|hey|alright|all right)"  # before the wake word, it still opens the sentence ("Okay computer. Log ...")
CLAUSE_BREAK = re.compile(r"[.!?…;,]+\s*|\s+(?:so that|because|and then|but)\s+", re.I)  # where a long line's clauses end
LONG_CLAUSES = 3  # clauses read together, at most, in a long line
NEGATION = re.compile(r"\b(?:not|never|cannot|(?:do|does|did|wo|ca|should|would|could|is|was|are)n['’]?t)\b", re.I)


def clean(phrase):
    """A phrase without fillers, and without punctuation at either end."""
    return re.sub(r"^[\W_]+|[\W_]+$", "", FILLERS.sub("", phrase))


def plain(phrase):
    """The phrase's words with single spaces between them: how it reads with Whisper's commas and stops gone."""
    return " ".join(re.sub(r"[^\w\s]+", " ", phrase).split())


@dataclass
class Command:
    rule: dict  # its actions.yaml entry
    args: dict  # the pattern's named groups that matched, e.g. {"text": "hello world"}
    phrase: str  # the words after the wake word, as heard (things by their one name, s2t/canon.py)
    span: tuple  # (start, end) of the whole command sentence in the line's text
    open_ended: bool = False  # its rule takes words for (?P<text>...) and none came yet: more may follow
    free: bool = False  # its rule takes words for (?P<text>...)
    score: float = CERTAIN  # the rule's score (CERTAIN unless it is a catch-all), or how near the phrase was to an
    # example when matched by meaning
    unsure: bool = False  # matched by meaning, but not nearly enough to run without asking
    why: str = ""  # why this reading was taken over the one the rules made first (s2t/slots.py), as said
    instead: str = ""  # that first reading's command ("tracker/standing"), for the usage log
    choices: list = None  # the readings that fit, when several do: the scribe asks which (unsure is then True)
    labels: list = None  # each choice in a few words
    refused: str = ""  # why it isn't run: a slot names what doesn't exist, and no other reading fits
    long: bool = False  # read from a clause of a line longer than a command is waited for: asked about, never just run

    @property
    def do(self):
        return self.rule["do"]


class Grammar:
    def __init__(self, wake_word, rules, intents=None, slots=None, unset=()):
        self.wake_word, self.rules, self.intents, self.slots = wake_word, rules, intents, slots
        self.unset = set(unset)  # the tools (OWN_TOOLS) not set up here: lines are read as if they were, and a reading
        # as one of their commands is no command (here())
        self.world = None  # a callable giving the World the slots are checked against; None: the rules decide alone
        self._long_read = {}  # text -> what long() made of it: a line is read again as it settles and turns final
        wake = r"\b" + re.escape(wake_word) + r"\b"
        self.wake = re.compile(wake, re.I)
        self.sentence = re.compile(
            r"(?:(?P<opens>(?:^|(?<=[.!?…]))[\W_]*?(?:" + GREETING + r"[\W_]+)?" + wake + r"[\W_]*)"  # opening a sentence,
            # "okay computer" too: the phrase may follow
            r"|[\s\"'“‘(\[]*" + wake + r"[^\w.!?…]*)"  # mid-sentence: the phrase in the same sentence
            r"(?P<phrase>[^.!?…]*)[.!?…]*[\"'”’)\]]*", re.I)
        self.patterns = [(re.compile(rule["say"], re.I), rule) for rule in rules]

    def here(self, c):
        """The command as this computer has it. One of a tool not set up here (unset) is no command: None. A choice
        between readings is made without such ones: with one left, it is asked about alone; with none, no command.
        A reading taken over the rules' first one doesn't name that one when it is such a command (why, instead)."""
        if c is None or not self.unset:
            return c
        if c.choices:
            kept = [(choice, label) for choice, label in zip(c.choices, c.labels) if choice.do not in self.unset]
            if not kept:
                return None
            if len(kept) < len(c.choices):
                c = replace(kept[0][0], why=c.why, instead=c.instead, unsure=True, long=c.long,
                            choices=[k[0] for k in kept] if len(kept) > 1 else None, labels=[k[1] for k in kept])
        elif c.do in self.unset:
            return None
        if c.instead.split("/")[0] in self.unset:
            c = replace(c, why="", instead="")
        return c

    def not_set_up(self, text):
        """Whether the words from the text's wake word on are read as a command of a tool not set up here: what
        joined() makes of them on a computer with every tool set up. Here such words are no command, and nothing more
        is done about them: vimBot's model isn't asked what they mean (Dispatcher._not_a_command)."""
        if not self.unset:
            return False
        m = self.sentence.search(text)
        c = self._match(text[m.start("phrase"):], (m.start(), len(text))) if m else None
        return c is not None and self.here(c) is None

    def find(self, text):
        """Every command in the text, in order, as this computer has them (here()): one of a tool not set up here is
        left out, and its words are speech."""
        return [c for c in map(self.here, self._find(text)) if c is not None]

    def _find(self, text):
        """Every command in the text, in order, as a computer with every tool set up reads it. A phrase is tried with
        the sentence after it, and the one after that, while that may make a better command: a rule's command running
        on (runs_on), or a longer phrase a rule matches where only meaning matched the shorter one ("convert what's in
        the clipboard. To lowercase using vim")."""
        found = []
        for m in self.sentence.finditer(text):
            end, command = m.end(), None
            for _ in range(3):  # the phrase's own sentence, then with the next one, then the one after
                phrase = re.sub(r"^[\W_]+|[\W_]+$", "", text[m.start("phrase"):end])
                longer = self._match(phrase, (m.start(), end))
                if command and command.score >= CERTAIN and (longer is None or longer.rule is not command.rule):
                    break  # a rule's command running on ends where its rule stops matching
                if longer and (command is None or longer.score >= command.score):
                    command = longer
                if (command and command.score >= CERTAIN and not command.rule.get("runs_on")) or m["opens"] is None \
                        or end >= len(text.rstrip()):
                    break
                if self.sentence.match(text, end):  # the next sentence is a command of its own
                    break
                end = NEXT_SENTENCE.match(text, end).end()
            if command:
                found.append(command)
        return found

    def _match(self, phrase, span, rules=None):
        """The rule the phrase says, fillers aside, else what it means; checked against the command's slots
        (_checked), except for a line without the wake word (rules: only these, else all)."""
        cleaned = clean(phrase)
        bare = rules is not None
        for _, found in self._ruled(cleaned, span, rules):
            if found.rule.get("defer"):  # no rule's to take: left to what the phrase means
                break
            if found.score < CERTAIN:
                found = self._better(found, self._by_meaning(cleaned, span, bare=bare))
            return found if bare else self._checked(found, cleaned, span)
        found = self._by_meaning(cleaned, span, bare=bare)
        return found if bare else self._checked(found, cleaned, span)

    def _ruled(self, cleaned, span, rules=None):
        """(rule, its command) for each rule the phrase says, in the rules' order, each tried every way: as said;
        with its sentence breaks taken out too, since Whisper ends sentences where the speaker only took a breath;
        with its commas and the rest of its punctuation gone ("vim, clipboard, make it lowercase"). rules: only
        these, else all."""
        candidates = list(dict.fromkeys((cleaned, clean(SENTENCE_BREAK.sub(" ", cleaned)), plain(cleaned))))
        forms = [(candidate, *canonicalize(candidate)) for candidate in candidates]  # as said, canonical, the spans
        for pattern, rule in self.patterns:
            if rules is not None and not any(rule is r for r in rules):
                continue
            for said, canon, spans in forms:
                if (words := pattern.fullmatch(canon)):
                    free = "text" in pattern.groupindex
                    args = {k: restore(said, spans, *words.span(k)).strip() for k, v in words.groupdict().items() if v}
                    yield rule, Command(rule, args, canon, span, free and not words["text"], free,
                                        float(rule.get("score", CERTAIN)))
                    break

    def _checked(self, c, phrase, span):
        """The command, unless its slots say it can't be what was meant (s2t/slots.py): then the one reading of the
        phrase that fits instead, or, when several fit, the choice between them, which the scribe asks about. A
        reading only in doubt (a new note named with another command's word) is one of the choices itself. With no
        other reading, one naming what doesn't exist is refused ("open the recipes note", with no note called
        that); one missing a slot stands, and its command asks for it or says what it lacks. A reading
        settled by its slots (read right, but it can't be done: a task due "last Friday") is what was meant:
        refused with the reason, no other reading tried."""
        if c is None or self.slots is None or self.world is None:
            return c
        world = self.world()
        first = self.slots.read(c, world)
        if not first.defects and not first.doubts:
            return c
        if first.settled:
            return replace(c, refused="; ".join(first.defects))
        fits = [r for r in (self.slots.read(o, world) for o in self.alternatives(phrase, span, c))
                if not r.defects and not r.doubts]
        if not fits:
            return replace(c, refused="; ".join(first.defects)) if self.slots.impossible(first) else c
        if first.lacking and len(first.lacking) == len(first.defects):  # only lacking a slot: meant, perhaps, and
            fits = [r for r in fits if r.command.score >= c.score - FIT_MARGIN]  # asked for; only as near a reading
            # beats it ("log that I emailed Frostline": by meaning, its words were cut wrong)
            if not fits:
                return c
        best = max(r.command.score for r in fits)  # a rule's reading counts as certain; by meaning, its nearness
        fits = [r for r in fits if r.command.score >= best - FIT_MARGIN]
        why = f'not "{self.slots.label(c)}": ' + "; ".join(first.defects + first.doubts)
        instead = "/".join(filter(None, (c.do, c.rule.get("action"))))
        if not first.defects:
            fits.insert(0, first)
        if len(fits) == 1:
            return replace(fits[0].command, why=why, instead=instead)
        return replace(fits[0].command, why=why, instead=instead, unsure=True, choices=[r.command for r in fits],
                       labels=[self.slots.describe(r) for r in fits])

    def alternatives(self, phrase, span, c):
        """The phrase's other readings than c: every other rule that matches it, in the rules' order, then the
        intents it is near by meaning (at ASK or more), the nearest first; a command with other words is another
        reading too ("jot down the parcel comes on Monday": in a note called "Monday", or in the journal). Those of
        tools not set up here too, as on the author's computer: here() leaves them out of what is taken."""
        def reading(command):
            return command_of(command.rule), tuple(sorted(command.args.items()))
        seen, found = {reading(c)}, []
        for _, other in self._ruled(phrase, span):
            if other.rule.get("defer"):  # no rule's from here on: only what the phrase means
                break
            if reading(other) not in seen:
                seen.add(reading(other))
                found.append(other)
        if self.intents is not None and self.intents.ready and re.search(r"\w", phrase):
            from s2t.intents import ASK, RUN
            for name, _, score in self.intents.examples_near(phrase, k=4, every=True):
                if score < ASK:
                    break
                other = self._meant(name, phrase, span, score, score < RUN)
                if reading(other) not in seen:
                    seen.add(reading(other))
                    found.append(other)
        return found

    @staticmethod
    def _better(by_rule, by_meaning):
        """Between a catch-all rule's command and what the phrase means: the meaning, when it scores at least as
        high and would run unasked, unless it is the same command and the rule cut the words for it already (or
        neither has any); otherwise the rule's."""
        if by_meaning is None or by_meaning.unsure or by_meaning.score < by_rule.score:
            return by_rule
        same = by_meaning.do == by_rule.do and by_meaning.rule.get("action") == by_rule.rule.get("action")
        if same and (by_rule.args.get("text") or not by_meaning.args.get("text")):
            return by_rule
        return by_meaning

    def _by_meaning(self, phrase, span, bare):
        """The command the phrase means, from intents.yaml's examples, once the model is loaded."""
        if self.intents is None or not self.intents.ready or not re.search(r"\w", phrase):
            return None
        found = self.intents.match(phrase, bare=bare)
        if not found:
            return None
        name, score, status = found
        return self._meant(name, phrase, span, score, status == "ask")

    def guessed(self, name, words):
        """The command of the intent another model took the words to mean (s2t/guess.py): a reading by meaning that
        asks first, its slots checked as any reading's are, scored as near as the words are to its examples. None
        for an intent there isn't, or one not set up here (here())."""
        if self.intents is None or name not in self.intents.intents:
            return None
        phrase = clean(words)
        span = (0, len(phrase))
        score = next((s for n, s in self.intents.nearest(phrase, k=len(self.intents.intents)) if n == name), 0.0) \
            if self.intents.ready else 0.0
        return self.here(self._checked(self._meant(name, phrase, span, score, True), phrase, span))

    def _meant(self, name, phrase, span, score, unsure):
        """The command of the intent the phrase means, with the words it passes on."""
        intent = self.intents.intents[name]
        rule = {**intent["rule"], "intent": name, "label": intent.get("label", name)}
        text = self.intents.argument_of(phrase, name) if intent.get("argument") else ""
        return Command(rule, {"text": text} if text else {}, phrase, span, bool(intent.get("argument")) and not text,
                       bool(intent.get("argument")), score, unsure)

    def bare(self, text):
        """The command the whole text says without the wake word, among the rules that allow it (bare: true):
        for the first line of a recording, where "computer" may have been said before the microphone was live. As
        this computer has it (here())."""
        return self.here(self._match(text.strip(), (0, len(text)), [r for r in self.rules if r.get("bare")]))

    def alone(self, text):
        """The command a line says on its own without the wake word, among the rules marked alone: (alone: asked for
        answers, which the scribe looks for only while it waits for one): not to be run, but noted, since the live
        server sometimes writes other words for "computer". A line that is nothing but such a command, give or take
        ALONE_EXTRA words;
        None for a line that says more, or says it with a "not" ("don't stop recording"), or for a command of a tool
        not set up here (here())."""
        cleaned = clean(text)
        if NEGATION.search(cleaned):
            return None
        words = plain(cleaned).split()
        n = len(words)
        for pattern, rule in self.patterns:
            if not rule.get("alone"):
                continue
            for skip in range(min(ALONE_EXTRA, n - 1) + 1):  # words before the command
                for keep in range(n - skip, max(n - ALONE_EXTRA, 1) - 1, -1):  # the command's, the most first
                    said = " ".join(words[skip:skip + keep])
                    canon, spans = canonicalize(said)
                    if (m := pattern.fullmatch(canon)):
                        free = "text" in pattern.groupindex
                        args = {k: restore(said, spans, *m.span(k)).strip() for k, v in m.groupdict().items() if v}
                        return self.here(Command(rule, args, canon, (0, len(text)), free and not m["text"], free,
                                                 float(rule.get("score", CERTAIN))))
        return None

    def wakes(self, text):
        """Whether the wake word is among the text's first WAKE_NEAR words: the "computer" the spotter heard is there."""
        return any(self.wake.search(word) for word in text.split()[:WAKE_NEAR])

    def said(self, text):
        """The words after the wake word where it opens the line (nothing but punctuation before it): what a line
        says in answer to a question asked in words (Dispatcher.ask_words); "" for any other line."""
        m = self.sentence.search(text)
        if not m or re.search(r"\w", text[:m.start()]):
            return ""
        return m.group("phrase").strip(" ,.;:!?…")

    def woken(self, text):
        """For a line the wake-word spotter heard "computer" open (s2t/spotter.py) while the server's words lack it:
        the text with the wake word put back, in front of the words or in place of the first one or two (what the
        server may have written for it, as alone() allows), the fewest that make commands ending the line, and a
        sure command before one only asked about. (that text, how many words it took the place of), or None when
        the wake word is there already or no version makes a command."""
        words = text.split()
        if not words or self.wakes(text):
            return None
        asked = None
        for n in range(min(ALONE_EXTRA, len(words) - 1) + 1):
            said = f" {self.wake_word.capitalize()}, " + " ".join(words[n:]).lstrip(".,;:!?… ")
            cmds = self.trailing(said)
            if not cmds or cmds[0].span[0] > 1:  # a command after speech isn't one the wake word opened
                continue
            if not any(c.unsure or c.refused for c in cmds):
                return said, n
            asked = asked or (said, n)
        return asked

    def opening(self, text):
        """Where a command begins that the text ends before it is finished: a wake word opening a sentence, and
        after it, to the end, a few words that match no rule yet. None when the text doesn't end so."""
        last = None
        for m in self.sentence.finditer(text):
            if m["opens"] is not None:
                last = m
        if last is None or self.trailing(text) or len(text[last.start("phrase"):].split()) > OPEN_WORDS:
            return None
        return last.start()

    def joined(self, text):
        """A command said across pauses that broke it into lines: the text from its wake word on, as one phrase.
        The command, as this computer has it (here()), or None."""
        m = self.sentence.search(text)
        return self.here(self._match(text[m.start("phrase"):], (m.start(), len(text)))) if m else None

    def trailing(self, text):
        """The commands that end the text: nothing but other commands and spaces after them; with none, what a
        long line says (long()). They are found as a computer with every tool set up finds them, then taken as this
        one has them (here()): a command of a tool not set up here is no command, and its words, left as speech,
        follow the commands before it, which then no longer end the line."""
        found = self._find(text)
        keep, end = [], len(text.rstrip())
        for c in reversed(found):
            if text[c.span[1]:end].strip():
                break
            keep.insert(0, c)
            end = c.span[0]
        unsure = len(keep) == 1 and keep[0].unsure and not keep[0].choices  # by meaning, at best middling
        if not keep or unsure:
            read, here = self._long(text)
            if read:  # a clause whose slots check out says more
                return [here] if here else []
        here = []
        for c in map(self.here, keep):
            here = [] if c is None else here + [c]
        return here

    def long(self, text):
        """A long command: "computer" opening a sentence, then more words than a command is waited for (OPEN_WORDS), and
        no command ending the line ("Computer, so I was looking at the week ahead and I wanted to say, tracker task:
        send Frostline the contract, because they asked twice"). Its clauses, alone and with their neighbours, are read
        as a command is; one whose slots all check out, and which names at least one of them (a company, a day), is
        asked about ("Did you mean ...?"), or the choice between several; a command with free words alone ("type ...")
        isn't, since a long line is more likely speech. Needs the slots and their world; None when no clause reads so,
        or when what it reads is a command of a tool not set up here."""
        return self._long(text)[1]

    def _long(self, text):
        """(what long() reads in the text on a computer with every tool set up, the same as this computer has it:
        the readings of tools not set up here left out), each None when there is none."""
        if self.slots is None or self.world is None:
            return None, None
        last = None
        for m in self.sentence.finditer(text):
            if m["opens"] is not None:
                last = m
        rest = text[last.start("phrase"):] if last else ""
        if len(rest.split()) <= OPEN_WORDS:
            return None, None
        if text in self._long_read:
            return self._long_read[text]
        world, span = self.world(), (last.start(), len(text.rstrip()))
        clauses = [c.strip() for c in CLAUSE_BREAK.split(rest) if re.search(r"\w", c)]
        tried, fits = set(), []
        for n in range(1, LONG_CLAUSES + 1):
            for i in range(len(clauses) - n + 1):
                phrase = " ".join(clauses[i:i + n])
                if phrase in tried or len(phrase.split()) > OPEN_WORDS:
                    continue
                tried.add(phrase)
                c = self._match(phrase, span)
                if c is None or c.refused or c.choices:
                    continue
                reading = self.slots.read(c, world)
                named = [f for f in reading.fills if f.status == "found" and f.words and f.type not in TEXTS]
                if reading.defects or reading.doubts or not named:  # words alone are no evidence in a long line
                    continue
                fits.append((len(named), c.score, -i, c, reading, phrase))
        def reading(picked):
            """The command asked about, from the readings picked, the best first; None for none."""
            if not picked:
                return None
            why = f'a long line, {len(rest.split())} words: read from "{brief(picked[0][5])}"'
            return replace(picked[0][3], unsure=True, long=True, why=why,
                           labels=[self.slots.describe(f[4]) for f in picked],
                           choices=[f[3] for f in picked] if len(picked) > 1 else None)
        picked = []
        if fits:
            fits.sort(key=lambda f: f[:3], reverse=True)
            best, seen = fits[0], set()
            for f in fits:  # one reading per command, as near as the best
                if f[0] == best[0] and f[1] >= best[1] - FIT_MARGIN and command_of(f[3].rule) not in seen:
                    seen.add(command_of(f[3].rule))
                    picked.append(f)
        found = reading(picked), reading([f for f in picked if f[3].do not in self.unset])
        if len(self._long_read) > 16:
            self._long_read.clear()
        self._long_read[text] = found
        return found

    def missed(self, text):
        """What the scribe passes over in a line said with the wake word, without a word on screen, for the usage
        log (s2t/usage.py): [(why, the command or None, the words after the wake word)]. "mid_line": a command with
        more speech after it on its line, where only a command ending the line runs; "wake_mid_sentence": "computer"
        ending a sentence it didn't start ("Okay computer. Log a call with ..."), a command in the sentences after
        it; "too_long": "computer" opening a sentence, then more words than a command is waited for (OPEN_WORDS)
        and no command. A command of a tool not set up here is none (here()): its words are passed over as any the
        scribe doesn't know are, and it is never named."""
        ending = self.trailing(text)
        if any(c.long for c in ending):  # asked about (long()): not passed over
            return []
        found = self.find(text)
        ending = {c.span for c in ending}
        missed = [("mid_line", c, c.phrase) for c in found if c.span not in ending]
        last = None
        for m in self.sentence.finditer(text):
            if m["opens"] is not None:
                last = m
                continue
            if re.search(r"\w", m["phrase"]):
                continue
            start = end = m.end()
            for _ in range(3):  # the next sentence, then with the one after, as find() reads on
                if end >= len(text.rstrip()) or self.sentence.match(text, end):
                    break
                end = NEXT_SENTENCE.match(text, end).end()
                c = self._match(re.sub(r"^[\W_]+|[\W_]+$", "", text[start:end]), (m.start(), end))
                if c and not c.unsure:
                    if (c := self.here(c)) is not None:
                        missed.append(("wake_mid_sentence", c, c.phrase))
                    break
        if last is not None and len(text[last.start("phrase"):].split()) > OPEN_WORDS \
                and not any(c.span[0] >= last.start() for c in found):
            missed.append(("too_long", None, text[last.start("phrase"):].strip()))
        return missed

    @staticmethod
    def strip(text, commands, replace=None):
        """The text without these command sentences; replace(command) may give text to put in a command's place."""
        for c in sorted(commands, key=lambda c: c.span[0], reverse=True):
            text = text[:c.span[0]] + ((replace(c) or "") if replace else "") + text[c.span[1]:]
        return text


# --- the regression set, and the command line ---

def words(text):
    """Words compared without case, spacing or punctuation at the ends."""
    return " ".join(re.sub(r"^[\W_]+|[\W_]+$", "", str(text or "")).lower().split())


def describe(c):
    if c is None:
        return "no command"
    if c.choices:
        return "asks which: " + " / ".join(c.labels) + f" ({c.why})"
    if c.long:
        return f"asks: {c.labels[0]} ({c.why})"
    if c.refused:
        return f"refused: {c.refused}"
    bits = [c.do] + ([c.rule["action"]] if c.rule.get("action") else [])
    bits += [f"text: {c.args['text']!r}"] if c.args.get("text") else []
    bits += [f"<{c.rule['text']}>"] if c.rule.get("text") else []
    bits += [f"{c.score:.2f}"] if c.score < CERTAIN else []
    bits += [f"({c.why})"] if c.why else []
    return " ".join(bits + (["(asks first)"] if c.unsure else []) + (["(waits for more words)"] if c.open_ended else []))


def sampled(grammar):
    """The grammar with its slots checked against the sample tracker (s2t/slots.py SAMPLE), for the regression
    set and the command line; as it is when it has a world of its own already, or no slots."""
    if grammar.world is not None or grammar.slots is None:
        return grammar
    grammar = copy.copy(grammar)
    grammar.world = lambda: SAMPLE
    return grammar


def in_world(grammar, changes):
    """The grammar reading against the sample tracker with a case's changes to it ("world: {unknown: true}": said
    with a phrase waiting to be taught), when the sample is what it reads against. A change the World has no field
    for goes into its extra, for your own commands' slot types (s2t/local_tools.py)."""
    if not changes or grammar.world is None or grammar.world() is not SAMPLE:
        return grammar
    grammar = copy.copy(grammar)
    fields = {f.name for f in dataclasses.fields(SAMPLE)}
    world = replace(SAMPLE, **{k: v for k, v in changes.items() if k in fields},
                    extra={**SAMPLE.extra, **{k: v for k, v in changes.items() if k not in fields}})
    grammar.world = lambda: world
    return grammar


def outcome(grammar, case):
    """The command a regression case makes: of its line, of its lines joined as the scribe joins held lines, or of
    its line as a recording's first, without the wake word."""
    if "lines" in case:
        text = case["lines"][0]
        for more in case["lines"][1:]:
            text = text.rstrip() + " " + more.strip().lstrip(".,;:!?… ")
        return grammar.joined(text)
    if case.get("first_line"):
        return grammar.bare(case["line"])
    cmds = grammar.trailing(case["line"])
    return cmds[-1] if cmds else None


def evaluate(grammar, path=EVAL, out=None):
    """Run the regression set: lines as Whisper wrote them, each with the command it must make, and lines that must
    stay speech. Cases marked by_meaning need the matcher by meaning and are skipped without it. Returns (right,
    tried, speech lines a command would run on)."""
    out = out or sys.stdout
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    grammar = sampled(grammar)
    meaning = bool(grammar.intents and grammar.intents.ready)
    right, tried, lines = 0, 0, []
    for case in data.get("commands", []):
        if case.get("by_meaning") and not meaning:
            continue
        tried += 1
        got = outcome(in_world(grammar, case.get("world")), case)
        have = {"do": got.do, "action": got.rule.get("action"), "source": got.rule.get("text"),
                "text": got.args.get("text")} if got else {}
        refused = case.get("refused")  # the line must be refused, for this reason (its words, or any with true)
        ok = got is not None and (case.get("ask") or not got.unsure) and bool(got.refused) == bool(refused) and (
            not refused or refused is True or refused.lower() in got.refused.lower()) and all(
            words(have.get(k)) == words(case[k]) if k == "text" else have.get(k) == case[k]
            for k in ("do", "action", "source", "text") if k in case)
        right += ok
        said = case.get("line") or " / ".join(case["lines"])
        lines.append(f"  {'ok ' if ok else 'XX '} {said.strip()[:72]:72} -> {describe(got)}")
    ran = 0
    for line in data.get("speech", []):
        cmds = [c for c in grammar.trailing(line) if not c.unsure and not c.refused]
        if cmds:
            ran += 1
            lines.append(f"  !!  speech taken as {describe(cmds[-1])}: {line.strip()}")
    out.write("\n".join(lines) + "\n")
    out.write(f"commands: {right}/{tried} right{'' if meaning else ' (by rule alone)'}; "
              f"speech: {ran}/{len(data.get('speech', []))} lines would run a command\n")
    return right, tried, ran


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="spoken commands: what a line makes, and the regression set")
    ap.add_argument("--no-intents", action="store_true", help="by the rules alone, without the matcher by meaning")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("test", help="the command a line, as Whisper writes it, makes")
    t.add_argument("line")
    sub.add_parser("eval", help="run tests/commands_eval.yaml: exit 1 if a case fails, 2 if the matcher by meaning "
                                "can't load (--no-intents runs the rules alone)")
    args = ap.parse_args(argv)
    # the eval: the whole catalog, on any computer, without the phrases learned on this one; a line tested: what it
    # makes on this computer, with its local.yaml
    eval_ = args.cmd == "eval"
    _, grammar = load(local=EXAMPLE if eval_ else True, learned=not eval_)
    if args.no_intents:
        grammar.intents = None
    elif grammar.intents is None and eval_:
        print("the eval needs intents.yaml for the matcher by meaning (--no-intents runs the rules alone)",
              file=sys.stderr)
        return 2
    elif grammar.intents:
        try:
            grammar.intents.load()
        except Exception as e:  # noqa: BLE001  no model: the rules alone decide, but the eval says it can't run
            if eval_:
                print(f"the matcher by meaning can't load ({e}), so the cases that need it can't run; "
                      "--no-intents runs the rules alone", file=sys.stderr)
                return 2
            print(f"(by rule alone: {e})")
            grammar.intents = None
    if eval_:
        right, tried, ran = evaluate(grammar)
        if right < tried or ran:
            print(f"FAILED: {tried - right} of {tried} commands wrong, {ran} speech lines would run a command",
                  file=sys.stderr)
            return 1
        return 0
    grammar = sampled(grammar)
    print("(read against made-up sample state, s2t/slots.py SAMPLE: its notes, windows and tracker companies, "
          "something said before, and a result of vimBot's; the scribe reads against this computer's)")
    line = args.line if args.line.startswith(" ") else " " + args.line  # the server's lines start with a space
    print(f"canonical: {canonical(line).strip()!r}")
    cmds = grammar.trailing(line)
    for c in cmds:
        print(f"-> {describe(c)}")
    if not cmds:
        at = grammar.opening(line)
        whole = grammar.joined(line) if at is not None else None
        lone = None if grammar.find(line) else grammar.alone(line)
        if whole:
            print(f"-> held for more words; with Enter, or when the recording ends: {describe(whole)}")
        elif at is not None:
            print("-> held for more words: no command yet")
        elif lone:
            when = ", while a question or a choice waits for it" if lone.rule.get("alone") == "asked" else ""
            print(f'-> speech: "{lone.phrase.lower()}" without the wake word, which the scribe notes but doesn\'t run'
                  f"{when}")
        else:
            print("-> speech")


def load(path=None, intents_path=None, local=False, learned=True):
    """(actions.yaml's config, its Grammar). intents.yaml's matcher comes along, unloaded: Grammar.intents.start()
    loads its model; without it, or without the package, the rules alone decide. local=True, as the scribe has it,
    reads local.yaml on top of the settings (s2t/config.py); a file's path reads that file instead, as the tests and
    the eval read EXAMPLE; False reads actions.yaml alone. A command for one of OWN_TOOLS whose section the settings
    lack stays, as a rule here and as an intent in intents.yaml, so that a line is read as on the author's computer,
    but isn't set up (Grammar.unset, Intents.unset): a line read as it is no command, and vimBot's model is never
    offered it. learned=False leaves the phrases learned on this computer (intents.local.yaml) out of the matcher, as
    the eval does."""
    path = path or os.path.join(ROOT, "actions.yaml")
    with open(path, encoding="utf-8") as f:
        config = yaml.safe_load(f) or {}
    if local:
        config = with_local(config, path, None if local is True else local)
    config.setdefault("wake_word", "computer")
    config.setdefault("settle", 1.5)
    config.setdefault("commands", [])
    config["commands"] = local_tools.placed(config, config["commands"])  # your own commands' rules among them
    local_tools.package(config)  # their tables (slot types among them), before the slots are checked
    unset = {tool for tool in OWN_TOOLS if tool not in config}
    intents = slots = None
    intents_path = intents_path or os.path.join(ROOT, "intents.yaml")
    if os.path.exists(intents_path):
        from s2t.intents import Intents
        intents = Intents(intents_path, extra=[f for f in [local_tools.intents_file(config)] if f], learned=learned)
        intents.unset = {name for name, intent in intents.intents.items()
                         if (intent.get("rule") or {}).get("do") in unset}
        slots = Slots(list(intents.intents.values()))
    return config, Grammar(config["wake_word"], config["commands"], intents, slots, unset)


if __name__ == "__main__":
    sys.exit(main())
