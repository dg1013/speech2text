import asyncio
import os
import tempfile
import time
import unittest
from unittest import mock

from s2t.commands import EXAMPLE, load
from s2t.dispatch import Dispatcher
from s2t.files import Files
from s2t.sinks import review, vim_folder
from s2t.sinks.review import Review, request, resume_name, windows_path
from test_commands import FakeScribe, FakeSession, FakeWindows, seg
from test_file_commands import FakeView

CONFIG, GRAMMAR = load(local=EXAMPLE)
HEARD = [  # made up, in shapes Whisper writes: a request over several sentences, a word split, a name a letter off
    " computer, check the suit ability for the analyst role at Halvorsen. Using the resume, Gordan Example resume, "
    "analyst draft. Which is in the documents folder.",
    " computer, using the file, Jordan Example resume, analyst draft from the documents folder. Check suitability "
    "for the analyst role at Halvorsen."]
RESUME = "Jordan Example Resume - Analyst Draft.docx"


class RequestTest(unittest.TestCase):
    def test_the_resume_is_named_after_using_the_resume_up_to_where_the_request_goes_on(self):
        for words, name in ((HEARD[0], "Gordan Example resume, analyst draft. Which is in the documents folder"),
                            (HEARD[1], "Jordan Example resume, analyst draft from the documents folder"),
                            ("check suitability using the resume Jordan Example analyst draft for the analyst "
                             "role", "Jordan Example analyst draft"),
                            ("check my resume called sales resume 6 against the Acme job", "sales resume 6"),
                            ("does my resume fit the Frostline job", "")):
            self.assertEqual(resume_name(words), name, words)

    def test_the_request_names_the_skill_the_words_and_the_resume(self):
        found = type("Found", (), {"path": "/mnt/d/docs/Analyst Resume.docx"})()
        text = request("check suitability for the analyst role", "resume-review", found)
        self.assertIn("Use the resume-review skill.", text)
        self.assertIn('"check suitability for the analyst role"', text)
        self.assertIn("found: /mnt/d/docs/Analyst Resume.docx "
                      "(D:\\docs\\Analyst Resume.docx)", text)
        text = request("check it", "resume-review", missing=("zebra draft", ["/mnt/d/docs"]))
        self.assertIn('no file called anything like "zebra draft" in /mnt/d/docs', text)
        self.assertEqual(windows_path("/opt/notes/a.md"), None)


class ReviewCommandTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.docs = os.path.join(tmp.name, "Documents")
        os.makedirs(self.docs)
        self.write(RESUME, "Sales_Resume-6.pdf")
        self.scribe = FakeScribe()
        self.scribe.view = FakeView(self.scribe)
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = FakeWindows()

        async def rect(title):
            return None  # no scribe window found: Claude Code's goes wherever Windows puts it
        self.d.windows.rect = rect
        self.d.files = Files({"folders": [self.docs]})
        self.requests = []

        async def open_(text, spot, note):
            self.requests.append(text)
            return "/tmp/request.txt"
        self.d.review.open = open_
        self.session = FakeSession()

    def write(self, *names):
        for i, name in enumerate(names):
            path = os.path.join(self.docs, name)
            with open(path, "w") as f:
                f.write("x")
            os.utime(path, (time.time() - 10 * i, time.time() - 10 * i))  # the first named is the newest

    def run_steps(self, *steps):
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

    def say(self, start, text, wait=3):
        return lambda: self.d.settled({**seg(start, text), "wait": wait}, self.session)

    def test_a_resume_named_as_heard_opens_the_review_on_it(self):
        for start, heard in ((5, HEARD[0]), (20, HEARD[1])):  # its name a letter off; the job after the resume
            self.run_steps(self.say(start, heard))
        self.assertEqual(len(self.requests), 2)
        for text in self.requests:
            self.assertIn(os.path.join(self.docs, RESUME), text)
        self.assertEqual(self.d.current_file.name, RESUME)
        self.assertTrue(any("Claude Code is opening beside this window to review " + RESUME in n for n in self.scribe.notes))

    def test_several_resumes_that_fit_are_asked_about(self):
        self.write("Analyst Resume.docx", "Analyst Resume Long.docx")
        self.run_steps(self.say(5, " Computer, check suitability for the Acme role using the resume analyst resume."),
                       self.say(9, " Computer, two.", wait=1))
        self.assertTrue(any('Which resume called "analyst resume"?' in n for n in self.scribe.notes))
        self.assertIn(os.path.join(self.docs, "Analyst Resume Long.docx"), self.requests[0])

    def test_a_resume_no_file_fits_is_left_to_the_review(self):
        self.run_steps(self.say(5, " Computer, check suitability for the Acme role using the resume zebra draft."))
        self.assertIn('found no file called anything like "zebra draft"', self.requests[0])
        self.assertTrue(any("Claude Code will look for it" in n for n in self.scribe.notes))

    def test_without_a_resume_named_the_skill_takes_its_own(self):
        self.run_steps(self.say(5, " Computer, does my resume fit the Frostline job?"))
        self.assertNotIn("The resume it names", self.requests[0])
        self.assertNotIn("found no file", self.requests[0])

    def test_no_review_program_says_so(self):
        async def fails(text, spot, note):
            raise RuntimeError("Claude Code isn't at /x/claude-code")
        self.d.review.open = fails
        self.run_steps(self.say(5, " Computer, does my resume fit the Frostline job?"))
        self.assertTrue(any("Claude Code couldn't be opened for the review (Claude Code isn't at /x/claude-code)" in n
                            for n in self.scribe.notes))


class OpenTest(unittest.TestCase):
    def test_the_review_opens_in_a_window_of_its_own_with_the_request_from_a_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            program = os.path.join(tmp, "claude-code")
            with open(program, "w") as f:
                f.write("#!/bin/sh\n")
            os.chmod(program, 0o755)
            ran = []

            async def run(command):
                ran.append(command)
                return 0
            with mock.patch.object(review, "REQUESTS", os.path.join(tmp, "reviews")), \
                    mock.patch.object(vim_folder, "run_windows", run), \
                    mock.patch.object(vim_folder.shutil, "which", lambda name: "C:/wt.exe"):
                path = asyncio.run(Review({"dir": tmp, "command": program}).open("the request", (10, 20, 100, 30),
                                                                                  lambda text: None))
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), "the request")
        self.assertEqual(ran[0][:10], ["C:/wt.exe", "-w", "new", "--pos", "10,20", "--size", "100,30", "new-tab",
                                       "--title", "s2t: resume review"])
        self.assertEqual(ran[0][-4:], [review.LAUNCH, program, tmp, path])

    def test_without_the_program_it_says_where_it_looked_or_that_none_is_set(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, "Claude Code isn't at /nowhere/claude-code"):
                asyncio.run(Review({"dir": tmp, "command": "/nowhere/claude-code"}).open("x", None, lambda text: None))
            with self.assertRaisesRegex(RuntimeError, "give it as review: command: in local.yaml"):
                asyncio.run(Review({"dir": tmp}).open("x", None, lambda text: None))


if __name__ == "__main__":
    unittest.main()
