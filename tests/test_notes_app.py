import asyncio
import os
import socket
import tempfile
import time
import unittest

from fastapi.testclient import TestClient

from s2t.notes_app import NotesApp, State, Store, build, serve


def write(path, text, age=0.0):
    """A file with this text, last changed `age` seconds ago."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    when = time.time() - age
    os.utime(path, (when, when))
    return path


class Notes(unittest.TestCase):
    """A notebook folder, a recordings folder and a transcripts folder with one note of each kind, and some that aren't
    notes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = os.path.join(self.tmp.name, "notes")
        self.recordings = os.path.join(self.tmp.name, "recordings")
        self.transcripts = os.path.join(self.tmp.name, "transcripts")
        self.shopping = write(os.path.join(self.folder, "shopping-list.md"),
                              "# Shopping list\n\n## 2026-10-23\n\n- 09:15 Eggs\n- 09:16 Oat milk\n", age=60)
        write(os.path.join(self.folder, "ideas.md"), "# Ideas\n\n## 2026-10-22\n\n**14:05** A voice controlled editor.\n\n",
              age=3600)
        write(os.path.join(self.folder, "journal", "2026-10-23.md"), "# Journal 2026-10-23\n\n- 08:00 Call the dentist\n",
              age=120)
        write(os.path.join(self.recordings, "2026-10-23", "101500", "note.md"),
              "# Note 2026-10-23 10:15\n\n**00:00:03** Okay, the plan for the week.\n", age=30)
        write(os.path.join(self.recordings, "2026-10-23", "101500", "audio.wav"), "RIFF")
        write(os.path.join(self.transcripts, "Team call.md"),
              "# Team call\n\nLanguages: en\n\n**00:05.2** Speaker 1: Hello all.\n\n", age=7200)
        write(os.path.join(self.transcripts, "english", "Team call.md"), "# Team call\n\n**00:05.2** Hello all.\n\n",
              age=7000)
        write(os.path.join(self.folder, ".hidden.md"), "# Hidden\n")
        write(os.path.join(self.folder, "journal", "draft.md"), "# Not a day\n")
        write(os.path.join(self.transcripts, "Team call.jsonl"), "{}\n")
        self.store = Store(self.folder, self.recordings, self.transcripts)

    def tearDown(self):
        self.tmp.cleanup()


