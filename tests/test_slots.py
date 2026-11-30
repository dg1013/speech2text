"""s2t/slots.py: the slot types against a world, odd names for a new note, readings checked and described, and a
clause of a long line read as a command only with its slots."""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from s2t.commands import Command  # noqa: E402
from s2t.files import Files, Found, Snapshot  # noqa: E402
from s2t.sinks.windows import find_window  # noqa: E402
from s2t.slots import (FOUND, IMPOSSIBLE, MISSING, NEW, SAMPLE, TYPES, UNCHECKED, WORDING, Slots, World,  # noqa: E402
                       expected, odd_name, with_applications)


def found(name, folder="/docs"):
    """A file a scan saw (s2t/files.py), in a folder called Documents unless said."""
    return Found(os.path.join(folder, name), folder, os.path.basename(folder), 1.0, 10)


def command(do, action=None, args=None, phrase="", text=None):
    rule = {"do": do, **({"action": action} if action else {}), **({"text": text} if text else {})}
    return Command(rule, args or {}, phrase, (0, 0))


class TypesTest(unittest.TestCase):
    def find(self, kind, words, world=SAMPLE, own=True, **spec):
        """(status, value) of the type's finder; a why, when it gives one, is kept in self.why."""
        got = TYPES[kind](words, world, own, spec)
        self.why = got[2] if len(got) == 3 else ""
        return got[:2]

    def test_company(self):
        self.assertEqual(self.find("company", "Frostline")[0], FOUND)
        self.assertEqual(self.find("company", "the frost line")[1]["name"], "Frostline")  # Whisper's spacing
        self.assertEqual(self.find("company", "search going overall")[0], IMPOSSIBLE)  # its own words, no company
        self.assertEqual(self.find("company", "search going overall", own=False)[0], MISSING)  # a command's words
        for stand_in in ("it", "this one", "the application", "", "my job"):
            self.assertEqual(self.find("company", stand_in)[0], MISSING, stand_in)
        self.assertEqual(self.find("company", "Frostline", World())[0], UNCHECKED)  # the tracker isn't reachable

    def test_a_day_and_a_notes_text(self):
        self.assertEqual(self.find("when", "by Friday")[0], FOUND)
        self.assertEqual(self.find("when", "email the team")[0], MISSING)
        self.assertEqual(self.find("note_text", " ")[0], MISSING)
        self.assertEqual(self.find("note_text", "eggs")[0], FOUND)  # one word is a note's text: "add eggs to the list"

    def test_note(self):
        world = World(notes=["Shopping list"])
        self.assertEqual(self.find("note", "the shopping list", world), (FOUND, "Shopping list"))
        self.assertEqual(self.find("note", "the journal", world), (FOUND, "journal"))
        self.assertEqual(self.find("note", "packing list", world), (NEW, "Packing list"))
        self.assertEqual(self.find("note", "packing list", World(notes=lambda: ["Packing list"]))[0], FOUND)  # lazily
        self.assertEqual(self.find("note", "packing list", World())[0], UNCHECKED)

    def test_a_note_to_open_must_exist(self):
        world = World(notes=["Shopping list", "shopping-list"])  # a note by its title and its file's name
        self.assertEqual(self.find("open_note", "the shopping list", world), (FOUND, "Shopping list"))
        self.assertEqual(self.find("open_note", "packing list", world), (IMPOSSIBLE, "Packing list"))  # opening makes none
        self.assertEqual(self.find("open_note", "all my notes", world), (FOUND, "all the notes"))
        self.assertEqual(self.find("open_note", "today's journal", world), (FOUND, "journal"))
        self.assertEqual(self.find("open_note", "", world)[0], MISSING)  # the notes page, or the folder: the rule says
        self.assertEqual(self.find("open_note", "packing list", World())[0], UNCHECKED)

    def test_a_file_is_found_in_the_last_scan_or_left_unchecked(self):
        world = World(files=Snapshot(Files({"folders": []}), [found("Quarterly Report.docx")], 0.0))
        self.assertEqual(self.find("file", "quarterly report", world), (FOUND, "Quarterly Report.docx"))
        self.assertEqual(self.find("file", "the most recent download", world)[0], UNCHECKED)  # none from Downloads
        self.assertEqual(self.find("file", "the newest file", world), (FOUND, "Quarterly Report.docx"))
        self.assertEqual(self.find("file", "budget", world)[0], UNCHECKED)  # maybe newer than the scan: not ruled out
        self.assertEqual(self.find("file", "pick a file", world), (FOUND, "a file to choose"))
        self.assertEqual(self.find("file", "the file", world)[0], MISSING)  # the current one, and none is chosen
        self.assertEqual(self.find("file", "the file", World(files=world.files, current_file=True))[0], FOUND)
        self.assertEqual(self.find("file", "quarterly report", World())[0], UNCHECKED)  # no scan yet

    def test_a_resume_named_after_the_word(self):
        world = World(files=Snapshot(Files({"folders": []}), [found("Jordan Example Resume.docx")], 0.0))
        said = "check suitability for the data role using the resume {}"
        self.assertEqual(self.find("resume", said.format("Jordan Example"), world), (FOUND, "Jordan Example Resume.docx"))
        self.assertEqual(self.find("resume", said.format("Jane Doe"), world)[0], UNCHECKED)  # Claude Code looks for it
        self.assertEqual(self.find("resume", "check my suitability for the data role", world)[0], MISSING)  # its own

    def test_state(self):
        self.assertEqual(self.find("unknown", "", World(unknown=True))[0], FOUND)
        self.assertEqual(self.find("unknown", "", World())[0], IMPOSSIBLE)  # nothing to teach

    # --- the sharper checks: a slot's keys, and the types the catch-all text was split into ---

    def test_a_company_with_an_open_or_an_archived_application(self):
        self.assertEqual(self.find("company", "Frostline", open=True)[0], FOUND)
        self.assertEqual(self.find("company", "Oldfield")[0], FOUND)  # with no key, the command decides
        self.assertEqual(self.find("company", "Oldfield", open=True)[0], IMPOSSIBLE)
        self.assertEqual(self.why, "Oldfield's application is archived")
        self.assertEqual(self.find("company", "Oldfield", archived=True)[0], FOUND)
        self.assertEqual(self.find("company", "Frostline", archived=True)[0], IMPOSSIBLE)
        self.assertEqual(self.why, "Frostline has no archived application")
        older = World(companies=[{"id": 1, "name": "Frostline"}])  # fetched without its applications
        self.assertEqual(self.find("company", "Frostline", older, open=True)[0], FOUND)

    def test_a_day_to_come_or_gone(self):
        self.assertEqual(self.find("when", "by last Friday", future=True)[0], IMPOSSIBLE)
        self.assertIn("last Friday has passed", self.why)
        self.assertEqual(self.find("when", "yesterday", future=True)[0], IMPOSSIBLE)
        self.assertEqual(self.find("when", "tomorrow at 3", future=True)[0], FOUND)
        self.assertEqual(self.find("when", "at 3", future=True)[0], FOUND)  # a time alone: today's or tomorrow's
        self.assertEqual(self.find("when", "yesterday")[0], FOUND)  # with no key: any day
        self.assertEqual(self.find("when", "yesterday about the slides", past=True)[0], FOUND)
        self.assertLessEqual(self.find("when", "on Monday", past=True)[1].day, datetime.date.today())  # the last one
        self.assertEqual(self.find("when", "tomorrow: they want the slides", past=True)[0], IMPOSSIBLE)
        self.assertEqual(self.why, "tomorrow is still to come")
        self.assertEqual(self.find("when", "Frostline: they want the slides by tomorrow", past=True)[0], MISSING)  # in the notes

    def test_a_task_title(self):
        self.assertEqual(self.find("task_title", "send Frostline the contract by Friday"), (FOUND, "send the contract"))
        self.assertEqual(self.find("task_title", "call them back"), (FOUND, "call them back"))
        self.assertEqual(self.find("task_title", "by Friday")[0], MISSING)
        self.assertEqual(self.find("task_title", "what is the delivery date")[0], IMPOSSIBLE)
        self.assertIn("is a question, not a task", self.why)
        self.assertEqual(self.find("task_title", " ".join(["word"] * 20))[0], FOUND)
        self.assertEqual(self.find("task_title", " ".join(["word"] * 21))[0], IMPOSSIBLE)
        self.assertIn("21 words are more like words said than a task", self.why)

    def test_a_title_for_taking_notes(self):
        self.assertEqual(self.find("title", "the Frostline meeting"), (FOUND, "Frostline meeting"))
        self.assertEqual(self.find("title", "my essay"), (NEW, "Essay"))
        self.assertEqual(self.find("title", "Monday")[0], IMPOSSIBLE)
        self.assertEqual(self.why, '"Monday" is a day, not a title')
        self.assertEqual(self.find("title", "the journal")[0], IMPOSSIBLE)
        self.assertIn("means the journal", self.why)
        self.assertEqual(self.find("title", "my notes")[0], IMPOSSIBLE)
        self.assertEqual(self.find("title", "what we said about the plan for the year")[0], IMPOSSIBLE)
        self.assertIn("more like words said than a title", self.why)
        self.assertEqual(self.find("title", "ideas that came up")[0], IMPOSSIBLE)  # a clause
        self.assertEqual(self.find("title", "")[0], MISSING)
        self.assertEqual(self.find("title", "my essay", World())[0], UNCHECKED)

    def test_a_file_of_a_kind(self):
        world = World(files=Snapshot(Files({"folders": []}), [found("Quarterly Report.docx"), found("budget.csv")], 0.0))
        self.assertEqual(self.find("file", "quarterly report", world, kinds=["docx", "pdf"]), (FOUND, "Quarterly Report.docx"))
        self.assertEqual(self.find("file", "budget", world, kinds=["docx", "pdf", "txt", "md"])[0], IMPOSSIBLE)
        self.assertEqual(self.why, '"budget.csv" is no docx, pdf, txt or md file')
        self.assertEqual(self.find("file", "budget", world)[0], FOUND)  # no kinds asked: any
        self.assertEqual(self.find("file", "pick a file", world, kinds=["docx"])[0], FOUND)  # not known yet
        self.assertEqual(self.find("file", "the file", World(files=world.files, current_file=True), kinds=["docx"])[0], FOUND)
        resume = World(files=Snapshot(Files({"folders": []}), [found("Jane Doe Resume.txt")], 0.0))
        said = "check suitability for the data role using the resume Jane Doe"
        self.assertEqual(self.find("resume", said, resume, kinds=["docx", "pdf"])[0], IMPOSSIBLE)
        self.assertEqual(self.find("resume", said, resume)[0], FOUND)

    def test_a_window_to_type_into(self):
        self.assertEqual(self.find("window", "Notepad")[1]["title"], "Untitled - Notepad")
        self.assertEqual(self.find("window", "the browser")[1]["process"], "chrome")
        self.assertEqual(self.find("window", "the tracker")[1]["process"], "chrome")  # by its title's words
        self.assertEqual(self.find("window", "Word")[1]["title"], "Document1 - Word")
        for stand_in in ("", "the window", "this window", "it"):
            self.assertEqual(self.find("window", stand_in)[0], MISSING, stand_in)  # the focused window
        self.assertEqual(self.find("window", "the room")[0], UNCHECKED)  # maybe newer than the listing
        self.assertEqual(self.find("window", "Notepad", World())[0], UNCHECKED)  # no listing yet

    def test_what_was_said_or_shown(self):
        self.assertEqual(self.find("said", "hello world"), (FOUND, "hello world"))
        self.assertEqual(self.find("said", " ")[0], MISSING)
        self.assertEqual(self.find("said", "", source="last")[0], FOUND)
        self.assertEqual(self.find("said", "", World(), source="last")[0], IMPOSSIBLE)
        self.assertEqual(self.why, "nothing has been said yet")
        self.assertEqual(self.find("said", "", source="result")[0], FOUND)
        self.assertEqual(self.find("said", "", World(), source="result")[0], IMPOSSIBLE)
        self.assertEqual(self.why, "the bot has shown no result yet to type")

    def test_every_type_has_its_wording(self):
        self.assertEqual(set(WORDING), set(TYPES))
        self.assertEqual(expected({"type": "when", "future": True}), "a day or time (to come, not past)")
        self.assertEqual(expected({"type": "file", "kinds": ["docx", "pdf"]}),
                         "a file: picked, the newest, the current one, or one by its name (a docx or pdf file)")

    def test_companies_with_their_applications(self):
        companies = [{"id": 1, "name": "Frostline"}, {"id": 2, "name": "Oldfield"}]
        open_apps = [{"id": 9, "status": "screening", "company": {"id": 1}}]
        archived = [{"id": 6, "status": "applied", "company": {"id": 2}}, {"id": 7, "company": {"id": 1}}]
        self.assertEqual(with_applications(companies, open_apps, archived), [
            {"id": 1, "name": "Frostline", "applications": [{"id": 9, "status": "screening"}], "archived": 1},
            {"id": 2, "name": "Oldfield", "applications": [], "archived": 1}])


