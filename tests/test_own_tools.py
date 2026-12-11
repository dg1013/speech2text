"""The author's own tools (OWN_TOOLS in s2t/commands.py) are set up where the settings have their sections, as
local.yaml does on the author's computer and local.example.yaml does for the tests. Anywhere else their rules and
intents are there all the same, so a line is read as on the author's computer, but a line read as one of their
commands is no command: its words stay in the note as any words the scribe doesn't know, nothing asks about them,
vimBot's model isn't asked what they mean, and their commands are never named or offered. The classes after the
first load the matcher by meaning."""
import os
import tempfile
import unittest
from dataclasses import replace

import yaml

from s2t.commands import EVAL, EXAMPLE, OWN_TOOLS, Command, describe, in_world, load, outcome, sampled
from s2t.dispatch import Dispatcher
from s2t.guess import offered
from test_commands import FakeScribe, FakeSession, FakeWindows, note, seg
from test_intents import HAVE_MODEL

TMP = tempfile.mkdtemp()
LINES = [  # a command of each of those tools, as the live server writes it
    " Computer, tracker task: send Frostline the contract.",
    " Computer, log call with Frostline: they want a second meeting.",
    " Computer, open the tracker.",
    " Computer, check the file for AI.",
    " Computer, vim: wrap the paragraph at sixty columns.",
    " Computer, edit the clipboard.",
    " Computer, check suitability for the analyst role at Halvorsen using the resume analyst draft.",
]


def without(*tools):
    """local.example.yaml without these tools' sections: the author's computer with those tools switched off."""
    with open(EXAMPLE, encoding="utf-8") as f:
        settings = yaml.safe_load(f)
    for tool in tools:
        del settings[tool]
    path = os.path.join(TMP, "without-" + "-".join(tools) + ".yaml")
    with open(path, "w", encoding="utf-8") as f:
        yaml.safe_dump(settings, f)
    return path


def rules_alone(**kw):
    _, grammar = load(**kw)
    grammar.intents = None  # the rules alone, as before the model has loaded
    return sampled(grammar)


def by_meaning(**kw):
    """(the config, its grammar with the matcher by meaning loaded), no phrases learned on this computer among its
    examples, and none saved."""
    config, grammar = load(**kw)
    grammar.intents.learned, grammar.intents.local = {}, os.path.join(TMP, "intents.local.yaml")
    grammar.intents.load()
    return config, grammar


class OwnToolsTest(unittest.TestCase):
    def test_with_the_example_settings_each_line_makes_its_tools_command(self):
        grammar = rules_alone(local=EXAMPLE)
        for line in LINES:
            self.assertTrue([c for c in grammar.trailing(line) if c.do in OWN_TOOLS], line)

    def test_without_their_settings_their_rules_and_intents_are_there_but_not_set_up(self):
        config, grammar = load()  # actions.yaml alone, as on a computer without local.yaml
        self.assertEqual(grammar.unset, set(OWN_TOOLS))
        self.assertTrue([c for c in config["commands"] if c.get("do") in OWN_TOOLS])  # lines read as the author's are
        theirs = {name for name, i in grammar.intents.intents.items() if i["rule"].get("do") in OWN_TOOLS}
        self.assertTrue(theirs)
        self.assertEqual(grammar.intents.unset, theirs)
        self.assertNotIn("guess", config)  # vimBot's model is never asked either (s2t/dispatch.py)

    def test_without_their_settings_a_line_for_them_is_no_command(self):
        grammar = rules_alone()
        for line in LINES:
            self.assertEqual(grammar.trailing(line), [], line)
            self.assertIsNone(grammar.joined(line), line)
            self.assertTrue(grammar.not_set_up(line), line)  # so vimBot's model isn't asked about it
        self.assertFalse(grammar.not_set_up(" Computer, sing me a song."))  # words no computer knows: it may be

    def test_their_words_are_speech_so_a_command_before_them_no_longer_ends_the_line(self):
        grammar = rules_alone()
        both = " Computer, copy that. Computer, check the file for AI."
        self.assertEqual(grammar.trailing(both), [])
        self.assertEqual([c.do for c in grammar.find(both)], ["clipboard"])
        self.assertEqual([(why, c and c.do) for why, c, _ in grammar.missed(both)], [("mid_line", "clipboard")])
        self.assertEqual([c.do for c in grammar.trailing(" Computer, check the file for AI. Computer, copy that.")],
                         ["clipboard"])
        mine = rules_alone(local=EXAMPLE)
        self.assertEqual([c.do for c in mine.trailing(both)], ["clipboard", "detector"])  # on the author's computer

    def test_a_tool_left_out_of_the_settings_is_switched_off_alone(self):
        grammar = rules_alone(local=without("detector"))
        self.assertEqual(grammar.unset, {"detector"})
        self.assertEqual(grammar.trailing(" Computer, check the file for AI."), [])
        self.assertEqual([c.do for c in grammar.trailing(" Computer, open the tracker.")], ["tracker"])

    def test_a_choice_between_readings_leaves_theirs_out(self):
        grammar = rules_alone()
        note_it = Command({"do": "notebook", "action": "add"}, {}, "jot down Frostline called", (0, 30))
        task = Command({"do": "tracker", "action": "task"}, {}, "jot down Frostline called", (0, 30))
        choice = replace(task, unsure=True, choices=[task, note_it], labels=["a task", "a note"],
                         why='not "where an application stands": no company called "jot"', instead="tracker/standing")
        one = grammar.here(choice)
        self.assertEqual((one.do, one.unsure, one.choices, one.labels), ("notebook", True, None, ["a note"]))  # asked
        self.assertEqual((one.why, one.instead), ("", ""))  # without naming the reading it isn't
        self.assertIsNone(grammar.here(replace(choice, choices=[task, task], labels=["a task", "a task"])))
        kept = grammar.here(replace(choice, instead="notebook/add"))
        self.assertEqual(kept.why, choice.why)
        mine = rules_alone(local=EXAMPLE)
        self.assertIs(mine.here(choice), choice)  # on the author's computer: as read


