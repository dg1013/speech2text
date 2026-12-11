import asyncio
import http.server
import threading
import unittest

from s2t import pages
from s2t.commands import EXAMPLE, Grammar, load
from s2t.dispatch import Dispatcher
from s2t.pages import page_name, pick
from s2t.sinks.tracker import Tracker, find_company, section, titled
from test_commands import FakeScribe, FakeSession, FakeWindows, seg

CONFIG, GRAMMAR = load(local=EXAMPLE)
JOBS = "Tracker"  # the end of its pages' titles
COMPANIES = [{"id": 1, "name": "Frostline"}, {"id": 2, "name": "Acme"}, {"id": 3, "name": "Acme Robotics"}]
APPS = {1: [{"id": 9, "title": "Research Grant", "status": "waiting", "company": {"id": 1, "name": "Frostline"}}],
        2: [{"id": 4, "title": "Travel Grant", "status": "sent", "company": {"id": 2, "name": "Acme"}},
            {"id": 5, "title": "Study Grant", "status": "waiting", "company": {"id": 2, "name": "Acme"}}],
        3: []}


class FakeJobs:
    url = "http://127.0.0.1:8802"
    app_name = JOBS
    browser = None

    def __init__(self, running=True):
        self.running, self.starting, self.started = running, False, False
        self.tasks, self.messages = [], []

    async def up(self):
        return self.running

    async def start(self, note):
        self.started = self.running = True

    async def website(self):
        return self.url

    async def companies(self):
        return COMPANIES

    async def active_companies(self, most=9):
        return [c for c in COMPANIES if APPS.get(c["id"])][:most]

    async def applications(self, company_id):
        return APPS[company_id]

    async def add_task(self, title, application_id=None, due_on=None):
        self.tasks.append((title, application_id))

    async def log_message(self, application_id, direction, channel, notes, **more):
        self.messages.append((application_id, direction, channel, notes))


class CompanyTest(unittest.TestCase):
    def test_the_longest_name_wins_and_capitals_do_not_matter(self):
        company, start, end = find_company("acme robotics: they called back", COMPANIES, at_start=True)
        self.assertEqual((company["name"], start, end), ("Acme Robotics", 0, 13))
        self.assertEqual(find_company("email the Frostline office", COMPANIES)[0]["name"], "Frostline")
        self.assertIsNone(find_company("email the office", COMPANIES)[0])
        self.assertIsNone(find_company("they said Frostline", COMPANIES, at_start=True)[0])

    def test_spaces_hyphens_suffixes_and_ampersands_do_not_matter_but_whole_words_do(self):
        companies = COMPANIES + [{"id": 4, "name": "Contoso AI, Inc."}, {"id": 5, "name": "Halvorsen & Hale"}]
        for text, name in [("email the Frost line office", "Frostline"), ("Frost-Line called", "Frostline"),
                           ("ask Contoso AI about it", "Contoso AI, Inc."), ("Halvorsen and Hale", "Halvorsen & Hale"),
                           ("Frostlines are cool", None), ("Acmes", None), ("call Contoso AI1", None)]:
            company = find_company(text, companies)[0]
            self.assertEqual(company and company["name"], name, text)
        self.assertEqual(find_company("my Frostline's office: hi", companies, at_start=True)[1:], (3, 12))

    def test_numbers_as_words_or_digits(self):
        companies = [{"id": 1, "name": "Larkspur One"}, {"id": 2, "name": "4Example Labs"}]
        for text in ("email the Larkspur1 office", "Larkspur 1", "larkspur one"):
            self.assertEqual(find_company(text, companies)[0]["id"], 1, text)
        self.assertEqual(find_company("Four Example Labs called", companies)[0]["id"], 2)


