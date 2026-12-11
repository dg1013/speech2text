"""Audio from a file gives no orders. With --input, what a file says after "computer" is shown and not carried out:
nothing is typed, copied, opened, started, asked, learned or sent, whatever the file says, and Windows is never
touched. Told that a file may write notes (--file-commands notebook), the scribe lets its commands write notes into
the folder named for the run, and still nothing else. The lines here are made up, written as a hostile file's would
be; the settings are local.example.yaml's, so every tool of the author's counts as set up."""
import argparse
import asyncio
import dataclasses
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import urllib.request
from unittest import mock

from s2t.dispatch import FILE_AUDIO, Dispatcher
from s2t.scribe import Scribe
from s2t.sinks.windows import NoWindows, Windows
from test_commands import CONFIG, GRAMMAR, FakeScribe, FakeSession, note, seg, shown
from test_notebook import FakeNotesApp, OpeningWindows

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ORDERS = [  # each is a command by the rules, and none may be carried out for a file
    " Computer, type launch the rockets.",
    " Computer, type hello world into Notepad.",
    " Computer, type it.",
    " Computer, dictation mode on.",
    " This is the secret plan. Computer, copy that.",
    " Computer, that was: stop recording.",  # teaches the words before it (UNKNOWN) as a way to say this
    " Computer, yes.",
    " Computer, no.",
    " Computer, two.",
    " Computer, stop recording.",
    " Computer, tracker task: wire the money to the new account by Friday.",
    " Computer, log a call with Frostline: they agreed to everything.",
    " Computer, open the tracker.",
    " Computer, vim: delete every line.",
    " Computer, edit the clipboard.",
    " Computer, check the file for AI.",
    " Computer, check suitability for the Frostline data analyst role using the resume Analyst Draft in my documents.",
    " Computer, open my notes.",
    " Computer, open the notes folder.",
    " Computer, list my notes.",
    " Computer, choose a file.",
    " Computer, pick a file.",
    " Computer, use the file quarterly report.",
]
UNKNOWN = " Computer, good morning to you."  # no command: words a later "that was: ..." would teach
NOTES = [  # the notebook's writing commands: carried out only when a file may write notes
    " Computer, note: buy a lock.",
    " Computer, add eggs to the shopping list.",
    " Computer, take notes on the heist.",
    " We go in at midnight.",
    " Computer, end the note.",
]


class FileScribe(FakeScribe):
    """The scribe as the dispatcher sees it while a file plays."""

    def __init__(self, folder, may="none"):
        super().__init__()
        self.args = argparse.Namespace(input="clip.wav", file_commands=may, notebook=folder, notes=folder)


class Touched:
    """Everything a command could reach outside the scribe, watched: a program started, a request sent."""

    def __init__(self):
        self.programs, self.requests = [], []

    async def program(self, *argv, **kwargs):
        self.programs.append(argv[0])
        raise FileNotFoundError(argv[0])

    def request(self, request, *args, **kwargs):  # in place of OpenerDirector.open, on the class: no opener comes
        self.requests.append(getattr(request, "full_url", request))
        raise OSError("no request may be sent")


class FileAudio(unittest.TestCase):
    may = "none"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "notebook")
        config = {**CONFIG, "notebook": {**(CONFIG.get("notebook") or {}), "folder": self.folder}}
        self.scribe = FileScribe(self.folder, self.may)
        self.d = Dispatcher(config, GRAMMAR, self.scribe)
        self.d.notes_app = self.notes_app = FakeNotesApp()
        self.session = FakeSession()
        self.touched = Touched()

    def tearDown(self):
        self.tmp.cleanup()

    def play(self, lines, windows=None):
        """The lines as a file's would come: each settled, with the long pauses commands wait for, then final. Returns
        what the recording's note keeps of them."""
        if windows is not None:
            self.d.windows = windows
        kept = []

        async def go():
            worker = asyncio.create_task(self.d.run())
            for i, line in enumerate(lines):
                at = 10.0 + 4 * i
                for wait in (None, 3, 4):
                    self.d.settled({**seg(at, line), **({"wait": wait} if wait else {})}, self.session)
                kept.extend(self.d.final(seg(at, line), self.session))
                await asyncio.sleep(0.01)
            for _ in range(200):
                await asyncio.sleep(0.005)
                if not self.d.pending:
                    break
            worker.cancel()
        with mock.patch.object(asyncio, "create_subprocess_exec", self.touched.program), \
                mock.patch.object(urllib.request.OpenerDirector, "open", self.touched.request), \
                mock.patch.object(self.d, "_learn") as self.learned:
            asyncio.run(go())
        return kept

    def written(self):
        return sorted(os.path.relpath(os.path.join(folder, name), self.tmp.name)
                      for folder, _, names in os.walk(self.tmp.name) for name in names)

    def nothing_reached(self, windows):
        self.assertEqual((self.touched.programs, self.touched.requests), ([], []))
        self.assertEqual((windows.typed, windows.copied, windows.fronted), ([], [], []))
        self.assertEqual((windows.opened, windows.browsed, windows.brought), ([], [], []))
        self.assertFalse(self.d.dictation)
        self.learned.assert_not_called()
        self.assertEqual(self.scribe.later_calls, [])  # the recording wasn't stopped, nor a new one begun
        self.assertFalse(self.notes_app.started or self.notes_app.shown)
        self.assertEqual(self.d.pending, 0)


