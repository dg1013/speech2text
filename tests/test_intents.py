import io
import os
import tempfile
import unittest

from s2t import intents as module
from s2t.intents import Intents, argument, normalize

try:
    import sentence_transformers  # noqa: F401
    HAVE_MODEL = True
except ImportError:
    HAVE_MODEL = False

_loaded = None


def loaded():
    """One model for all the tests here (about 2 s to load)."""
    global _loaded
    if _loaded is None:
        _loaded = Intents(local=os.path.join(tempfile.mkdtemp(), "intents.local.yaml"))
        _loaded.load()
    return _loaded


class NormalizeTest(unittest.TestCase):
    def test_whispers_spellings_fillers_and_punctuation(self):
        self.assertEqual(normalize(" Computer, um, Vimbit. Open the Flip board!"), "vimbot open the clipboard")
        self.assertEqual(normalize("use VIM bot on the clip-board to: sort"), "use vimbot on the clipboard to: sort")

    def test_the_argument_after_a_connector_or_the_anchor(self):
        spec = {"anchors": ["clipboard", "vim", "vimbot"], "after": ["to", "and", "so that"]}
        self.assertEqual(argument("use vim on the last copied item from the clipboard to make it lowercase", spec),
                         "make it lowercase")
        self.assertEqual(argument("vimbot, edit the clipboard and sort the lines", spec), "sort the lines")
        self.assertEqual(argument("load the copied text into vim so that I can fix it", spec), "I can fix it")
        self.assertEqual(argument("open the clipboard in vim", spec), "")
        direct = {"anchors": ["task"], "after": ["to"], "direct": True}
        self.assertEqual(argument("tracker task, email the office", direct), "email the office")
        self.assertEqual(argument("add a task to update my resume", direct), "update my resume")

    def test_a_place_the_words_before_an_anchor_and_words_skipped(self):
        vim = {"anchors": ["clipboard", "copied", "vim"], "after": ["to", "and", "so that"], "places": ["in vim", "into vim"]}
        self.assertEqual(argument("the clipboard, in vim, make it lowercase", vim), "make it lowercase")
        self.assertEqual(argument("put what I copied into vim and sort the lines", vim), "sort the lines")
        self.assertEqual(argument("open the clipboard in vim", vim), "")
        files = {"anchors": ["file"], "direct": True, "before": ["as the", "the current"]}
        self.assertEqual(argument("select the quarterly report as the file", files), "the quarterly report")
        self.assertEqual(argument("make Q3-plan.docx the current file", files), "Q3-plan.docx")
        self.assertEqual(argument("use the file budget", files), "budget")
        question = {"anchors": ["question"], "after": [":"], "direct": True, "skip": ["was"]}
        self.assertEqual(argument("one question was why this company", question), "why this company")

    def test_the_words_come_back_as_written(self):
        task = {"anchors": ["task"], "after": ["to"], "direct": True}
        self.assertEqual(argument("add a task to call the on-call lead, don't wait", task),
                         "call the on-call lead, don't wait")
        self.assertEqual(argument("add a task to back up my computer, please", task), "back up my computer")


@unittest.skipUnless(HAVE_MODEL, "sentence-transformers isn't installed")
class MatchTest(unittest.TestCase):
    def test_paraphrases_find_their_intent(self):
        i = loaded()
        for say, intent in [("put what I copied into vim and tidy it up", "vim/clipboard"),
                            ("remind me to email the office", "tracker/task"),
                            ("stop listening", "scribe/stop"), ("copy the last thing I said", "windows/copy_last")]:
            found = i.match(say)
            self.assertIsNotNone(found, say)
            self.assertEqual(found[0], intent, say)

    def test_ordinary_sentences_are_no_command(self):
        i = loaded()
        for say in ("The meeting moved to Thursday afternoon.", "We compared three reward models on the held out set."):
            found = i.match(say)
            self.assertTrue(found is None or found[2] == "ask", (say, found))

    def test_bare_keeps_to_the_intents_allowed_without_the_wake_word(self):
        i = loaded()
        self.assertIsNone(i.match("copy the last thing I said", bare=True))  # copy isn't bare
        self.assertEqual(i.match("stop listening", bare=True)[0], "scribe/stop")

    def test_learning_adds_an_example_to_the_file_and_the_index(self):
        i = loaded()
        before = len(i.index.rows)
        self.assertTrue(i.learn("Chuck the clipboard into vim", "vim/clipboard"))
        self.assertFalse(i.learn("Chuck the clipboard into vim", "vim/clipboard"))  # once
        self.assertEqual(len(i.index.rows), before + 1)
        with open(i.local, encoding="utf-8") as f:
            self.assertIn("chuck the clipboard into vim", f.read())
        self.assertEqual(i.match("chuck the clipboard into vim")[0], "vim/clipboard")

    def test_the_evaluation_set_meets_its_targets(self):
        out = io.StringIO()
        result = module.evaluate(loaded(), out=out)
        self.assertGreaterEqual(result.right / result.positives, module.TARGET, out.getvalue())
        self.assertEqual(result.ran, 0, out.getvalue())
        self.assertTrue(result.met)


if __name__ == "__main__":
    unittest.main()