class FindWindowTest(unittest.TestCase):
    """s2t/sinks/windows.py find_window: the open window spoken words name."""

    def test_by_program_name_title_words_and_place(self):
        windows = SAMPLE.windows
        self.assertEqual(find_window("notepad", windows)["handle"], 1)
        self.assertEqual(find_window("note pad", windows)["handle"], 1)  # Whisper's spacing
        self.assertEqual(find_window("Google Chrome", windows)["handle"], 2)
        self.assertEqual(find_window("the word document", windows)["handle"], 3)
        self.assertIsNone(find_window("the room", windows))
        self.assertIsNone(find_window("the window", windows))  # the focused one, not a name
        two = [{"handle": 5, "process": "chrome", "title": "Mail - Google Chrome", "rank": 1},
               {"handle": 6, "process": "chrome", "title": "Tracker - Google Chrome", "rank": 0}]
        self.assertEqual(find_window("the browser", two)["handle"], 6)  # the one nearest the front
        self.assertEqual(find_window("the mail tab", two)["handle"], 5)
        self.assertIsNone(find_window("the office tomorrow into Notepad", windows))  # not every word is in a title
        more = [{"handle": 7, "process": "Code", "title": "slots.py - s2t - Visual Studio Code", "rank": 0},
                {"handle": 8, "process": "EXCEL", "title": "budget.xlsx - Excel", "rank": 1},
                {"handle": 9, "process": "notepad", "title": "Frostline notes - Notepad", "rank": 2}]
        self.assertIsNone(find_window("the code review channel", more))  # one word of a title is no name
        self.assertEqual(find_window("the budget spreadsheet", more)["handle"], 8)
        self.assertEqual(find_window("Frostline's notes", more)["handle"], 9)
        self.assertEqual(find_window("vscode", more)["handle"], 7)
        self.assertIsNone(find_window("the document", more))  # nothing but filler words


