"""intents.yaml's examples against actions.yaml's rules. The rules are tried first and a certain one is trusted
outright, so a rule with free words in it ("type <anything>", "tracker task <anything>", "open the <anything> note")
can take an example meant for another command, or cut its words wrong ("type what I say" would type "what I say",
"add a tracker task to ..." would add to a note called whatever followed "to"); this finds such a case when a rule or
an example is added. An example with {text} is tried with each filling, and the rule's words must be the filling's. A
wrong cut in an example without {text} isn't seen ("open the app with my notes" opened a note called "App with my"),
nor a catch-all's guess, which the matcher by meaning weighs."""
import os
import re
import unittest

import yaml

from s2t.commands import CERTAIN, EXAMPLE, ROOT, Grammar, load, sampled, words
from test_intents import HAVE_MODEL

CONFIG, _ = load(local=EXAMPLE)
RULES = Grammar(CONFIG["wake_word"], CONFIG["commands"])  # the rules alone, without the matcher by meaning
with open(os.path.join(ROOT, "intents.yaml"), encoding="utf-8") as f:
    INTENTS = yaml.safe_load(f)["intents"]

# vimBot reads its words as an instruction, so words around them do no harm ("to sort the lines", "how do I ...");
# every other command uses its words as they are: typed, a company looked up, a note's name.
INSTRUCTIONS = {"vim/clipboard", "vim/command"}
ARTICLE = re.compile(r"^(?:the|a|an|my|our) ")
# another command that does what the example asks: {intent: {(do, action, text)}}
SAME = {}

# Taken by another rule, or cut wrong, and not fixed yet: (intent, example). Fixing one fails
# this test until it is taken off the list, so the list only shrinks.
KNOWN = {
    # the right command, other words
    ("notebook/journal", "jot down {text}"),  # "the parcel comes" into a note called "Monday"
    ("notebook/journal", "write down that {text}"),
    ("notebook/journal", "put in the journal that {text}"),
    ("notebook/journal", "write this down, {text}"),
}

# Still misread by the whole reading: none now. The last ones were fixed by "end this note" moved to notebook/end
# (which ends the recording when no note is being taken), and the cut by meaning given places, before, skip and more
# anchors (s2t/intents.py span()), its words as written ("on-call").
KNOWN_WITH_SLOTS = set()


def taken(intent, example, filling, grammar=None):
    """What the rules make of the example, when that isn't the intent's command with the filling as its words. Given
    a grammar, what its whole reading makes (the slots checked, the other readings by meaning): a choice that
    offers the intent's command counts as right, a refusal as wrong."""
    phrase = example.replace("{text}", filling) if filling is not None else example
    found = (grammar or RULES).trailing(f" Computer, {phrase}.")
    c = found[-1] if found else None
    if c is None or (grammar is None and c.score < CERTAIN):
        return None
    if c.refused:
        return f"refused: {c.refused}"
    judged = [judge(intent, filling, option) for option in c.choices or [c]]
    if None in judged:
        return None
    return judged[0] if not c.choices else f"asks which: {c.labels}"


def judge(intent, filling, c):
    """None when the command is the intent's, with the filling as its words; else what it is instead."""
    rule, name = intent["rule"], intent["intent"]
    got = (c.do, c.rule.get("action"), c.rule.get("text"))
    if got in SAME.get(name, ()):
        return None
    if got != (rule["do"], rule.get("action"), rule.get("text")):
        return f"{c.do} {c.rule.get('action') or ''} {c.args}"
    spec = intent.get("argument") or {}
    if filling is None or spec.get("whole"):
        return None
    said = words(c.args.get("text") or c.args.get("name"))
    want = words(filling)
    if name in INSTRUCTIONS:
        return None if want in said else f"words {said!r}"
    for connector in spec.get("after", []):  # "that the parcel comes": the intent's own connector before the words
        said = re.sub(rf"^{re.escape(words(connector))} ", "", said)
    return None if ARTICLE.sub("", said) == ARTICLE.sub("", want) else f"words {said!r}"


def misfires(grammar=None):
    """{(intent, example): what it makes instead} over every example, each filling, the first misfire of each."""
    found = {}
    for intent in INTENTS:
        for example in intent.get("examples", []):
            fillings = intent.get("fillings") or ["Frostline"] if "{text}" in example else [None]
            for filling in fillings:
                if (got := taken(intent, example, filling, grammar)):
                    found.setdefault((intent["intent"], example), f"{filling!r} -> {got}" if filling else got)
                    break
    return found


class ExamplesTest(unittest.TestCase):
    def test_no_rule_takes_an_example_for_another_command_or_cuts_its_words_wrong(self):
        found = misfires()
        new = {k: v for k, v in found.items() if k not in KNOWN}
        if new:
            self.fail("taken by a rule as another command, or with other words (widen the rule meant, move the rule "
                      "that takes it below it, or reword the example):\n"
                      + "\n".join(f"  {intent}: {example!r}: {got}" for (intent, example), got in new.items()))
        if KNOWN - set(found):
            self.fail(f"fixed now, so take these off KNOWN: {sorted(KNOWN - set(found))}")


@unittest.skipUnless(HAVE_MODEL, "sentence-transformers isn't installed")
class WithSlotsTest(unittest.TestCase):
    """The examples through the scribe's whole reading: the rules, the slots checked against the sample tracker
    (s2t/slots.py), and the readings by meaning (the model, on the CPU). What still misfires is KNOWN_WITH_SLOTS,
    which only shrinks; a misfire the slots made is never on it."""

    @classmethod
    def setUpClass(cls):
        _, grammar = load(local=EXAMPLE)
        grammar.intents.load()
        cls.grammar = sampled(grammar)

    def test_the_whole_reading_makes_each_example_its_own_command(self):
        found = misfires(self.grammar)
        new = {k: v for k, v in found.items() if k not in KNOWN_WITH_SLOTS}
        if new:
            self.fail("read as another command, refused, or with other words:\n"
                      + "\n".join(f"  {intent}: {example!r}: {got}" for (intent, example), got in new.items()))
        if KNOWN_WITH_SLOTS - set(found):
            self.fail(f"fixed now, so take these off KNOWN_WITH_SLOTS: {sorted(KNOWN_WITH_SLOTS - set(found))}")


if __name__ == "__main__":
    unittest.main()