class PagesTest(unittest.TestCase):
    OPEN = [{"handle": 1, "tab": None, "process": "firefox", "title": "Dashboard · Tracker — Mozilla Firefox"},
            {"handle": 2, "tab": 0, "process": "chrome", "title": "Board · Tracker"},
            {"handle": 3, "tab": 1, "process": "chrome", "title": "Research Grant at Frostline · Tracker - Memory usage - 80 MB"}]

    def test_any_page_of_the_tracker_or_the_first_title_wanted_that_one_shows(self):
        self.assertEqual(pick(self.OPEN, JOBS)["handle"], 1)
        self.assertEqual(pick(self.OPEN, JOBS, ["Board · Tracker"])["handle"], 2)
        self.assertEqual(pick(self.OPEN, JOBS, ["Frostline · Tracker", "Research Grant at Frostline · Tracker"])["handle"], 3)
        self.assertIsNone(pick(self.OPEN, JOBS, ["Settings · Tracker"]))
        self.assertIsNone(pick(self.OPEN, JOBS, []))
        self.assertEqual(page_name(self.OPEN[0]["title"], JOBS), "Dashboard")

    def test_other_pages_that_mention_trackers_are_not_its_own(self):
        others = [{"handle": 4, "tab": None, "process": "chrome", "title": "Tracker - Google Search - Google Chrome"},
                  {"handle": 5, "tab": 2, "process": "firefox", "title": "Board · Trackers compared"}]
        self.assertIsNone(pick(others, JOBS))
        self.assertIsNone(pick(others, JOBS, ["Board · Tracker"]))

    def test_its_own_pages_by_name(self):
        for words, title in [("the board", "Board"), ("my applications page", "Applications"), ("analytics", "Analytics"),
                             ("my tasks", "Dashboard"), ("the companies", "Companies"), ("settings tab", "Settings")]:
            self.assertEqual(section(words)[0], title, words)
        for words in ("Frostline", "Frostline's application", "the board meeting notes"):
            self.assertIsNone(section(words), words)

    def test_among_other_words_the_longest_name_wins(self):
        self.assertEqual(section("show me my applications", anywhere=True), ("Applications", "/applications"))
        self.assertEqual(section("show me the companies I track", anywhere=True)[0], "Companies")
        for words in ("open the tracker", "take me to the tracker's website", "open the tracker application",
                      "start up the tracking app"):
            self.assertIsNone(section(words, anywhere=True), words)

    def test_an_application_by_its_title_the_longest_named_winning(self):
        apps = APPS[2] + [{"id": 6, "title": "Grant", "status": "sent", "company": {"id": 2, "name": "Acme"}}]
        self.assertEqual([a["id"] for a in titled("the study grant application", apps)], [5])
        self.assertEqual([a["id"] for a in titled("their grant form", apps)], [6])
        self.assertEqual(titled("their application", apps), [])