class OddNameTest(unittest.TestCase):
    def test_odd_names(self):
        self.assertEqual(odd_name("Monday"), ("a day", True))
        self.assertEqual(odd_name("next Friday"), ("a day", True))
        self.assertEqual(odd_name("Journal that buy milk")[1], True)
        self.assertEqual(odd_name("the tracker"), ("another command's word", False))
        self.assertEqual(odd_name("my tasks"), ("another command's word", False))
        for fine in ("Shopping list", "Monday meeting", "Frostline prep notes", "Ideas"):
            self.assertIsNone(odd_name(fine), fine)


class ReadTest(unittest.TestCase):
    SLOTS = Slots([
        {"intent": "tracker/message", "label": "log a message in the tracker",
         "rule": {"do": "tracker", "action": "message"}, "slots": {"company": {"type": "company", "required": True}}},
        {"intent": "notebook/add", "label": "add to a named note", "rule": {"do": "notebook", "action": "add"},
         "slots": {"name": {"type": "note"}, "text": {"type": "note_text", "required": True}}},
        {"intent": "notebook/journal", "label": "add a note to today's journal page",
         "rule": {"do": "notebook", "action": "add"}},
        {"intent": "visit", "label": "visit a company", "rule": {"do": "visit"},
         "slots": {"company": {"type": "company", "required": True, "from": "text"}}},
        {"intent": "windows/type", "label": "type text into the window", "rule": {"do": "type"},
         "slots": {"text": {"type": "said", "required": True}, "window": {"type": "window", "from": "window"}}},
    ])

    def read(self, c, world=SAMPLE):
        return self.SLOTS.read(c, world)

    def test_a_company_that_isnt_one(self):
        reading = self.read(command("tracker", "message", {"company": "search going overall"}))
        self.assertEqual(reading.defects, ['no company called "search going overall"'])
        self.assertEqual(self.read(command("tracker", "message", {"company": "Acme"})).defects, [])
        self.assertEqual(self.read(command("tracker", "message", {"company": "Acme"}), World()).defects, [])

    def test_from_a_group(self):
        """A slot's words may be a rule's group (from: text): "visit over" names a company that isn't one."""
        self.assertEqual(self.read(command("visit", None, {"text": "over"})).defects, ['no company called "over"'])
        self.assertEqual(self.read(command("visit", None, {"text": "Frostline"})).defects, [])

    def test_shared_slots_and_new_notes(self):
        """notebook/journal has no slots of its own: notebook/add's are the command's."""
        self.assertEqual(self.SLOTS.label(command("notebook", "add")), "add to a named note")
        reading = self.read(command("notebook", "add", {"name": "Monday", "text": "the parcel comes"}))
        self.assertEqual(reading.defects, ['a new note called "Monday" (a day)'])
        reading = self.read(command("notebook", "add", {"name": "tasks", "text": "the Frostline contract"}))
        self.assertEqual((reading.defects, reading.doubts), ([], ['a new note called "Tasks" (another command\'s word)']))
        self.assertEqual(self.read(command("notebook", "add", {"text": "buy milk"})).defects, [])  # the journal

    def test_describe(self):
        reading = self.read(command("tracker", "message", {"company": "frost line"}))
        self.assertEqual(self.SLOTS.describe(reading), "log a message in the tracker: Frostline")
        reading = self.read(command("notebook", "add", {"name": "shopping list", "text": "eggs"}))
        self.assertEqual(self.SLOTS.describe(reading), 'add to a named note: shopping list "eggs"')

    def test_notes_to_open_and_files_read_and_described(self):
        slots = Slots([
            {"intent": "notebook/open", "label": "open a note", "rule": {"do": "notebook", "action": "open"},
             "slots": {"name": {"type": "open_note"}}},
            {"intent": "files/named", "label": "use a file by its name", "rule": {"do": "files", "action": "named"},
             "slots": {"file": {"type": "file"}}}])
        reading = slots.read(command("notebook", "open", {"name": "recipes"}), World(notes=["Shopping list"]))
        self.assertEqual(reading.defects, ['no note called "recipes" (the notes: Shopping list)'])
        world = World(files=Snapshot(Files({"folders": []}), [found("Quarterly Report.docx")], 0.0))
        reading = slots.read(command("files", "named", {"text": "quarterly report"}), world)
        self.assertEqual(slots.describe(reading), "use a file by its name: Quarterly Report.docx")

    def test_unknown_types_are_refused(self):
        with self.assertRaises(ValueError):
            Slots([{"intent": "x", "rule": {"do": "x"}, "slots": {"y": {"type": "colour"}}}])
        with self.assertRaises(ValueError):  # a key on a type it doesn't go on
            Slots([{"intent": "x", "rule": {"do": "x"}, "slots": {"y": {"type": "company", "future": True}}}])
        with self.assertRaises(ValueError):  # a key misspelt
            Slots([{"intent": "x", "rule": {"do": "x"}, "slots": {"y": {"type": "when", "futur": True}}}])

    def test_typing_into_a_window_described(self):
        reading = self.read(command("type", None, {"text": "hello world", "window": "Notepad"}))
        self.assertEqual(self.SLOTS.describe(reading), 'type text into the window: into Untitled - Notepad "hello world"')
        self.assertEqual(self.read(command("type", None, {"text": "hello world"})).defects, [])  # the focused window
        with self.assertRaises(ValueError):  # a source that isn't one
            Slots([{"intent": "x", "rule": {"do": "x"}, "slots": {"y": {"type": "said", "source": "clipboard"}}}])


