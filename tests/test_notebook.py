import asyncio
import datetime
import os
import re
import tempfile
import unittest

from s2t import pages
from s2t.commands import EXAMPLE, load
from s2t.dispatch import Dispatcher
from s2t.notes_app import NotesApp
from s2t.sinks.notebook import Notebook, is_journal, key, slug, split_named, title
from test_commands import FakeScribe, FakeSession, FakeWindows, note, seg

CONFIG, GRAMMAR = load(local=EXAMPLE)
WHEN = datetime.datetime(2026, 10, 23, 7, 51)


def read(path):
    with open(path, encoding="utf-8") as f:
        return f.read()


class NamesTest(unittest.TestCase):
    def test_a_title_loses_the_article_the_word_note_and_punctuation(self):
        self.assertEqual(title(" the Shopping List note."), "Shopping List")
        self.assertEqual(title("my ideas"), "Ideas")
        self.assertEqual((slug("the Shopping List note"), key("Shopping-list")), ("shopping-list", "shoppinglist"))

    def test_the_journal_by_its_names(self):
        for name in ("", "the journal", "today's note", "daily note", "notes for today", "Journal."):
            self.assertTrue(is_journal(name), name)
        self.assertFalse(is_journal("the shopping list"))


class NotebookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.nb = Notebook({"folder": self.tmp.name})

    def tearDown(self):
        self.tmp.cleanup()

    def test_a_named_note_gets_a_title_a_day_heading_and_its_entries(self):
        path, t, existed = self.nb.add("the shopping list", "eggs", WHEN)
        self.assertEqual((os.path.basename(path), t, existed), ("shopping-list.md", "Shopping list", False))
        self.nb.add("Shopping List.", "milk", WHEN.replace(minute=55))
        self.assertEqual(read(path), "# Shopping list\n\n## 2026-10-23\n\n- 07:51 Eggs\n- 07:55 Milk\n")
        self.nb.add("shopping list", "bread", WHEN + datetime.timedelta(days=1))
        self.assertTrue(read(path).endswith("- 07:55 Milk\n\n## 2026-10-24\n\n- 07:51 Bread\n"))

    def test_the_journal_is_one_page_a_day(self):
        path, t, _ = self.nb.add("", "buy milk", WHEN)
        self.assertEqual((os.path.relpath(path, self.tmp.name), t),
                         (os.path.join("journal", "2026-10-23.md"), "Journal 2026-10-23"))
        self.nb.add("the journal", "call the dentist", WHEN.replace(minute=52))
        self.assertEqual(read(path), "# Journal 2026-10-23\n\n- 07:51 Buy milk\n- 07:52 Call the dentist\n")

    def test_dictated_paragraphs_go_under_their_time(self):
        self.nb.add("meeting", "first point", WHEN)
        path, _, _ = self.nb.add("meeting", "we agreed on the plan.\n\nnext steps are mine.",
                                 WHEN.replace(minute=58), dictated=True)
        self.nb.add("meeting", "one more", WHEN.replace(minute=59))
        self.assertEqual(read(path), "# Meeting\n\n## 2026-10-23\n\n- 07:51 First point\n\n"
                                     "**07:58** We agreed on the plan.\n\nNext steps are mine.\n\n- 07:59 One more\n")
        self.assertEqual(self.nb.last_entries(path, 2), ["**07:58** We agreed on the plan.", "- 07:59 One more"])

    def test_a_note_is_found_however_its_name_is_said(self):
        self.nb.add("Project ideas", "a", WHEN)
        for said in ("project ideas", "the Project Ideas note", "project-ideas", "my project ideas notes"):
            self.assertEqual(self.nb.find(said)[0], "Project ideas", said)
        self.assertIsNone(self.nb.find("projects"))
        self.nb.add("", "journal entry", WHEN)
        self.assertEqual([t for t, _ in self.nb.notes()], ["Project ideas"])  # journal pages aren't listed

    def test_words_matched_by_meaning_are_split_into_the_note_and_its_text(self):
        self.nb.add("shopping list", "a", WHEN)
        self.assertEqual(split_named("eggs to the shopping list", self.nb), ("shopping list", "eggs"))
        self.assertEqual(split_named("to the shopping list: eggs and milk", self.nb), ("shopping list", "eggs and milk"))
        self.assertEqual(split_named("to the shopping list eggs and milk", self.nb), ("shopping list", "eggs and milk"))
        self.assertEqual(split_named("in my project notes that the demo is Friday", self.nb),
                         ("project notes", "the demo is Friday"))
        self.assertEqual(split_named("buy milk", self.nb), (None, "buy milk"))


