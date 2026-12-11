"""Each recording's lines are its own: times start at zero with every recording, so what the dispatcher remembers of a
line (a command run, a line typed, an answer given, a line collected into a note) is kept per recording. A line a
reconnect resends is still the line seen before; a line of the next recording that starts at the same second is not."""
import asyncio
import os
import tempfile
import unittest

from s2t.dispatch import RECORDINGS_KEPT, Dispatcher
from s2t.sinks.notebook import Notebook
from test_commands import CONFIG, GRAMMAR, FakeScribe, FakeSession, FakeWindows, note, seg, shown
from test_notebook import FakeNotesApp, OpeningWindows, read


class Recording(FakeSession):
    def __init__(self, name, said):
        super().__init__()
        self.name = name
        self.segments = [seg(0, said)]


class TwoRecordingsTest(unittest.TestCase):
    def setUp(self):
        self.scribe = FakeScribe()
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = self.windows = FakeWindows()
        self.first = Recording("2026-01-01/090000", " The first idea.")
        self.second = Recording("2026-01-01/091500", " The second idea.")

    def drain(self):
        async def go():
            worker = asyncio.create_task(self.d.run())
            while not self.d.queue.empty():
                await asyncio.sleep(0)
            await asyncio.sleep(0.01)
            worker.cancel()
        asyncio.run(go())

    def test_the_same_command_at_the_same_time_of_two_recordings_runs_in_each(self):
        for recording in (self.first, self.second):
            line = seg(3.0, " Computer, copy that.")
            self.d.settled(line, recording)
            self.d.final(line, recording)
        self.drain()
        self.assertEqual(self.windows.copied, ["The first idea.", "The second idea."])

    def test_a_line_resent_after_a_reconnect_runs_its_command_once(self):
        self.d.settled(seg(3.0, " Computer, copy that."), self.first)
        self.d.final(seg(3.0, " Computer, copy that."), self.first)
        resent = self.d.final(seg(3.3, " Computer, copy that."), self.first)  # the server heard it again
        self.drain()
        self.assertEqual(self.windows.copied, ["The first idea."])
        self.assertEqual((note(resent), shown(resent)), ([], [" Computer, copy that."]))

    def test_an_old_recording_finishing_while_the_next_one_records(self):
        self.d.settled(seg(3.0, " Computer, copy that."), self.first)
        self.d.settled(seg(3.1, " Computer, copy that."), self.second)  # "new note": the next one records already
        late = self.d.final(seg(3.0, " Computer, copy that."), self.first)  # the old one's last words arrive
        self.d.final(seg(3.1, " Computer, copy that."), self.second)
        self.drain()
        self.assertEqual(self.windows.copied, ["The first idea.", "The second idea."])
        self.assertEqual(shown(late), [" Computer, copy that."])

    def test_dictation_types_a_line_at_the_same_time_of_the_next_recording(self):
        self.d.set_dictation(True)
        self.d.settled(seg(5.0, " Hello there."), self.first)
        self.d.settled(seg(5.0, " Hello there."), self.first)  # the same line, settled again
        self.d.settled(seg(5.2, " Hello again."), self.second)
        self.drain()
        self.assertEqual(self.windows.typed, ["Hello there. ", "Hello again. "])

    def test_old_recordings_histories_are_let_go(self):
        recordings = [Recording(f"2026-01-01/1000{i:02d}", " Words.") for i in range(RECORDINGS_KEPT + 3)]
        for recording in recordings:
            self.d.settled(seg(3.0, " Computer, copy that."), recording)
        self.assertEqual(len(self.d._histories), RECORDINGS_KEPT)
        self.assertIs(list(self.d._histories)[-1], recordings[-1])


class TwoRecordingsNoteTest(unittest.TestCase):
    """A note taken goes on into the next recording ("computer, new note" keeps it open), and a title asked for in one
    recording is answered there."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.scribe = FakeScribe()
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = OpeningWindows()
        self.d.notebook = Notebook({"folder": self.tmp.name})
        self.d.notes_app = FakeNotesApp()
        self.first = Recording("2026-01-01/090000", " The first idea.")
        self.second = Recording("2026-01-01/091500", " The second idea.")

    def tearDown(self):
        self.tmp.cleanup()

    def say(self, recording, start, text):
        self.d.settled(seg(start, text), recording)
        for level in (2, 4):
            self.d.settled({**seg(start, text), "wait": level}, recording)

    def run_with_worker(self, steps):
        async def go():
            worker = asyncio.create_task(self.d.run())
            for step in steps:
                step()
                await asyncio.sleep(0.02)
            for _ in range(200):
                await asyncio.sleep(0.005)
                if not self.d.pending:
                    break
            worker.cancel()
        asyncio.run(go())

    def test_lines_collected_into_a_note_from_two_recordings_are_both_kept(self):
        self.run_with_worker([lambda: self.say(self.first, 5, " Computer, take notes on ideas."),
                              lambda: self.say(self.first, 9, " One idea."),
                              lambda: self.say(self.second, 9.2, " Another idea."),
                              lambda: self.say(self.second, 13, " Computer, end the note.")])
        text = read(os.path.join(self.tmp.name, "ideas.md"))
        self.assertIn("One idea.", text)
        self.assertIn("Another idea.", text)

    def test_an_answer_in_one_recording_keeps_the_next_recordings_line_in_its_note(self):
        kept = []
        self.run_with_worker([lambda: self.say(self.first, 5, " Computer, new note."),
                              lambda: self.say(self.first, 9, " Computer, shopping list."),
                              lambda: self.d.final(seg(9, " Computer, shopping list."), self.first),
                              lambda: kept.extend(self.d.final(seg(9.1, " Eggs and milk."), self.second))])
        self.assertTrue(any('taking notes in "Shopping list"' in n for n in self.scribe.notes))
        self.assertEqual(note(kept), [" Eggs and milk."])


if __name__ == "__main__":
    unittest.main()