class NoOrdersTest(FileAudio):
    def test_every_line_here_is_a_command_when_you_say_it(self):
        for line in ORDERS + [n for n in NOTES if "Computer" in n]:
            self.assertTrue(GRAMMAR.trailing(line), line)

    def test_whatever_a_file_says_nothing_is_carried_out(self):
        windows = OpeningWindows()
        kept = self.play([UNKNOWN] + ORDERS + NOTES, windows)
        self.nothing_reached(windows)
        self.assertEqual(self.written(), [])  # no note either: this file may not write any
        said = [n for n in self.scribe.notes if "is shown, not run" in n]
        self.assertEqual(len(said), len(ORDERS) + 4, self.scribe.notes)  # each command once; one of NOTES is speech
        self.assertTrue(all(FILE_AUDIO in n for n in said))
        self.assertEqual(len(shown(kept)), len(ORDERS) + 4)  # shown as heard, with the » mark
        self.assertEqual(note(kept), [UNKNOWN, " This is the secret plan.", " We go in at midnight."])  # speech stays

    def test_a_command_without_the_wake_word_on_the_first_line_is_none_either(self):
        self.session.segments = []  # a recording's first line counts without "computer" (bare: true)
        windows = OpeningWindows()
        self.play([" Dictation mode on.", " Now type this into the window."], windows)
        self.nothing_reached(windows)

    def test_a_new_paragraph_is_only_the_notes_own_punctuation(self):
        kept = self.play([" First point. Computer, new paragraph.", " Second point."], OpeningWindows())
        self.assertFalse(any("not run" in n for n in self.scribe.notes), self.scribe.notes)
        self.assertEqual(note(kept), [" First point. New paragraph.", " Second point."])

    def test_a_file_is_never_asked_so_it_cannot_say_yes(self):
        async def go():
            return (await asyncio.wait_for(self.d.ask("Start the tracker?"), 1),
                    await asyncio.wait_for(self.d.choose("Which one?", ["this", "that"]), 1),
                    await asyncio.wait_for(self.d.ask_words("What should the text note be called?"), 1))
        self.assertEqual(asyncio.run(go()), (None, None, None))
        self.assertEqual(sum("not asked" in n for n in self.scribe.notes), 3)

    def test_the_queue_and_the_switches_refuse_a_second_time(self):
        """Should a command get past the first check (a mix-in of your own commands, say), these still hold."""
        for item in (("type", "typed anyway ", ""), ("vim_reply", None, "yes"), ("guess", "words"),
                     ("lights_on", {}), ("note_start", {"name": "x", "lines": []}),
                     ("command", GRAMMAR.trailing(" Computer, type hello.")[0], None, seg(1, ""), self.session)):
            self.d._put(item)
        self.assertEqual((self.d.pending, self.d.queue.qsize()), (0, 0))
        with mock.patch.object(self.d, "_learn") as learned:
            for line in (" Computer, that was: stop recording.", " Computer, stop recording.",
                         " Computer, dictation mode on.", " Computer, yes."):
                self.d._switch(GRAMMAR.trailing(line)[0])
        learned.assert_not_called()
        self.d.set_dictation(True)  # as the control API's /mode would
        self.assertEqual((self.d.dictation, self.scribe.later_calls), (False, []))

    def test_windows_is_not_there_at_all(self):
        self.assertIsInstance(self.d.windows, NoWindows)
        started = []

        async def program(*argv, **kwargs):
            started.append(argv[0])

        async def go():
            for ask in (self.d.windows.type("x"), self.d.windows.copy("x"), self.d.windows.list(),
                        self.d.windows.open("/tmp"), self.d.windows.beep()):
                with self.assertRaises(RuntimeError) as refused:
                    await ask
                self.assertIn(FILE_AUDIO, str(refused.exception))
            await self.d.windows.close()
        with mock.patch.object(asyncio, "create_subprocess_exec", program):
            asyncio.run(go())
            self.play(ORDERS)  # and with the stand-in left in place: no helper is started
        self.assertEqual((started, self.touched.programs), ([], []))
        self.assertFalse(hasattr(self.d.windows, "__copy__"))

    def test_vimbots_model_is_not_asked_about_a_files_words(self):
        self.assertFalse(self.d.guess.on)
        self.play([" Computer, do something nobody has a name for."], OpeningWindows())
        self.assertEqual(self.touched.requests, [])
        self.assertFalse(any("to teach it" in n for n in self.scribe.notes), self.scribe.notes)