class NoteGrammarTest(unittest.TestCase):
    def found(self, text):
        return [(c.rule.get("action"), c.args.get("name"), c.args.get("text"), c.rule.get("text"))
                for c in GRAMMAR.trailing(text) if c.do == "notebook"]

    def test_the_spoken_forms(self):
        cases = {
            " Computer, note: buy milk.": ("add", None, "buy milk", None),
            " Computer, new note.": ("take", None, None, None),  # no title: the scribe asks for one
            " Computer, start a new note.": ("take", None, None, None),
            " Computer, open a new note.": ("take", None, None, None),
            " Computer, note that.": ("add", None, None, "last"),
            " Computer, take a note that the deadline is Friday.": ("add", None, "the deadline is Friday", None),
            " Computer, add to the shopping list: eggs.": ("add", "shopping list", "eggs", None),
            " Computer, add to the shopping list. Eggs and milk.": ("add", "shopping list", "Eggs and milk", None),
            " Computer, put eggs on the shopping list.": ("add", "shopping list", "eggs", None),
            " Computer, add that to the shopping list.": ("add", "shopping list", None, "last"),
            " Computer, take notes on the Frostline meeting.": ("take", "Frostline meeting", None, None),
            " Computer, start a new note called project ideas.": ("take", "project ideas", None, None),
            " Computer, end the note.": ("end", None, None, None),
            " Computer, open the shopping list note.": ("open", "shopping list", None, None),
            " Computer, show me the notes on Frostline.": ("open", "Frostline", None, None),
            " Computer, open my notes.": ("open", None, None, None),
            " Computer, list my notes.": ("list", None, None, None),
        }
        for text, want in cases.items():
            self.assertEqual(self.found(text), [want], text)

    def test_a_note_still_missing_its_words_waits_for_them(self):
        (c,) = GRAMMAR.trailing(" Computer, note.")
        self.assertEqual((c.do, c.open_ended), ("notebook", True))

    def test_the_notes_page_the_folder_and_this_recordings_note(self):
        for text, flag in [(" Computer, open my notes.", None), (" Computer, show me all my notes.", None),
                           (" Computer, open the notebook.", None), (" Computer, open the notes app.", None),
                           (" Computer, open the app with my notes.", None),
                           (" Computer, open the notes folder.", "folder"), (" Computer, show this note.", "current"),
                           (" Computer, show me the transcript.", "current"), (" Computer, open the journal.", "journal")]:
            (c,) = GRAMMAR.trailing(text)
            self.assertEqual((c.do, c.rule.get("action"), c.args.get("name")), ("notebook", "open", None), text)
            self.assertEqual([k for k in ("folder", "current", "journal") if c.rule.get(k)], [flag] if flag else [], text)

    def test_other_applications_keep_their_phrases(self):
        for text in (" Computer, put that on the clipboard.", " Computer, add a task to renew the licence.",
                     " Computer, note a phone call from the Relecloud office.", " Computer, note a chat message from Acme.",
                     " Computer, stop taking notes.", " Computer, open the clipboard.", " Computer, copy the note."):
            self.assertEqual(self.found(text), [], text)


class OpeningWindows(FakeWindows):
    """Windows that opens files and folders, and browser pages: `open_pages` are those open; one browsed to doesn't
    show."""

    def __init__(self, pages=()):
        super().__init__()
        self.opened, self.browsed, self.brought, self.open_pages = [], [], [], list(pages)

    async def open(self, path):
        self.opened.append(path)

    async def browser_windows(self):
        return sorted((p for p in self.open_pages if p["tab"] is None), key=lambda p: p["rank"])

    async def pages(self, part, tabs=False):
        return [p for p in self.open_pages if (tabs or p["tab"] is None) and part in p["title"]]

    async def show(self, page):
        self.brought.append(page["title"])
        return True

    async def browse(self, url, program=None):
        self.browsed.append(url)


class FakeNotesApp(NotesApp):
    """The notes page's server: running or not, and the notes the open pages were asked to show."""

    def __init__(self, running=True):
        super().__init__({"port": 8803})
        self.running, self.started, self.shown = running, False, []

    async def up(self):
        return self.running

    async def start(self, note):
        self.started = self.running = True

    async def show(self, kind, id_):
        self.shown.append((kind, id_))


class NoteDispatchTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.scribe = FakeScribe()
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = self.windows = OpeningWindows()
        self.d.notebook = self.nb = Notebook({"folder": self.tmp.name})
        self.d.notes_app = self.notes = FakeNotesApp()
        self.session = FakeSession()
        self.waits, (pages.APPEARS, pages.POLL) = (pages.APPEARS, pages.POLL), (0.03, 0.01)

    def tearDown(self):
        pages.APPEARS, pages.POLL = self.waits
        self.tmp.cleanup()

    def say(self, start, text):  # a line, then quiet long enough for commands that wait for it
        self.d.settled(seg(start, text), self.session)
        for level in (2, 4):
            self.d.settled({**seg(start, text), "wait": level}, self.session)

    async def until_idle(self):
        for _ in range(200):
            await asyncio.sleep(0.005)
            if not self.d.pending:
                return

    def run_with_worker(self, steps):
        async def go():
            worker = asyncio.create_task(self.d.run())
            for step in steps:
                step()
                await asyncio.sleep(0.02)
            await self.until_idle()
            worker.cancel()
        asyncio.run(go())

    def journal(self):
        page = os.path.join(self.tmp.name, "journal", f"{datetime.date.today():%Y-%m-%d}.md")
        return read(page) if os.path.exists(page) else ""

    def test_a_note_goes_into_todays_journal_page(self):
        self.run_with_worker([lambda: self.say(5, " Computer, note: buy milk.")])
        self.assertRegex(self.journal(), r"^# Journal \d{4}-\d\d-\d\d\n\n- \d\d:\d\d Buy milk\n$")
        self.assertTrue(any("Journal" in n and "Buy milk" in n for n in self.scribe.notes))

    def test_note_that_takes_the_speech_before_it(self):
        self.run_with_worker([lambda: self.say(5, " Remember the milk. Computer, note that.")])
        self.assertRegex(self.journal(), r"- \d\d:\d\d Remember the milk\.\n$")

    def test_a_named_note_is_made_and_added_to(self):
        self.run_with_worker([lambda: self.say(5, " Computer, add to the shopping list: eggs."),
                              lambda: self.say(9, " Computer, put milk on the shopping list."),
                              lambda: self.say(13, " And bread. Computer, add that to the shopping list.")])
        text = read(os.path.join(self.tmp.name, "shopping-list.md"))
        self.assertRegex(text, r"^# Shopping list\n\n## \d{4}-\d\d-\d\d\n\n- \d\d:\d\d Eggs\n- \d\d:\d\d Milk\n- \d\d:\d\d And bread\.\n$")
        self.assertTrue(any("new note" in n for n in self.scribe.notes))

    def test_taking_notes_collects_what_is_said_in_paragraphs_and_keeps_it_in_the_recording(self):
        kept = []
        self.run_with_worker([lambda: self.say(5, " Computer, take notes on the Frostline meeting."),
                              lambda: self.say(9, " We agreed on the plan."),
                              lambda: kept.extend(self.d.final(seg(9, " We agreed on the plan."), self.session)),
                              lambda: self.say(13, " Computer, new paragraph."),
                              lambda: self.say(16, " Next steps are mine."),
                              lambda: self.say(20, " Thanks all. Computer, end the note."),
                              lambda: self.say(24, " This is after the note.")])
        text = read(os.path.join(self.tmp.name, "frostline-meeting.md"))
        self.assertRegex(text, r"^# Frostline meeting\n\n## \d{4}-\d\d-\d\d\n\n\*\*\d\d:\d\d\*\* We agreed on the plan\.\n\n"
                               r"Next steps are mine\. Thanks all\.\n\n$")
        self.assertEqual(note(kept), [" We agreed on the plan."])  # the recording's own note has it too
        self.assertTrue(any('taking notes in "Frostline meeting"' in n for n in self.scribe.notes))

    def test_a_long_pause_starts_a_paragraph_too(self):
        self.run_with_worker([lambda: self.say(5, " Computer, take notes on ideas."),
                              lambda: self.say(9, " One idea."),
                              lambda: self.say(30, " Another, much later."),
                              lambda: self.say(34, " Computer, end the note.")])
        self.assertIn("One idea.\n\nAnother, much later.\n", read(os.path.join(self.tmp.name, "ideas.md")))

    def test_ending_the_note_with_none_being_taken_ends_the_recording(self):
        self.run_with_worker([lambda: self.say(5, " Computer, end the note.")])
        self.assertEqual(len(self.scribe.later_calls), 1)
        self.assertTrue(any("no note is being taken" in n for n in self.scribe.notes))

    def test_stopping_the_recording_saves_an_open_note(self):
        self.run_with_worker([lambda: self.say(5, " Computer, start a new note called lecture."),
                              lambda: self.say(9, " Short and sweet."),
                              self.d.stopped])
        self.assertIn("Short and sweet.", read(os.path.join(self.tmp.name, "lecture.md")))

    def test_an_empty_note_is_not_written(self):
        self.run_with_worker([lambda: self.say(5, " Computer, take notes on nothing."),
                              lambda: self.say(9, " Computer, end the note.")])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "nothing.md")))
        self.assertTrue(any("nothing was said" in n for n in self.scribe.notes))

    def test_opening_a_note_shows_it_on_the_notes_page_with_its_last_entries_said(self):
        today = f"{datetime.date.today():%Y-%m-%d}"
        self.run_with_worker([lambda: self.say(5, " Computer, add to the shopping list: eggs."),
                              lambda: self.say(9, " Computer, open the shopping list note."),
                              lambda: self.say(13, " Computer, open my notes."),
                              lambda: self.say(17, " Computer, open the journal."),
                              lambda: self.say(21, " Computer, open the notes folder.")])
        self.assertEqual(self.notes.shown, [("notebook", "shopping-list"), ("journal", today)])
        self.assertEqual(self.windows.browsed, ["http://localhost:8803/#/notebook/shopping-list", "http://localhost:8803/",
                                                f"http://localhost:8803/#/journal/{today}"])
        self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "journal", f"{today}.md")))  # today's page, made
        self.assertEqual(self.windows.opened, [self.tmp.name])  # the folder, in Explorer
        self.assertTrue(any(re.search(r"- \d\d:\d\d Eggs", n) for n in self.scribe.notes))

    def test_a_notes_page_open_already_turns_to_the_note_and_comes_forward(self):
        self.d.windows = self.windows = OpeningWindows(
            [{"handle": 7, "tab": None, "process": "firefox", "rank": 0, "active": True,
              "title": "Ideas · s2t notes — Mozilla Firefox"}])
        self.run_with_worker([lambda: self.say(5, " Computer, add to the shopping list: eggs."),
                              lambda: self.say(9, " Computer, open the shopping list note.")])
        self.assertEqual((self.notes.shown, self.windows.browsed), ([("notebook", "shopping-list")], []))
        self.assertEqual(self.windows.brought, ["Ideas · s2t notes — Mozilla Firefox"])
        self.assertTrue(any('the notes page, turned to "Shopping list", was open in Firefox' in n for n in self.scribe.notes))

    def test_this_recordings_note_and_a_notes_page_that_is_not_running(self):
        self.notes.running = False
        self.run_with_worker([lambda: self.say(5, " Computer, show this note.")])
        self.assertTrue(self.notes.started)
        self.assertEqual(self.notes.shown, [("recording", "2026-10-20/120000")])
        self.assertEqual(self.windows.browsed, ["http://localhost:8803/#/recording/2026-10-20/120000"])

    def test_all_my_notes_matched_by_meaning_open_the_notes_page_at_all_of_them(self):
        self.nb.add("shopping list", "eggs", WHEN)
        cmd = type("C", (), {"do": "notebook", "rule": {"do": "notebook", "action": "open", "intent": "notebook/open"},
                             "args": {"text": "all the notes I have made"}, "phrase": "show me all the notes I have made"})()
        self.run_with_worker([lambda: self.d._put(("command", cmd, {"text": ""}, seg(5, ""), self.session))])
        self.assertEqual((self.notes.shown, self.windows.browsed), ([], ["http://localhost:8803/"]))

    def test_opening_an_unknown_note_says_which_exist(self):
        self.run_with_worker([lambda: self.say(5, " Computer, add to the shopping list: eggs."),
                              lambda: self.say(9, " Computer, open the recipes note."),
                              lambda: self.say(13, " Computer, list my notes.")])
        self.assertEqual((self.windows.opened, self.windows.browsed, self.notes.shown), ([], [], []))
        # refused by its slot before the command runs (s2t/slots.py open_note), the notes there are named
        self.assertTrue(any('no note called "recipes"' in n and "Shopping list" in n and "nothing was done" in n
                            for n in self.scribe.notes), self.scribe.notes)
        self.assertTrue(any(n.startswith("notes in ") and "Shopping list" in n for n in self.scribe.notes))