class StoreTest(Notes):
    def test_every_kind_is_listed_newest_first_with_its_title_and_a_preview(self):
        items = self.store.items()
        self.assertEqual([(i["kind"], i["id"]) for i in items],
                         [("notebook", "shopping-list"), ("notebook", "ideas"), ("journal", "2026-10-23"),
                          ("recording", "2026-10-23/101500"), ("transcript", "english/Team call"),
                          ("transcript", "Team call")])
        shopping, ideas, _, recording, _, call = items
        self.assertEqual((shopping["title"], shopping["preview"]), ("Shopping list", "Oat milk"))  # its latest entry
        self.assertEqual(ideas["preview"], "A voice controlled editor.")
        self.assertEqual((recording["title"], recording["preview"]), ("Note 2026-10-23 10:15", "Okay, the plan for the week."))
        self.assertEqual(call["preview"], "Speaker 1: Hello all.")  # its opening, without the languages line

    def test_a_note_comes_as_html_with_any_html_written_in_it_escaped(self):
        write(os.path.join(self.folder, "odd.md"), "# Odd\n\n<script>alert(1)</script> and <b>bold</b>\n")
        odd = self.store.read("notebook", "odd")
        self.assertNotIn("<script>", odd["html"])
        self.assertIn("&lt;script&gt;", odd["html"])
        shopping = self.store.read("notebook", "shopping-list")
        self.assertIn("<li>09:15 Eggs</li>", shopping["html"])
        with open(self.shopping, encoding="utf-8") as f:
            self.assertEqual(shopping["text"], f.read())

    def test_ids_that_would_lead_out_of_their_folder_find_nothing(self):
        outside = write(os.path.join(self.tmp.name, "secret.md"), "# Secret\n")
        os.symlink(outside, os.path.join(self.folder, "link.md"))
        for kind, id_ in [("notebook", "../transcripts/Team call"), ("notebook", "journal/2026-10-23"),
                          ("notebook", "link"), ("notebook", ".hidden"), ("notebook", ""), ("notebook", None),
                          ("journal", "../shopping-list"), ("journal", "draft"),
                          ("recording", "2026-10-23/../../notes/shopping-list"), ("recording", "2026-10-23"),
                          ("transcript", "../recordings/2026-10-23/101500/note"),
                          ("transcript", "english/../../../secret"), ("transcript", "/etc/passwd"),
                          ("transcript", "Team call.jsonl"), ("anything", "x")]:
            self.assertIsNone(self.store.path(kind, id_), (kind, id_))
            self.assertIsNone(self.store.read(kind, id_), (kind, id_))
        self.assertTrue(self.store.path("transcript", "english/Team call"))

    def test_links_leading_out_of_a_folder_are_neither_listed_searched_nor_read(self):
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        write(os.path.join(elsewhere, "secret.md"), "# Secret plans\n\nzebra crossing\n")
        write(os.path.join(elsewhere, "101500", "note.md"), "# Note\n\nzebra recording\n")
        os.symlink(os.path.join(elsewhere, "secret.md"), os.path.join(self.folder, "link.md"))  # a file
        os.symlink(elsewhere, os.path.join(self.transcripts, "linked"))  # a folder of transcripts
        os.symlink(elsewhere, os.path.join(self.recordings, "2026-10-24"))  # a day of recordings
        os.symlink(os.path.join(self.folder, "ideas.md"), os.path.join(self.folder, "alias.md"))  # stays inside
        listed = {(i["kind"], i["id"]) for i in self.store.items()}
        self.assertNotIn(("notebook", "link"), listed)
        self.assertNotIn(("transcript", "linked/secret"), listed)
        self.assertNotIn(("recording", "2026-10-24/101500"), listed)
        self.assertIn(("notebook", "alias"), listed)
        self.assertNotIn("Secret plans", {i["title"] for i in self.store.items()})
        self.assertEqual(self.store.search("zebra"), [])
        for kind, id_ in [("notebook", "link"), ("transcript", "linked/secret"), ("recording", "2026-10-24/101500")]:
            self.assertIsNone(self.store.read(kind, id_), (kind, id_))
        self.assertEqual(self.store.read("notebook", "alias")["title"], "Ideas")
        version = self.store.version()
        write(os.path.join(elsewhere, "secret.md"), "# Changed\n")
        self.assertEqual(self.store.version(), version)  # what lies outside doesn't show as a change either

    def test_a_journal_folder_that_links_elsewhere_is_not_the_notebooks(self):
        elsewhere = os.path.join(self.tmp.name, "elsewhere")
        write(os.path.join(elsewhere, "2026-10-25.md"), "# Journal 2026-10-25\n\n- 08:00 zebra\n")
        folder = os.path.join(self.tmp.name, "other notebook")
        os.makedirs(folder)
        os.symlink(elsewhere, os.path.join(folder, "journal"))
        store = Store(folder, self.recordings, self.transcripts)
        self.assertNotIn("journal", {i["kind"] for i in store.items()})
        self.assertEqual(store.search("zebra"), [])
        self.assertIsNone(store.read("journal", "2026-10-25"))

    def test_search_wants_every_word_and_marks_them_in_an_escaped_snippet(self):
        results = self.store.search("oat MILK")
        self.assertEqual([r["id"] for r in results], ["shopping-list"])
        self.assertIn("<mark>Oat</mark> <mark>milk</mark>", results[0]["snippet"])
        self.assertEqual(sorted(r["id"] for r in self.store.search("hello")), ["Team call", "english/Team call"])
        self.assertEqual(self.store.search("   "), [])
        write(os.path.join(self.folder, "odd.md"), "# Odd\n\n<b>zebra</b> crossing\n")
        (odd,) = self.store.search("zebra")
        self.assertIn("&lt;b&gt;<mark>zebra</mark>&lt;/b&gt;", odd["snippet"])

    def test_the_version_changes_with_any_note(self):
        version = self.store.version()
        self.assertEqual(self.store.version(), version)
        with open(self.shopping, "a", encoding="utf-8") as f:
            f.write("- 09:20 Bread\n")
        changed = self.store.version()
        self.assertNotEqual(changed, version)
        write(os.path.join(self.folder, "journal", "2026-10-24.md"), "# Journal 2026-10-24\n")
        self.assertNotEqual(self.store.version(), changed)

    def test_folders_that_are_not_there_hold_no_notes(self):
        store = Store(os.path.join(self.tmp.name, "none"), os.path.join(self.tmp.name, "none either"),
                      os.path.join(self.tmp.name, "nor this"))
        self.assertEqual((store.items(), store.search("x")), ([], []))