class LocalOnlyTest(unittest.TestCase):
    def test_a_tracker_on_another_computer_is_refused(self):
        with self.assertRaises(ValueError):
            asyncio.run(Tracker({"url": "http://192.0.2.20:8000"}).up())
        self.assertFalse(asyncio.run(Tracker({"url": "http://localhost:9"}).up()))  # here, but not running

    def test_pages_open_at_the_first_address_that_answers_on_this_computer(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(200)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        site = f"http://localhost:{server.server_port}"
        try:
            jobs = Tracker({"url": "http://127.0.0.1:9", "website": ["http://127.0.0.1:9", "http://192.0.2.20:8000",
                                                                          site + "/"]})
            self.assertEqual(asyncio.run(jobs.website()), site)
            alone = Tracker({"url": "http://127.0.0.1:9", "website": "http://localhost:9"})
            self.assertEqual(asyncio.run(alone.website()), "http://127.0.0.1:9")  # none answers: the tracker's own
        finally:
            server.shutdown()
            server.server_close()


class JobFlow(unittest.TestCase):
    """The dispatcher with a fake tracker and a fake Windows, and lines said to it."""

    def setUp(self):
        self.scribe = FakeScribe()
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = self.windows = FakeWindows()
        self.d.jobs = self.jobs = FakeJobs()
        self.session = FakeSession()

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


class JobDispatchTest(JobFlow):
    def test_a_task_linked_to_the_company_named(self):
        self.run_with_worker([lambda: self.say(5, " Computer, tracker task: send Frostline the contract.")])
        self.assertEqual(self.jobs.tasks, [("Send Frostline the contract", 9)])

    def test_a_task_spells_the_company_as_the_tracker_does(self):
        self.run_with_worker([lambda: self.say(5, " Computer, tracker task: call frost line back.")])
        self.assertEqual(self.jobs.tasks, [("Call Frostline back", 9)])

    def test_a_task_without_a_company_stands_alone(self):
        self.run_with_worker([lambda: self.say(5, " Computer, tracker task: renew the licence.")])
        self.assertEqual(self.jobs.tasks, [("Renew the licence", None)])

    def test_a_message_asks_which_application_and_takes_a_spoken_number(self):
        self.run_with_worker([lambda: self.say(5, " Computer, log call from Acme's office: they want a second meeting."),
                              lambda: self.say(9, " Computer, two.")])
        self.assertEqual(self.jobs.messages, [(5, "inbound", "phone", "Office: they want a second meeting")])
        self.assertTrue(any("Which one?" in n for n in self.scribe.notes))

    def test_the_message_runs_on_past_a_full_stop_to_the_pause(self):
        self.run_with_worker([lambda: self.say(5, " Computer, log email to Frostline. I sent the slides. Thanks.")])
        self.assertEqual(self.jobs.messages, [(9, "outbound", "email", "I sent the slides. Thanks")])

    def test_a_message_that_cannot_be_logged_goes_to_the_clipboard(self):
        self.run_with_worker([lambda: self.say(5, " Computer, log text with Acme Robotics: running late.")])
        self.assertEqual((self.jobs.messages, self.windows.copied), ([], ["Acme Robotics: running late"]))
        self.assertTrue(any("no open application" in n for n in self.scribe.notes))

    def test_a_choice_takes_the_ways_whisper_writes_an_answer(self):
        for t, (answer, picked) in enumerate([(" Computer? 1.", 4), (" Computer. Option 2.", 5),
                                              (" Computer. The first one.", 4), (" Computer. Second.", 5),
                                              (" Computer. Pick 1", 4)]):
            self.jobs.messages = []
            self.run_with_worker([lambda: self.say(10 * t, " Computer, log call from Acme."),
                                  lambda: self.say(10 * t + 4, answer)])
            self.assertEqual([m[0] for m in self.jobs.messages], [picked], answer)


TITLES = {"/": "Dashboard", "/board": "Board", "/applications/9": "Research Grant at Frostline",
          "/applications/5": "Study Grant at Acme", "/companies/2": "Acme"}  # address -> the title of its page


def page(handle, title, tab=None, process="firefox", rank=0, active=True):
    """A page as Windows.pages() gives it: a window (tab None), or a tab of the window `handle`; rank: that window's
    place front to back; active: whether its window shows it."""
    return {"handle": handle, "tab": tab, "process": process, "rank": rank, "active": active, "title": title}


class FakeBrowser(FakeWindows):
    """Windows with browser pages open: `open`, windows (tab None) and tabs; a page browsed to then shows as the title
    of a window of its own, in front. `scans` says what was looked through: the windows, their titles, the tabs."""

    def __init__(self, pages=(), front=True):
        super().__init__()
        self.open, self.front = list(pages), front
        self.shown, self.browsed, self.scans = [], [], []

    async def browser_windows(self):
        self.scans.append("windows")
        return sorted((p for p in self.open if p["tab"] is None), key=lambda p: p["rank"])

    async def pages(self, part, tabs=False):
        self.scans.append("tabs" if tabs else "titles")
        return [p for p in self.open if (tabs or p["tab"] is None) and part in p["title"]]

    async def show(self, page):
        self.shown.append(page["title"])
        return self.front

    async def browse(self, url, program=None):
        self.browsed.append(url)
        title = TITLES[url[len(FakeJobs.url):]] + " · Tracker — Mozilla Firefox"
        self.open.insert(0, page(99, title, rank=-1))


class JobOpenTest(JobFlow):
    def setUp(self):
        super().setUp()
        self.poll, pages.POLL = pages.POLL, 0.01

    def tearDown(self):
        pages.POLL = self.poll

    def browser(self, *pages, front=True):
        self.d.windows = self.windows = FakeBrowser(pages, front)
        return self.windows

    def test_a_page_already_open_comes_to_the_front_with_its_tab_chosen(self):
        browser = self.browser(page(1, "Board · Tracker", tab=3, active=False))
        self.run_with_worker([lambda: self.say(5, " Computer, open the tracker.")])
        self.assertEqual((browser.shown, browser.browsed, browser.scans), (["Board · Tracker"], [], ["windows", "tabs"]))
        self.assertTrue(any('"Board" was open in Firefox and is in front now' in n for n in self.scribe.notes))

    def test_with_none_open_it_opens_in_the_browser_and_comes_forward(self):
        browser = self.browser()
        self.run_with_worker([lambda: self.say(5, " Computer, switch to the tracker.")])
        self.assertEqual(browser.browsed, ["http://127.0.0.1:8802/"])
        self.assertEqual(browser.shown, ["Dashboard · Tracker — Mozilla Firefox"])
        self.assertTrue(any('"Dashboard" opened in Firefox and is in front now' in n for n in self.scribe.notes))

    def test_one_of_its_own_pages_opens_unless_a_tab_shows_it_already(self):
        browser = self.browser(page(1, "Dashboard · Tracker — Mozilla Firefox"))
        self.run_with_worker([lambda: self.say(5, " Computer, show me the board in the tracker.")])
        self.assertEqual((browser.browsed, browser.shown), (["http://127.0.0.1:8802/board"],
                                                            ["Board · Tracker — Mozilla Firefox"]))
        browser = self.browser(page(2, "Board · Tracker", tab=0, process="chrome"))
        self.run_with_worker([lambda: self.say(15, " Computer, open the tracker board.")])
        self.assertEqual((browser.browsed, browser.shown), ([], ["Board · Tracker"]))

    def test_a_company_opens_its_application(self):
        browser = self.browser()
        self.run_with_worker([lambda: self.say(5, " Computer, open Frostline in the tracker.")])
        self.assertEqual(browser.browsed, ["http://127.0.0.1:8802/applications/9"])

    def test_a_company_with_several_asks_which_or_opens_its_own_page(self):
        browser = self.browser()
        self.run_with_worker([lambda: self.say(5, " Computer, open Acme in the tracker."),
                              lambda: self.say(9, " Computer, two."),
                              lambda: self.say(15, " Computer, open the tracker for Acme."),
                              lambda: self.say(19, " Computer, three.")])
        self.assertEqual(browser.browsed, ["http://127.0.0.1:8802/applications/5", "http://127.0.0.1:8802/companies/2"])
        self.assertTrue(any("3. Acme's page, with them all" in n for n in self.scribe.notes))

    def test_the_application_its_title_names_opens_without_asking(self):
        browser = self.browser()
        self.run_with_worker([lambda: self.say(5, " Computer, open the Acme study grant application in the tracker.")])
        self.assertEqual(browser.browsed, ["http://127.0.0.1:8802/applications/5"])
        self.assertFalse(any("Which one?" in n for n in self.scribe.notes))

    def test_a_tracker_that_is_not_running_starts_without_asking(self):
        self.jobs.running = False
        browser = self.browser()

        async def no_questions(question, timeout=60):
            raise AssertionError(question)
        self.d.ask = no_questions
        self.run_with_worker([lambda: self.say(5, " Computer, open the tracker.")])
        self.assertTrue(self.jobs.started)
        self.assertEqual(browser.browsed, ["http://127.0.0.1:8802/"])

    def test_a_page_windows_keeps_behind_is_said_to_flash(self):
        self.browser(page(1, "Board · Tracker - Google Chrome", process="chrome"), front=False)
        self.run_with_worker([lambda: self.say(5, " Computer, open the tracker.")])
        self.assertTrue(any('"Board" was open in Chrome, but Windows kept it behind' in n for n in self.scribe.notes))

    def test_the_browser_used_last_wins_over_a_stray_window_of_another(self):
        # in front a Chrome window without the tracker; behind it a Firefox window holding only the tracker's
        # dashboard; far behind, a Chrome window with the tracker among many tabs, and a minimized Firefox window
        browser = self.browser(page(1, "Weather - Google Chrome", process="chrome", rank=1),
                               page(2, "Dashboard · Tracker — Mozilla Firefox", rank=3),
                               page(2, "Dashboard · Tracker", tab=0, rank=3),
                               page(3, "Applications · Tracker", tab=1, process="chrome", rank=8, active=False),
                               page(4, "Board · Tracker", tab=2, rank=9, active=False))
        self.run_with_worker([lambda: self.say(5, " Computer, open the tracker.")])
        self.assertEqual((browser.shown, browser.browsed), (["Applications · Tracker"], []))

    def test_in_the_browser_used_last_its_window_used_last_and_the_tab_it_shows(self):
        browser = self.browser(page(1, "Search · Mozilla Firefox", rank=0),
                               page(2, "Applications · Tracker", tab=0, process="chrome", rank=2, active=False),
                               page(3, "Board · Tracker", tab=1, rank=7, active=False),
                               page(4, "Companies · Tracker", tab=2, rank=5, active=False),
                               page(4, "Dashboard · Tracker", tab=3, rank=5))
        self.run_with_worker([lambda: self.say(5, " Computer, open the tracker.")])
        self.assertEqual(browser.shown, ["Dashboard · Tracker"])  # Firefox's window used last, its tab on show

    def test_the_browser_window_in_front_showing_it_is_taken_without_looking_through_the_tabs(self):
        browser = self.browser(page(2, "Dashboard · Tracker — Mozilla Firefox", rank=0),
                               page(1, "Applications · Tracker", tab=0, process="chrome", rank=4, active=False))
        self.run_with_worker([lambda: self.say(5, " Computer, open the tracker.")])
        self.assertEqual((browser.shown, browser.scans), (["Dashboard · Tracker — Mozilla Firefox"], ["windows"]))

    def test_a_command_matched_by_meaning_runs_once_though_its_line_comes_again_reworded(self):
        # read as the line settles ("... the progress tracker you") and again, reworded, as it turns final: runs once
        class Meaning:  # stands in for s2t.intents: "the progress tracker" means opening the tracker
            ready = True
            intents = {"tracker/open": {"rule": {"do": "tracker", "action": "open", "wait": False},
                                           "label": "open the tracker", "argument": {"whole": True}}}

            def match(self, phrase, bare=False):
                return ("tracker/open", 0.8, "run") if "progress tracker" in phrase.lower() else None

            def argument_of(self, phrase, name):
                return phrase

        browser = self.browser(page(1, "Dashboard · Tracker — Mozilla Firefox"))
        self.d.grammar = Grammar(CONFIG["wake_word"], CONFIG["commands"], Meaning())
        self.run_with_worker([lambda: self.say(5, " computer fire up the progress tracker you"),
                              lambda: self.d.final(seg(5, " Computer, fire up the progress tracker."), self.session)])
        self.assertEqual(browser.shown, ["Dashboard · Tracker — Mozilla Firefox"])

    def test_words_naming_no_page_or_company_say_so_and_open_it_as_it_is(self):
        browser = self.browser()
        self.run_with_worker([lambda: self.say(5, " Computer, open the tracker for Fabrikam Corp.")])
        self.assertEqual(browser.browsed, ["http://127.0.0.1:8802/"])
        self.assertTrue(any('called "Fabrikam Corp"' in n for n in self.scribe.notes))

    def test_a_phrase_matched_by_meaning_is_searched_for_a_page(self):
        browser = self.browser()

        class Meaning:  # stands in for the matcher by meaning: the whole phrase is the argument
            rule = {"do": "tracker", "action": "open", "wait": False, "intent": "tracker/open"}
        cmd = type("C", (), {"do": "tracker", "rule": Meaning.rule, "args": {"text": "can I see my applications"},
                             "phrase": "can I see my applications"})()
        self.run_with_worker([lambda: self.d._put(("command", cmd, {"text": ""}, seg(5, ""), self.session))])
        self.assertEqual(browser.browsed, ["http://127.0.0.1:8802/applications"])


if __name__ == "__main__":
    unittest.main()
