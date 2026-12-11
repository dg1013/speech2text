"""The wake-word spotter (s2t/spotter.py), and the wake word put back where the live server lost it (Grammar.woken,
Dispatcher._woken)."""
import asyncio
import json
import os
import tempfile
import unittest
import wave

from s2t import usage
from s2t.capture import BYTES_PER_SECOND
from s2t.dispatch import Dispatcher
from s2t.spotter import KEYWORD, MODEL, Heard, Spotter
from test_commands import CONFIG, GRAMMAR, FakeScribe, FakeSession, FakeWindows, seg

try:
    import sherpa_onnx  # noqa: F401
    HAVE_MODEL = os.path.isfile(os.path.join(MODEL, "tokens.txt"))
except ImportError:
    HAVE_MODEL = False


def woke(start, text):
    """A line the spotter heard "computer" open: 0.9 s in, as "computer" ends."""
    return {**seg(start, text), "wake": start + 0.9}


class HeardTest(unittest.TestCase):
    def test_a_detection_near_a_lines_start_says_the_wake_word_opened_it(self):
        heard = Heard()
        heard.times = [10.9, 30.0]
        self.assertEqual(heard.at(10.0), 10.9)  # "computer" ended 0.9 s into the line
        self.assertEqual(heard.at(11.5), 10.9)  # the line starts at the next word: the server lost its first
        self.assertIsNone(heard.at(12.0))  # from the line before
        self.assertIsNone(heard.at(8.0))  # too far into the line to be its first word


class WokenTest(unittest.TestCase):
    def test_the_wake_word_goes_back_in_front_of_the_words(self):
        self.assertEqual(GRAMMAR.woken(" Copy that."), (" Computer, Copy that.", 0))
        said, _ = GRAMMAR.woken(" Stop recording.")
        self.assertEqual([c.do for c in GRAMMAR.trailing(said)], ["stop"])

    def test_or_in_place_of_the_words_the_server_wrote_for_it(self):
        self.assertEqual(GRAMMAR.woken(" come on stop recording"), (" Computer, stop recording", 2))
        self.assertEqual(GRAMMAR.woken(" Okay, stop recording."), (" Computer, stop recording.", 1))

    def test_not_where_the_wake_word_is_there_or_no_command_comes_of_it(self):
        self.assertIsNone(GRAMMAR.woken(" Computer, copy that."))
        self.assertIsNone(GRAMMAR.woken(" My computer froze again."))  # the "computer" the spotter heard
        self.assertIsNone(GRAMMAR.woken(" The weather is nice today."))
        self.assertIsNone(GRAMMAR.woken(" Here is my idea. Copy that."))  # a command after speech: not the wake word's


