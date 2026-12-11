import asyncio
import os
import tempfile
import time
import unittest

from s2t.commands import EXAMPLE, load
from s2t.dispatch import Dispatcher
from s2t.files import Files
from test_commands import FakeScribe, FakeSession, FakeWindows, seg

CONFIG, GRAMMAR = load(local=EXAMPLE)


class FakeDetector:
    url, dir, start_command, starting, started = "http://127.0.0.1:8002", "/x", "serve", False, False

    def __init__(self):
        self.running, self.files, self.texts, self.reports, self.drawn = True, [], [], [], []
        self.draw_fails = False
        self.log = []  # start, scan, report, trash, stop: in the order they happen
        self.trash_pause = 0.0

    async def up(self):
        return self.running

    async def start(self, note, timeout=600):
        self.log.append("start")
        self.running = self.started = True

    async def scan_file(self, path):
        self.files.append(path)
        self.log.append("scan")
        return "scan-1"

    async def scan_text(self, text, title):
        self.texts.append((text, title))
        self.log.append("scan")
        return "scan-2"

    async def wait(self, scan_id, note=None, timeout=900):
        return {"status": "completed", "word_count": 120, "result": {"score": 0.93, "label": "ai"}}

    async def score_passages(self, scan, note=None, timeout=600):
        return [{"start": 0, "end": 10, "words": 60, "score": 0.93, "label": "ai"},
                {"start": 11, "end": 20, "words": 60, "score": 0.05, "label": "human"}], ["p-1", "p-2"]

    async def trash(self, ids, pace=1.0):
        await asyncio.sleep(self.trash_pause)
        self.log.append("trash")

    async def stop(self, timeout=20):
        self.log.append("stop")
        self.running = self.started = False
        return True

    async def write_report(self, scan, passages, path, name=None, timeout=120):
        if self.draw_fails:
            raise RuntimeError("drawing the report failed: no reportlab")
        self.drawn.append((name, len(passages)))
        await self.report("scan-1", path)

    async def report(self, scan_id, path, kind="pdf"):
        self.reports.append(path)
        self.log.append("report")
        with open(path, "wb") as f:
            f.write(b"%PDF")

    @staticmethod
    def verdict(scan, passages=None):
        return "AI score 0.93: likely AI-written" + (f"; {len(passages)} passages" if passages else "")


class FakeView:
    def __init__(self, scribe):
        self.scribe, self.file = scribe, ""

    def note(self, text):
        self.scribe.notes.append(text)


class FileCommandsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.top = type("Folder", (), {"name": os.path.join(self.tmp.name, "Downloads")})()  # a folder called Downloads
        os.makedirs(self.top.name)
        now = time.time()
        for name, age in (("Quarterly-Report.docx", 100), ("essay.md", 10), ("notes.txt", 50)):
            path = os.path.join(self.top.name, name)
            with open(path, "w") as f:
                f.write("word " * 60)
            os.utime(path, (now - age, now - age))
        self.scribe = FakeScribe()
        self.scribe.view = FakeView(self.scribe)
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = self.windows = FakeWindows()
        self.windows.opened, self.windows.picked = [], ""

        async def open_(path):
            self.windows.opened.append(path)

        async def pick_file(start_in=""):
            return self.windows.picked
        self.windows.open, self.windows.pick_file = open_, pick_file
        self.d.files = Files({"folders": [self.top.name], "recent": 9})
        self.d.detector = self.detector = FakeDetector()
        self.session = FakeSession()

    def run_steps(self, steps):
        async def go():
            worker = asyncio.create_task(self.d.run())
            for step in steps:
                step()
                await asyncio.sleep(0.03)
            for _ in range(100):
                await asyncio.sleep(0.01)
                if not self.d.pending:
                    break
            worker.cancel()
        asyncio.run(go())

    def say(self, start, text, wait=1):
        line = {**seg(start, text), **({"wait": wait} if wait > 1 else {})}
        self.d.settled(line, self.session)

    def test_choose_lists_the_newest_and_takes_a_number(self):
        self.run_steps([lambda: self.say(5, " Computer, choose a file."), lambda: self.say(9, " Computer, two.")])
        self.assertEqual(self.d.current_file.name, "notes.txt")  # essay 10 s, notes 50 s, report 100 s
        self.assertEqual(self.scribe.view.file, "notes.txt")
        self.assertTrue(any("Which file?" in n for n in self.scribe.notes))

    def test_use_the_file_by_name(self):
        self.run_steps([lambda: self.say(5, " Computer, use the file quarterly report.", wait=3)])
        self.assertEqual(self.d.current_file.name, "Quarterly-Report.docx")

    def test_pick_a_file_with_the_dialog(self):
        self.windows.picked = os.path.join(self.top.name, "essay.md")  # already a path this side understands
        self.run_steps([lambda: self.say(5, " Computer, pick a file.")])
        self.assertEqual(self.d.current_file.name, "essay.md")

    def test_check_the_file_for_ai_uses_the_current_file_and_opens_the_report(self):
        self.run_steps([lambda: self.say(5, " Computer, use the file essay.", wait=3),
                        lambda: self.say(12, " Computer, check the file for AI.")])
        essay = os.path.join(self.top.name, "essay.md")
        self.assertEqual(self.detector.files, [essay])
        self.assertEqual((self.detector.reports, self.windows.opened), ([essay + ".ai-check.pdf"], [essay + ".ai-check.pdf"]))
        self.assertEqual(self.detector.drawn, [("essay.md", 2)])  # the report marks the passages
        self.assertTrue(any("AI check of essay.md: AI score 0.93: likely AI-written; 2 passages" in n
                            for n in self.scribe.notes))
        self.assertEqual([c.cr_code.co_name for c in self.scribe.later_calls], ["_trash"])  # the passages' scans

    def test_the_detectors_own_report_when_the_marked_one_cant_be_drawn(self):
        self.detector.draw_fails = True
        self.run_steps([lambda: self.say(5, " Computer, check the file notes for AI.", wait=3)])
        notes = os.path.join(self.top.name, "notes.txt")
        self.assertEqual((self.detector.reports, self.windows.opened), ([notes + ".ai-check.pdf"], [notes + ".ai-check.pdf"]))
        self.assertTrue(any("couldn't be drawn (drawing the report failed: no reportlab); saving the detector's own"
                            in n for n in self.scribe.notes))

    def test_a_report_is_never_the_most_recent_download(self):
        """A check's report, saved beside the file checked, is never the newest download: else a check asked for
        while one runs would check its report (essay.md.ai-check.pdf) and save essay.md.ai-check.pdf.ai-check.pdf."""
        report = os.path.join(self.top.name, "essay.md.ai-check.pdf")
        with open(report, "wb") as f:
            f.write(b"%PDF")
        self.run_steps([lambda: self.say(5, " Computer, scan the newest download for AI text.", wait=3)])
        self.assertEqual([os.path.basename(p) for p in self.detector.files], ["essay.md"])

    def test_check_names_the_file_in_the_command(self):
        self.run_steps([lambda: self.say(5, " Computer, check the file notes for AI.", wait=3)])
        self.assertEqual([os.path.basename(p) for p in self.detector.files], ["notes.txt"])

    def test_no_file_chosen_says_so(self):
        self.run_steps([lambda: self.say(5, " Computer, check the file for AI.")])
        self.assertEqual(self.detector.files, [])
        self.assertTrue(any("no file chosen yet" in n for n in self.scribe.notes))

    def test_the_clipboard_and_the_note_go_as_text(self):
        self.windows.clipboard_text = "word " * 60

        async def clipboard():
            return self.windows.clipboard_text
        self.windows.clipboard = clipboard
        self.run_steps([lambda: self.say(5, " Computer, check the clipboard for AI.")])
        self.assertEqual([t for _, t in self.detector.texts], ["the clipboard"])
        self.assertEqual(self.d.current_file, None)

    def test_pick_a_file_to_check_in_one_breath(self):
        self.windows.picked = os.path.join(self.top.name, "notes.txt")
        self.run_steps([lambda: self.say(5, " Computer, browse for a file and run the AI check on it.", wait=3)])
        self.assertEqual([os.path.basename(p) for p in self.detector.files], ["notes.txt"])

    def test_the_most_recently_downloaded_file_in_one_breath(self):
        self.run_steps([lambda: self.say(5, " Computer, scan my latest, downloaded document for AI generated text.",
                                         wait=3)])
        self.assertEqual([os.path.basename(p) for p in self.detector.files], ["essay.md"])  # the newest

    def test_choose_a_file_to_check_then_the_number(self):
        self.run_steps([lambda: self.say(5, " Computer, list my documents so one can be scanned for AI text.", wait=3),
                        lambda: self.say(12, " Computer, three.")])
        self.assertEqual([os.path.basename(p) for p in self.detector.files], ["Quarterly-Report.docx"])

    def test_forget(self):
        self.run_steps([lambda: self.say(5, " Computer, use the file essay.", wait=3),
                        lambda: self.say(12, " Computer, forget the file.")])
        self.assertIsNone(self.d.current_file)

    def run_with_later(self, steps):
        """run_steps, with what the dispatcher leaves for later (the trash, the stop) run, as the scribe runs it."""
        tasks = []
        self.scribe.later = lambda coro: tasks.append(asyncio.ensure_future(coro))

        async def go():
            worker = asyncio.create_task(self.d.run())
            for step in steps:
                step()
                await asyncio.sleep(0.03)
            for _ in range(300):
                await asyncio.sleep(0.01)
                if not self.d.pending and all(t.done() for t in tasks):
                    break
            worker.cancel()
        asyncio.run(go())

    def test_the_detector_stops_once_the_check_is_done(self):
        """Once the report is made, the detector stops. It stays up until the passages' scans are in its trash,
        which needs it."""
        self.run_with_later([lambda: self.say(5, " Computer, use the file essay.", wait=3),
                             lambda: self.say(12, " Computer, check the file for AI.")])
        log = self.detector.log
        self.assertEqual((log.count("stop"), log[-1]), (1, "stop"))
        self.assertLess(log.index("report"), log.index("stop"))
        self.assertLess(log.index("trash"), log.index("stop"))
        self.assertIn("detector: stopped now that the check is done, freeing its GPU memory", self.scribe.notes)

    def test_a_check_begun_before_the_last_ones_trash_is_done_keeps_it_up(self):
        self.detector.trash_pause = 0.5  # the first check's passages still going to the trash as the second begins
        self.run_with_later([lambda: self.say(5, " Computer, use the file essay.", wait=3),
                             lambda: self.say(12, " Computer, check the file for AI."),
                             lambda: self.say(20, " Computer, check the file notes for AI.", wait=3)])
        log = self.detector.log
        self.assertEqual((log.count("scan"), log.count("trash"), log.count("stop"), log[-1]), (2, 2, 1, "stop"))
        self.assertNotIn("start", log)  # never stopped under the second, so never started again for it

    def test_a_check_starts_a_detector_that_isnt_running_without_asking(self):
        """Asking for a check is asking for the detector: one that isn't running starts without a question."""
        self.detector.running = False
        self.run_with_later([lambda: self.say(5, " Computer, use the file essay.", wait=3),
                             lambda: self.say(12, " Computer, check the file for AI.")])
        log = self.detector.log
        self.assertEqual(log[:2] + log[-1:], ["start", "scan", "stop"])
        self.assertFalse(any("y or n" in n for n in self.scribe.notes))  # no question asked

    def test_a_check_waits_for_the_detector_to_finish_stopping(self):
        async def go():
            stopping = asyncio.get_running_loop().create_future()
            asyncio.get_running_loop().call_later(0.1, stopping.set_result, True)
            self.d._detector_stopping = stopping
            self.assertIsNone(await self.d._detector_down())
            self.assertTrue(stopping.done())  # asked whether it is up only once it had stopped
        asyncio.run(go())

    def test_quitting_stops_a_detector_this_scribe_started(self):
        self.detector.started = True
        asyncio.run(self.d.close())
        self.assertEqual(self.detector.log, ["stop"])


if __name__ == "__main__":
    unittest.main()