class LongLineTest(unittest.TestCase):
    """A line longer than a command is waited for: a clause whose slots check out is asked about (Grammar.long)."""
    from s2t.commands import EXAMPLE as _EXAMPLE, load as _load, sampled as _sampled
    GRAMMAR = _sampled(_load(local=_EXAMPLE)[1])  # the rules alone here (the model isn't loaded), against the sample tracker

    def read(self, line):
        found = self.GRAMMAR.trailing(line)
        return found[-1] if found else None

    def test_a_clause_with_its_slots_is_asked_about(self):
        c = self.read(" Computer, so I was looking at the week ahead and I wanted to say, tracker task: send Frostline the"
                      " contract, because they asked twice.")
        self.assertEqual((c.do, c.rule.get("action")), ("tracker", "task"))
        self.assertTrue(c.unsure and c.long)
        self.assertEqual(c.labels, ['add a tracker task: Frostline "send the contract"'])
        self.assertIn('read from "tracker task: send Frostline the contra', c.why)

    def test_long_speech_stays_speech(self):
        for line in (" Computer science covers far more than programming, from the theory of computation to the design"
                     " of networks and databases.",
                     " Computer, the weather turned cold this afternoon and the bus was late again, so the walk home"
                     " took almost an hour in the end."):
            self.assertIsNone(self.read(line), line)

    def test_not_without_a_slot_named(self):
        """A clause that is a command only by its free words ("type ...") is no command in a long line."""
        self.assertIsNone(self.read(" Computer, there was one more thing about the charts, type, the ones drawn up"
                                    " for the planning session with the whole group."))

    def test_okay_computer_opens_the_sentence(self):
        c = self.read(" Okay computer. Log a call with Frostline: they want a second meeting.")
        self.assertEqual((c.do, c.rule.get("action")), ("tracker", "message"))
        self.assertFalse(c.unsure)


if __name__ == "__main__":
    unittest.main()