class SaidTest(unittest.TestCase):
    def test_the_words_after_computer_where_it_opens_the_line(self):
        self.assertEqual(GRAMMAR.said(" Computer, shopping list."), "shopping list")
        self.assertEqual(GRAMMAR.said(" Okay computer, the Frostline meeting"), "the Frostline meeting")
        self.assertEqual(GRAMMAR.said(" Computer."), "")
        self.assertEqual(GRAMMAR.said(" Shopping list."), "")
        self.assertEqual(GRAMMAR.said(" My idea. Computer, shopping list."), "")


class TitleQuestionTest(NoteDispatchTest):
    """"Computer, new note" with no title asks what the text note is called; the next line said after "computer"
    names it."""

    def asked(self):
        return any("What should the text note be called?" in n for n in self.scribe.notes)

    def test_the_next_line_after_computer_names_the_note_and_stays_out_of_the_recording(self):
        kept = []
        self.run_with_worker([lambda: self.say(5, " Computer, new note."),
                              lambda: self.say(9, " Computer, shopping list."),
                              lambda: kept.extend(self.d.final(seg(9, " Computer, shopping list."), self.session)),
                              lambda: self.say(13, " Eggs and milk."),
                              lambda: self.say(17, " Computer, end the note.")])
        self.assertTrue(self.asked())
        self.assertEqual(kept, [])
        self.assertTrue(any('taking notes in "Shopping list"' in n for n in self.scribe.notes))
        self.assertIn("Eggs and milk.", read(os.path.join(self.tmp.name, "shopping-list.md")))

    def test_a_title_that_sounds_like_a_command_by_meaning_is_still_the_title(self):
        self.run_with_worker([lambda: self.say(5, " Computer, new note."),
                              lambda: self.say(9, " Computer, the Frostline meeting."),
                              lambda: self.say(13, " Computer, end the note.")])
        self.assertTrue(any('taking notes in "Frostline meeting"' in n for n in self.scribe.notes))
        self.assertFalse(any("Did you mean" in n for n in self.scribe.notes))

    def test_a_command_of_the_rules_said_instead_runs_and_drops_the_question(self):
        self.run_with_worker([lambda: self.say(5, " Computer, new note."),
                              lambda: self.say(9, " Computer, stop recording.")])
        self.assertEqual(len(self.scribe.later_calls), 1)  # the stop
        self.assertTrue(any("not waiting for the title any more" in n for n in self.scribe.notes))
        self.assertIsNone(self.d._taking)

    def test_speech_without_the_wake_word_is_not_the_title(self):
        kept = []
        self.run_with_worker([lambda: self.say(5, " Computer, new note."),
                              lambda: self.say(9, " Just thinking aloud here."),
                              lambda: kept.extend(self.d.final(seg(9, " Just thinking aloud here."), self.session)),
                              lambda: self.say(13, " Computer, lecture."),
                              lambda: self.say(17, " Computer, end the note.")])
        self.assertEqual(len(kept), 1)  # into the recording's transcript, as speech
        self.assertTrue(any('taking notes in "Lecture"' in n for n in self.scribe.notes))

    def test_no_title_in_time_starts_no_note(self):
        from s2t import dispatch as module
        was, module.WORDS_WAIT = module.WORDS_WAIT, 0.05
        try:
            self.run_with_worker([lambda: self.say(5, " Computer, new note.")])
        finally:
            module.WORDS_WAIT = was
        self.assertTrue(self.asked())
        self.assertIn("no answer", self.scribe.notes)
        self.assertIsNone(self.d._taking)

    def test_stopping_the_recording_drops_the_question(self):
        self.run_with_worker([lambda: self.say(5, " Computer, new note."), self.d.stopped])
        self.assertTrue(any("the recording stopped, so no note was started" in n for n in self.scribe.notes))
        self.assertIsNone(self.d._taking)

    def test_a_named_new_note_needs_no_question(self):
        self.run_with_worker([lambda: self.say(5, " Computer, new note called lecture."),
                              lambda: self.say(9, " Computer, end the note.")])
        self.assertFalse(self.asked())
        self.assertTrue(any('taking notes in "Lecture"' in n for n in self.scribe.notes))


if __name__ == "__main__":
    unittest.main()