@unittest.skipUnless(HAVE_MODEL, "sentence-transformers isn't installed")
class EvalLinesTest(unittest.TestCase):
    """The commands eval's lines (tests/commands_eval.yaml), read with the matcher by meaning on the author's
    computer and on one without the author's settings."""

    @classmethod
    def setUpClass(cls):
        cls.author, cls.other = sampled(by_meaning(local=EXAMPLE)[1]), sampled(by_meaning()[1])
        with open(EVAL, encoding="utf-8") as f:
            cls.cases = (yaml.safe_load(f) or {}).get("commands", [])

    @staticmethod
    def made(grammar, case):
        return outcome(in_world(grammar, case.get("world")), case)

    def test_each_line_is_no_command_where_the_author_reads_one_of_theirs_and_as_the_author_reads_it_elsewhere(self):
        theirs = anyones = 0
        for case in self.cases:
            said = case.get("line") or " / ".join(case["lines"])
            mine, other = self.made(self.author, case), self.made(self.other, case)
            if mine is not None and mine.do in OWN_TOOLS:
                theirs += 1
                self.assertIsNone(other, f"{said} -> {describe(other)}")
            else:
                anyones += 1
                self.assertEqual(describe(other), describe(mine), said)
        self.assertGreater(theirs, 30)
        self.assertGreater(anyones, 40)


@unittest.skipUnless(HAVE_MODEL, "sentence-transformers isn't installed")
class ScribeTest(unittest.TestCase):
    """As the scribe takes such a line: on the author's computer with the detector's section taken out of the settings,
    and vimBot's guesses on."""

    @classmethod
    def setUpClass(cls):
        cls.config, cls.grammar = by_meaning(local=without("detector"))

    def setUp(self):
        self.scribe = FakeScribe()
        self.d = Dispatcher(self.config, self.grammar, self.scribe)
        self.d.windows = FakeWindows()
        self.d.guess.on = True  # as local.yaml's guess: has it (the tests' S2T_GUESS=off aside); never reached here
        self.session = FakeSession()

    def said(self, start, text):
        return self.d.final(seg(start, text), self.session)

    def test_the_words_stay_in_the_note_as_any_the_scribe_does_not_know_and_no_model_is_asked(self):
        kept = self.said(3, " Computer, check the file for AI.") + self.d.release(self.session)
        self.assertEqual(note(kept), [" Computer, check the file for AI."])
        self.assertTrue(self.d.queue.empty())  # nothing run or asked about, and no guess by vimBot's model
        [unknown] = [n for n in self.scribe.notes if "no command I know" in n]
        self.assertTrue(unknown.startswith('heard "Computer, check the file for AI.", which is no command I know, so '
                                           'it stays'))
        self.assertNotIn("AI-written", unknown.split("so it stays in the note.")[1])  # the nearest named is set up here
        self.assertTrue(unknown.endswith('e.g. "computer, that was: copy that"'))

    def test_words_no_computer_knows_are_still_asked_of_vimbots_model(self):
        self.said(3, " Computer, sing me a song.")
        self.d.release(self.session)
        self.assertEqual(self.d.queue.get_nowait()[0], "guess")

    def test_vimbots_model_is_never_offered_their_commands(self):
        names = [c[0] for c in offered(self.grammar.intents, "check the file for AI")]
        self.assertFalse([n for n in names if n.startswith("detector/")])
        self.assertTrue([n for n in names if n.startswith("tracker/")])  # the tools still set up are

    def test_teaching_a_phrase_as_one_of_their_commands_teaches_nothing(self):
        self.said(3, " Computer, sing me a song.")
        correction = seg(8, " Computer, that was: check the file for AI.")
        self.d.settled(correction, self.session)
        self.d.final(correction, self.session)
        self.assertIn('no command is called "check the file for AI"', self.scribe.notes)
        self.assertEqual(self.grammar.intents.learned, {})


if __name__ == "__main__":
    unittest.main()