class ServerTest(Notes):
    def setUp(self):
        super().setUp()
        self.state = State(8003)
        self.app = build(self.store, self.state)
        self.client = TestClient(self.app, base_url="http://127.0.0.1:8003")

    def test_the_page_and_the_notes_come_with_a_policy_that_keeps_them_here(self):
        page = self.client.get("/")
        self.assertEqual(page.status_code, 200)
        self.assertIn("text/html", page.headers["content-type"])
        self.assertIn("default-src 'self'", page.headers["content-security-policy"])
        self.assertEqual(page.headers["cache-control"], "no-store")
        for name in ("/notes.js", "/notes.css"):
            self.assertEqual(self.client.get(name).status_code, 200, name)
        self.assertEqual(len(self.client.get("/api/notes").json()["items"]), 6)
        note = self.client.get("/api/note", params={"kind": "transcript", "id": "english/Team call"}).json()
        self.assertEqual((note["title"], note["kind"]), ("Team call", "transcript"))
        self.assertEqual(self.client.get("/api/note", params={"kind": "notebook", "id": "../x"}).status_code, 404)
        self.assertEqual(self.client.get("/api/search", params={"q": "eggs"}).json()["results"][0]["id"], "shopping-list")

    def test_a_request_from_another_web_page_is_refused(self):
        self.assertEqual(self.client.get("/api/notes", headers={"Origin": "https://example.com"}).status_code, 403)
        self.assertEqual(self.client.post("/api/stop", headers={"X-S2T": "1", "Origin": "null"}).status_code, 403)
        self.assertEqual(self.client.get("/api/notes", headers={"Origin": "http://localhost:8003"}).status_code, 200)

    def test_a_request_naming_another_host_is_refused(self):
        self.assertEqual(TestClient(self.app, base_url="http://attacker.example:8003").get("/api/notes").status_code, 403)
        self.assertEqual(TestClient(self.app).get("/").status_code, 403)  # "testserver"
        self.assertEqual(self.client.get("/api/notes", headers={"Host": "localhost:8003"}).status_code, 200)

    def test_showing_a_note_takes_the_scribes_header_and_reaches_the_pages(self):
        ideas = {"kind": "notebook", "id": "ideas"}
        self.assertEqual(self.client.post("/api/show", json=ideas).status_code, 403)
        self.assertEqual(self.client.post("/api/show", json=ideas, headers={"X-S2T": "1"}).json()["seq"], 1)
        self.assertEqual(self.client.get("/api/state").json()["show"], {"seq": 1, **ideas})
        self.assertEqual(self.client.post("/api/show", json={"kind": "notebook", "id": "nope"},
                                          headers={"X-S2T": "1"}).status_code, 404)
        self.assertEqual(self.client.post("/api/stop").status_code, 403)


class AppTest(Notes):
    def test_a_notes_address(self):
        app = NotesApp({"port": 8123, "transcripts": self.transcripts}, self.recordings)
        self.assertEqual(app.address(), "http://localhost:8123/")
        self.assertEqual(app.address("transcript", "english/Team call"), "http://localhost:8123/#/transcript/english/Team%20call")

    def test_the_transcripts_are_those_of_the_folder_set_and_without_one_there_are_none(self):
        self.assertEqual(NotesApp({"transcripts": self.transcripts}).transcripts, self.transcripts)
        self.assertEqual(set(self.store.folders()), {"notebook", "journal", "recording", "transcript"})
        store = Store(self.folder, self.recordings, NotesApp({}).transcripts)
        self.assertEqual({i["kind"] for i in store.items()}, {"notebook", "journal", "recording"})
        self.assertIsNone(store.path("transcript", "Team call"))
        self.assertIsNone(store.path("transcript", "README"))  # nor are they looked for in the folder it runs in
        self.assertEqual(set(store.folders()), {"notebook", "journal", "recording"})  # the page leaves the part out

    def test_it_answers_while_it_runs_and_stops_by_itself_when_unused(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        app = NotesApp({"port": port, "transcripts": self.transcripts}, self.recordings)
        seen = []

        async def check():  # on the server's own loop: the requests go through threads
            seen.append(await app.up())
            await app.show("notebook", "ideas")
            seen.append((await asyncio.to_thread(app.request, "GET", "/api/state"))["show"]["seq"] == 1)

        async def run():
            t0 = time.monotonic()
            await asyncio.wait_for(serve(self.store, port, stop_after=0.5, when_up=check), 10)
            return time.monotonic() - t0

        took = asyncio.run(run())
        self.assertEqual(seen, [True, True])
        self.assertLess(took, 5)
        self.assertFalse(asyncio.run(app.up()))


if __name__ == "__main__":
    unittest.main()
