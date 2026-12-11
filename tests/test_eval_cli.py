"""The evaluations as checks a script or CI can rely on: a missed target, or a model that can't load, is a failing
exit status, and the held-out set stays held out."""
import contextlib
import io
import unittest
from unittest import mock

import yaml

from s2t import commands, intents
from s2t.commands import EXAMPLE, load
from s2t.intents import SETS, Intents, Result, examples_of, normalize


def quietly(fn, *args):
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()) as err:
        return fn(*args), err.getvalue()


class CommandsEvalExitTest(unittest.TestCase):
    def test_the_rules_alone_pass(self):
        self.assertEqual(quietly(commands.main, ["--no-intents", "eval"])[0], 0)

    def test_a_failing_case_fails_the_run(self):
        with mock.patch.object(commands, "evaluate", return_value=(95, 96, 0)):
            code, err = quietly(commands.main, ["--no-intents", "eval"])
        self.assertEqual(code, 1)
        self.assertIn("FAILED", err)
        with mock.patch.object(commands, "evaluate", return_value=(96, 96, 1)):  # speech taken as a command
            self.assertEqual(quietly(commands.main, ["--no-intents", "eval"])[0], 1)

    def test_a_model_that_cannot_load_fails_rather_than_testing_less(self):
        with mock.patch.object(Intents, "load", side_effect=OSError("no such model in the cache")):
            code, err = quietly(commands.main, ["eval"])
        self.assertEqual(code, 2)
        self.assertIn("--no-intents", err)

    def test_testing_a_line_says_it_reads_against_made_up_state(self):
        with mock.patch.object(Intents, "load", side_effect=OSError("no model")):
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                commands.main(["--no-intents", "test", "computer, type hello world into Notepad"])
        self.assertIn("made-up sample state", out.getvalue())
        self.assertIn("-> type", out.getvalue())


class IntentsEvalExitTest(unittest.TestCase):
    def test_a_model_that_cannot_load_fails(self):
        with mock.patch.object(Intents, "load", side_effect=OSError("no such model in the cache")):
            code, err = quietly(intents.main, ["eval"])
        self.assertEqual(code, 2)
        self.assertIn("can't load", err)

    def test_a_missed_target_fails(self):
        with mock.patch.object(Intents, "load"), \
                mock.patch.object(intents, "evaluate", return_value=Result(right=60, positives=76, negatives=64)):
            self.assertEqual(quietly(intents.main, ["eval"])[0], 1)
        with mock.patch.object(Intents, "load"), \
                mock.patch.object(intents, "evaluate", return_value=Result(right=76, positives=76, ran=1)):
            self.assertEqual(quietly(intents.main, ["eval", "--set", "heldout"])[0], 1)
        with mock.patch.object(Intents, "load"), \
                mock.patch.object(intents, "evaluate", return_value=Result(right=70, positives=76, negatives=64)):
            self.assertEqual(quietly(intents.main, ["eval"])[0], 0)

    def test_the_eval_leaves_out_phrases_learned_here(self):
        made = []
        real = Intents.__init__

        def spy(self, *args, **kwargs):
            made.append(kwargs.get("learned", True))
            real(self, *args, **kwargs)
        with mock.patch.object(Intents, "__init__", spy), mock.patch.object(Intents, "load", side_effect=OSError("x")):
            quietly(intents.main, ["eval"])
            quietly(commands.main, ["eval"])
        self.assertEqual(made, [False, False])


class ResultTest(unittest.TestCase):
    def test_it_still_unpacks_as_the_four_numbers_it_once_was(self):
        result = Result(right=70, positives=76, ran=0, asked=5, wrong_run=2)
        right, positives, ran, asked = result
        self.assertEqual((right, positives, ran, asked, result[0], result[1]), (70, 76, 0, 5, 70, 76))


class HeldOutSetTest(unittest.TestCase):
    """The held-out set tests the matcher on phrases it has never seen: none is an example, and the rules take none
    of its positives (they would never reach the matcher) nor any of its negatives."""

    def test_nothing_in_it_is_an_example_or_taken_by_the_rules(self):
        with open(SETS["heldout"][0], encoding="utf-8") as f:
            data = yaml.safe_load(f)
        known = examples_of(Intents(learned=False))
        _, grammar = load(local=EXAMPLE, learned=False)
        grammar.intents = None  # the rules alone
        for case in data["positives"]:
            self.assertNotIn(normalize(case["say"]), known, case["say"])
            self.assertEqual([c.do for c in grammar.trailing(f" Computer, {case['say']}.")], [], case["say"])
        for sentence in data["negatives"]:
            self.assertNotIn(normalize(sentence), known, sentence)
            self.assertEqual(grammar.trailing(f" Computer, {sentence}"), [], sentence)
        self.assertGreaterEqual((len(data["positives"]), len(data["negatives"])), (30, 30))

    def test_none_of_the_author_only_tools_is_in_it(self):
        with open(SETS["heldout"][0], encoding="utf-8") as f:
            data = yaml.safe_load(f)
        self.assertFalse({c["intent"].split("/")[0] for c in data["positives"]} & set(commands.OWN_TOOLS))


if __name__ == "__main__":
    unittest.main()
