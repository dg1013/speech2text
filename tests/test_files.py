import os
import tempfile
import time
import unittest

from s2t.files import Files, ago, letters


class AgoTest(unittest.TestCase):
    def test_rounds_to_the_unit_that_fits(self):
        now = 1_000_000.0
        for seconds, text in ((5, "just now"), (90, "1 minute ago"), (7200, "2 hours ago"), (3 * 86400, "3 days ago"),
                              (15 * 86400, "2 weeks ago")):
            self.assertEqual(ago(now - seconds, now), text)
        self.assertRegex(ago(now - 400 * 86400, now), r"^\d{4}-\d{2}-\d{2}$")


class FilesTest(unittest.TestCase):
    def setUp(self):
        self.top = tempfile.TemporaryDirectory()
        self.addCleanup(self.top.cleanup)
        self.docs = os.path.join(self.top.name, "Documents")
        self.down = os.path.join(self.top.name, "Downloads")
        os.makedirs(os.path.join(self.docs, "drafts"))
        os.makedirs(os.path.join(self.down, "deep", "deeper"))
        self.files = Files({"folders": [self.docs, self.down], "recent": 3})
        now = time.time()
        for i, (path, age) in enumerate([("Documents/Quarterly-Report_v2.docx", 3600), ("Documents/drafts/essay.md", 60),
                                         ("Documents/notes.txt", 7200), ("Downloads/report.pdf", 10),
                                         ("Downloads/deep/deeper/toodeep.txt", 5), ("Documents/photo.png", 1),
                                         ("Documents/~$Quarterly-Report_v2.docx", 1)]):
            path = os.path.join(self.top.name, path)
            with open(path, "w") as f:
                f.write("x")
            os.utime(path, (now - age, now - age))

    def test_recent_lists_the_newest_of_the_right_kinds_only(self):
        self.assertEqual([f.name for f in self.files.recent()], ["report.pdf", "essay.md", "Quarterly-Report_v2.docx"])
        self.assertEqual([f.label for f in self.files.recent()], ["Downloads", "Documents", "Documents"])

    def test_names_match_by_letters(self):
        self.assertEqual([f.name for f in self.files.named("quarterly report")], ["Quarterly-Report_v2.docx"])
        self.assertEqual([f.name for f in self.files.named("report")], ["report.pdf", "Quarterly-Report_v2.docx"])
        self.assertEqual([f.name for f in self.files.named("the essay")], [])  # every spoken word must fit
        self.assertEqual([f.name for f in self.files.named("essay")], ["essay.md"])
        self.assertEqual(self.files.named(""), [])

    def test_a_path_chosen_another_way(self):
        found = self.files.find(os.path.join(self.docs, "notes.txt"))
        self.assertEqual((found.name, found.label), ("notes.txt", "Documents"))
        self.assertIsNone(self.files.find(os.path.join(self.docs, "missing.txt")))
        self.assertIn("notes.txt (Documents, 2 hours ago)", found.describe())

    def test_how_a_phrase_says_which_file(self):
        for text, source in (("browse for a file and run the AI check on it", ("dialog", None)),
                             ("scan my latest, downloaded document for AI generated text", ("newest", "download")),
                             ("run the AI check on the latest download", ("newest", "download")),
                             ("the newest file in my documents", ("newest", "document")),
                             ("the most recent file", ("newest", None)),
                             ("select a document to run the AI test on that document for me", ("list", None)),
                             ("check the file quarterly report for AI", ("named", "quarterly report")),
                             ("use the file called essay and check it", ("named", "essay")),
                             ("notes", ("named", "notes")), ("check the file for AI", ("current", None)),
                             ("", ("current", None))):
            self.assertEqual(self.files.source(text), source, text)

    def test_newest_in_a_folder(self):
        self.assertEqual(self.files.newest("download").name, "report.pdf")
        self.assertEqual(self.files.newest("document").name, "essay.md")
        self.assertEqual(self.files.newest().name, "report.pdf")
        self.assertIsNone(self.files.newest("pictures"))

    def test_letters(self):
        self.assertEqual(letters("Quarterly-Report_v2"), "quarterlyreportv2")

    def test_a_folder_named_with_the_name_holds_the_search_to_it(self):
        for folder in (self.docs, self.down):
            with open(os.path.join(folder, "Sales_Letter-6.pdf"), "w") as f:
                f.write("x")
        kind, spoken = self.files.source("run an AI check on sales letter 6. In the download folder.")
        found = self.files.named(spoken)  # the folder holds the search, and isn't taken for part of the name
        self.assertEqual((kind, [(f.name, f.label) for f in found]), ("named", [("Sales_Letter-6.pdf", "Downloads")]))
        self.assertEqual([f.label for f in self.files.named("sales letter 6 in my documents")], ["Documents"])
        self.assertEqual(self.files.looked_in("letter 7 from the downloads folder"), ("letter 7", [self.down]))

    def test_a_word_heard_a_letter_off_still_finds_the_file(self):
        for name in ("Jordan Example Speech - Garden Draft.docx", "Sales_Letter-6.pdf"):
            with open(os.path.join(self.docs, name), "w") as f:
                f.write("x")
        found = self.files.named("Gordan Example speech, garden draft, in the documents folder")  # a letter off
        self.assertEqual([f.name for f in found], ["Jordan Example Speech - Garden Draft.docx"])
        self.assertEqual(self.files.named("sales letter 7"), [])  # a number has to be exact
        self.assertEqual([f.name for f in self.files.named("quarterly reprot")], ["Quarterly-Report_v2.docx"])
        self.assertEqual(self.files.named("quarterly summary"), [])  # a word like none of the name's isn't taken


if __name__ == "__main__":
    unittest.main()