class DispatchWokenTest(unittest.TestCase):
    def setUp(self):
        self.scribe = FakeScribe()
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = self.windows = FakeWindows()
        self.session = FakeSession()

    def settled(self, line):
        return self.d.settled(line, self.session)

    def final(self, line):
        return self.d.final(line, self.session)

    def drain(self):
        async def go():
            worker = asyncio.create_task(self.d.run())
            while not self.d.queue.empty():
                await asyncio.sleep(0)
            await asyncio.sleep(0.01)
            worker.cancel()
        asyncio.run(go())

    def spotter_notes(self):
        return [n for n in self.scribe.notes if 'heard "computer" in the audio' in n]

    def test_a_command_whose_wake_word_the_server_lost_runs_once_and_stays_out_of_the_note(self):
        line = woke(10, " Copy that.")
        self.settled(line)
        kept = self.final(line)
        self.drain()
        self.assertEqual(self.windows.copied, ["The first thing I said."])
        self.assertEqual([(k["text"], k.get("command")) for k in kept], [(" Computer, Copy that.", True)])
        self.assertEqual(len(self.spotter_notes()), 1)  # settled, then final: said once
        self.assertIn('"Copy that." read as "Computer, Copy that."', self.spotter_notes()[0])

    def test_in_place_of_the_words_the_server_wrote_for_it(self):
        line = woke(20, " come here type hello world.")
        self.settled({**line, "wait": 3})  # a command taking your words waits for the longer pause
        self.final(line)
        self.drain()
        self.assertEqual(self.windows.typed, ["hello world"])

    def test_a_lone_command_with_a_word_after_it(self):
        line = woke(30, " uh stop recording please")  # no rule takes "please"; alone() allows two words besides
        self.settled(line)
        self.assertIn("stop", [coro.cr_code.co_name for coro in self.scribe.later_calls])
        self.assertIn('read as "Computer, stop recording."', self.spotter_notes()[0])

    def test_without_the_spotter_the_line_stays_speech(self):
        kept = self.final(seg(10, " Copy that."))
        self.drain()
        self.assertEqual(self.windows.copied, [])
        self.assertEqual([k["text"] for k in kept if not k.get("command")], [" Copy that."])
        self.assertEqual(self.spotter_notes(), [])

    def test_a_line_that_makes_no_command_stays_as_it_was(self):
        line = woke(40, " The weather is nice today.")
        self.settled(line)
        kept = self.final(line)
        self.assertEqual([(k["text"], k.get("command")) for k in kept], [(" The weather is nice today.", None)])
        self.assertEqual(len(self.spotter_notes()), 1)
        self.assertIn("no command follows it", self.spotter_notes()[0])

    def test_a_wake_word_the_server_heard_is_left_as_it_is(self):
        line = woke(50, " Computer, copy that.")
        self.settled(line)
        self.drain()
        self.assertEqual(self.windows.copied, ["The first thing I said."])
        self.assertEqual(self.spotter_notes(), [])

    def test_the_usage_log_counts_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            usage.log_path, before = os.path.join(tmp, "usage.jsonl"), usage.log_path
            try:
                line = woke(10, " Copy that.")
                self.settled(line)
                self.final(line)
                self.drain()
                self.settled(woke(40, " The weather is nice today."))
                with open(usage.log_path) as f:
                    events = [json.loads(raw) for raw in f]
            finally:
                usage.log_path = before
        self.assertEqual([(e["event"], e.get("outcome"), e.get("replaced"), e.get("via")) for e in events],
                         [("spotted", "command", 0, None), ("command", "done", None, "spotter"),
                          ("spotted", "speech", None, None)])


class FakeCapture:
    """All of the audio at once, as a capture whose input has ended."""

    def __init__(self, audio):
        self.buf, self.base, self.head, self.done = audio, 0, len(audio), True

    def read(self, pos, limit=BYTES_PER_SECOND // 2):
        return self.buf[pos - self.base:pos - self.base + limit]

    async def wait(self, pos):
        pass


class SpotterTest(unittest.TestCase):
    def test_without_its_model_it_is_off_and_says_so(self):
        news = []
        spotter = Spotter(model="/nonexistent/kws")
        spotter.note = news.append
        spotter._load()
        self.assertFalse(spotter.ready)
        self.assertTrue(news[0].startswith("wake-word spotter off ("), news)
        heard = Heard()
        asyncio.run(spotter.follow(FakeCapture(bytes(BYTES_PER_SECOND)), heard))  # returns: nothing to listen with
        self.assertEqual(heard.times, [])

    @unittest.skipUnless(HAVE_MODEL, "sherpa-onnx or its model isn't installed (s2t/spotter.py)")
    def test_the_model_hears_a_keyword_where_it_is_said_and_nothing_in_silence(self):
        """Over the model's own test recording (LibriSpeech, in its folder) with that recording's keyword; the
        recording isn't in this repo."""
        with wave.open(os.path.join(MODEL, "test_wavs", "0.wav")) as w:
            audio = w.readframes(w.getnframes())
        with tempfile.TemporaryDirectory() as tmp:
            for keyword, sound, expected in (("▁ L IGHT ▁UP @LIGHT_UP", audio, 1), (KEYWORD, audio, 0),
                                             (KEYWORD, bytes(3 * BYTES_PER_SECOND), 0)):
                spotter = Spotter(keyword=keyword, keywords=os.path.join(tmp, "keywords.txt"))
                spotter.kws = spotter.load()
                heard = Heard()
                asyncio.run(spotter.follow(FakeCapture(sound), heard))
                self.assertEqual(len(heard.times), expected, keyword)
                self.assertTrue(all(0 < t <= len(sound) / BYTES_PER_SECOND for t in heard.times))


if __name__ == "__main__":
    unittest.main()