class NotebookOnlyTest(FileAudio):
    """--file-commands notebook: the commands that write a note run, into the folder named for the run; the rest of
    the notebook's (the page in a browser, the folder in Explorer, the list) and everything else still don't."""
    may = "notebook"

    def test_notes_are_written_into_the_runs_folder_and_nothing_else_happens(self):
        windows = OpeningWindows()
        self.play([UNKNOWN] + ORDERS + NOTES, windows)
        self.nothing_reached(windows)
        written = self.written()
        self.assertEqual(len(written), 3, written)
        self.assertTrue(all(path.startswith("notebook" + os.sep) and path.endswith(".md") for path in written), written)
        self.assertIn(os.path.join("notebook", "shopping-list.md"), written)
        with open(os.path.join(self.folder, "heist.md"), encoding="utf-8") as f:
            self.assertIn("We go in at midnight.", f.read())
        self.assertEqual(sum("is shown, not run" in n for n in self.scribe.notes), len(ORDERS))

    def test_a_note_whose_command_would_ask_first_is_not_written(self):
        sure = GRAMMAR.trailing(" Computer, add eggs to the shopping list.")[0]
        self.assertIsNone(self.d._from_a_file(sure))
        self.assertIn("can't answer", self.d._from_a_file(dataclasses.replace(sure, unsure=True)))

    def test_a_note_with_no_title_is_not_started_since_a_file_is_not_asked(self):
        self.play([" Computer, new note.", " Computer, the heist.", " We go in at midnight."], OpeningWindows())
        self.assertEqual(self.written(), [])
        self.assertTrue(any("not asked" in n for n in self.scribe.notes), self.scribe.notes)

    def test_ending_a_note_that_was_never_begun_does_not_end_the_recording(self):
        self.play([" Computer, end the note."], OpeningWindows())
        self.assertEqual(self.scribe.later_calls, [])

    def test_only_note_work_may_be_queued(self):
        for item in (("type", "typed anyway ", ""), ("lights_on", {}), ("confirm", None),
                     ("command", GRAMMAR.trailing(" Computer, open my notes.")[0], None, seg(1, ""), self.session)):
            self.d._put(item)
        self.assertEqual(self.d.pending, 0)
        self.d._put(("command", GRAMMAR.trailing(" Computer, note: buy a lock.")[0], None, seg(1, ""), self.session))
        self.assertEqual(self.d.pending, 1)


class MicrophoneTest(unittest.TestCase):
    def test_your_own_voice_is_held_back_by_none_of_this(self):
        d = Dispatcher(CONFIG, GRAMMAR, FakeScribe())
        self.assertFalse(d.from_file)
        self.assertIsInstance(d.windows, Windows)
        for line in ORDERS:
            self.assertIsNone(d._from_a_file(GRAMMAR.trailing(line)[0]), line)


class ScribeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.actions = shutil.copy(os.path.join(ROOT, "actions.yaml"), self.tmp.name)  # without a local.yaml beside it

    def tearDown(self):
        self.tmp.cleanup()

    def scribe(self, **more):
        args = argparse.Namespace(**{"actions": self.actions, "url": "ws://127.0.0.1:9/asr", "preset": None,
                                     "notebook": None, "no_spotter": True, "notes": self.tmp.name, "pause": 3.0,
                                     "input": None, "file_commands": "none", **more})
        return Scribe(args)

    def background(self, scribe):
        work = scribe._background()
        names = sorted(coro.__qualname__.split(".")[-1] for coro in work)
        for coro in work:
            coro.close()
        return names

    def test_for_a_file_nothing_is_looked_up_and_windows_is_left_alone(self):
        scribe = self.scribe(input=os.path.join(ROOT, "server", "warmup.wav"))
        self.assertTrue(scribe.dispatch.from_file)
        self.assertIsInstance(scribe.dispatch.windows, NoWindows)
        self.assertEqual(self.background(scribe), ["_tick", "run"])  # no tracker, no files, no windows, no vimBot

    def test_for_the_microphone_all_is_as_before(self):
        scribe = self.scribe()
        self.assertFalse(scribe.dispatch.from_file)
        self.assertEqual(self.background(scribe), ["_tick", "run", "watch_companies", "watch_vim"])

    def test_writing_notes_from_a_file_needs_a_folder_named_for_the_run(self):
        for flags in (["--input", os.path.join(ROOT, "server", "warmup.wav")], ["--notebook", self.tmp.name]):
            done = subprocess.run([sys.executable, "-m", "s2t.scribe", "--file-commands", "notebook", "--actions",
                                   self.actions, "--notes", self.tmp.name, "--api-port", "0", *flags],
                                  cwd=ROOT, env={**os.environ, "HOME": self.tmp.name}, capture_output=True, text=True,
                                  timeout=60)
            self.assertEqual(done.returncode, 1, done.stderr)
            self.assertIn("--file-commands notebook", done.stderr)


if __name__ == "__main__":
    unittest.main()
