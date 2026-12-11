import asyncio
import collections
import contextlib
import http.server
import io
import os
import tempfile
import threading
import unittest
from unittest import mock

from s2t import usage
from s2t.commands import EXAMPLE, Grammar, load
from s2t.sinks.tracker import Tracker
from test_commands import FakeIntents, seg
from test_tracker import FakeJobs, JobFlow

CONFIG, GRAMMAR = load(local=EXAMPLE)
RULES = Grammar(CONFIG["wake_word"], CONFIG["commands"])  # by rule alone, whatever the model


def what(missed):
    return [(why, c.do + (f" {c.rule['action']}" if c.rule.get("action") else "") if c else None)
            for why, c, _ in missed]


class Scratch(unittest.TestCase):
    """A usage log of the test's own, in a scratch folder."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.TemporaryDirectory()
        self.path = usage.start(os.path.join(self.dir.name, "usage.jsonl"))

    def tearDown(self):
        usage.stop()
        self.dir.cleanup()
        super().tearDown()

    def raw(self):
        with open(self.path, encoding="utf-8") as f:
            return f.read()

    def events(self, event=None):
        return [e for e in usage.load(self.path) if event is None or e["event"] == event]


class RecordTest(Scratch):
    def test_a_line_keeps_labels_numbers_and_ids_and_nothing_else(self):
        usage.record("command", do="clipboard", outcome="done", seconds=0.2, text="the words said", phrase="copy that")
        (line,) = self.events()
        self.assertEqual({k: v for k, v in line.items() if k != "t"},
                         {"event": "command", "do": "clipboard", "outcome": "done", "seconds": 0.2})
        self.assertNotIn("words said", self.raw())

    def test_no_log_is_kept_until_started_or_when_turned_off(self):
        usage.stop()
        usage.record("command", do="clipboard")
        self.assertFalse(os.path.exists(self.path))
        with mock.patch.dict(os.environ, {"S2T_USAGE": "off"}):
            self.assertIsNone(usage.start())
        self.assertIsNone(usage.log_path)


class MissedTest(unittest.TestCase):
    def test_a_command_with_more_speech_after_it_on_its_line(self):
        self.assertEqual(what(RULES.missed(" Computer, copy that. And then the meeting went on.")),
                         [("mid_line", "clipboard")])

    def test_a_wake_word_ending_a_sentence_it_did_not_start(self):
        self.assertEqual(what(RULES.missed(" Thanks computer. Log a call with Acme. They want a second meeting.")),
                         [("wake_mid_sentence", "tracker message")])

    def test_a_phrase_too_long_to_wait_for(self):
        line = " Computer, I want you to go and find out what happened with the thing we talked about yesterday afternoon."
        self.assertEqual(what(RULES.missed(line)), [("too_long", None)])

    def test_speech_and_commands_that_run_are_not_missed(self):
        for line in (" I fixed my computer. It works now.", " Computer, copy that.", " The computer.",
                     " Okay computer. Computer, copy that.",
                     " Okay computer. Log a call with Acme.",  # "okay" or "hey" before it: it opens the sentence
                     " Computer, tracker task: send the team a note about the picnic date and ask which salads "
                     "they still need from me please."):
            self.assertEqual(RULES.missed(line), [], line)


class MadeJobs(FakeJobs):
    """The fake tracker, answering with the records made, as the real one does."""

    async def add_task(self, title, application_id=None, due_on=None):
        await super().add_task(title, application_id, due_on)
        return {"id": 500 + len(self.tasks), "title": title}

    async def log_message(self, application_id, direction, channel, notes, **more):
        await super().log_message(application_id, direction, channel, notes, **more)
        return {"id": 700 + len(self.messages), "notes": notes}


class DispatchTest(JobFlow, Scratch):
    def setUp(self):
        JobFlow.setUp(self)  # which doesn't hand on to the next setUp
        Scratch.setUp(self)
        self.d.jobs = self.jobs = MadeJobs()

    def counted(self):
        return [(usage.name(e), e.get("via"), e.get("outcome", "done")) for e in self.events("command")]

    def test_a_command_is_counted_with_how_it_ended_and_what_it_made(self):
        self.run_with_worker([lambda: self.say(5, " Computer, tracker task: send Frostline the contract.")])
        self.assertEqual(self.counted(), [("tracker task", "rule", "done")])
        (made,) = self.events("made")
        self.assertEqual((made["kind"], made["id"], made["application"]), ("task", 501, 9))
        self.assertNotIn("contract", self.raw())
        self.assertNotIn("Frostline", self.raw())

    def test_a_message_that_went_to_the_clipboard_is_a_fallback(self):
        self.run_with_worker([lambda: self.say(5, " Computer, log text with Acme Robotics: running late.")])
        self.assertEqual(self.counted(), [("tracker message", "rule", "fallback")])
        self.assertEqual(self.events("made"), [])

    def test_a_failed_command_is_counted_by_its_error_s_type_only(self):
        async def broken(text):
            raise RuntimeError("the focused window said no to: hello there")
        self.windows.type = broken
        self.run_with_worker([lambda: self.say(5, " Computer, type hello there.")])
        (e,) = self.events("command")
        self.assertEqual((e["do"], e["outcome"], e["error"]), ("type", "failed", "RuntimeError"))
        self.assertNotIn("hello", self.raw())

    def test_a_switch_is_counted_at_once(self):
        self.say(5, " Computer, new paragraph.")
        self.assertEqual(self.counted(), [("paragraph", "rule", "done")])

    def test_what_is_heard_but_not_run_is_counted_without_its_words(self):
        self.d.final(seg(20, " Thanks computer. Log a call with Frostline."), self.session)
        self.d.final(seg(30, " Stop recording."), self.session)
        self.d.final(seg(40, " Computer, frobnicate the widget."), self.session)
        self.d.release(self.session)
        self.assertEqual([(e["why"], usage.name(e)) for e in self.events("dropped")],
                         [("wake_mid_sentence", "tracker message")])
        self.assertEqual([usage.name(e) for e in self.events("unwoken")], ["stop"])
        self.assertEqual(len(self.events("unknown")), 1)
        for word in ("Frostline", "frobnicate", "widget"):
            self.assertNotIn(word, self.raw())

    def test_a_line_seen_again_is_counted_once(self):
        for _ in range(2):  # final, then sent again after a reconnect
            self.d.final(seg(20, " Thanks computer. Log a call with Frostline."), self.session)
        self.assertEqual(len(self.events("dropped")), 1)

    def test_did_you_mean_counts_the_answer_and_not_a_run(self):
        self.d.grammar = Grammar(CONFIG["wake_word"], CONFIG["commands"], FakeIntents())

        async def no(question, timeout=60):
            return False
        self.d.ask = no
        self.run_with_worker([lambda: self.say(5, " Computer, tidy up what's on the clipboard.")])
        (asked,) = self.events("asked")
        self.assertEqual((usage.name(asked), asked["intent"], asked["score"], asked["answer"]),
                         ("vim clipboard", "vim/clipboard", 0.69, "no"))
        self.assertEqual(self.events("command"), [])


class FakeTracker:
    """What the tracker holds now, for what voice made in it."""

    def __init__(self, running=True):
        self.running = running

    async def up(self):
        return self.running

    async def tasks(self):
        return [{"id": 1, "done_at": None}, {"id": 2, "done_at": "2026-10-27T10:00:00Z"}]

    async def communications(self, application_id):
        return [{"id": 7}] if application_id == 9 else []


MADE = [{"event": "made", "kind": "task", "id": 1}, {"event": "made", "kind": "task", "id": 2},
        {"event": "made", "kind": "task", "id": 3}, {"event": "made", "kind": "message", "id": 7, "application": 9},
        {"event": "made", "kind": "message", "id": 8, "application": 9},
        {"event": "made", "kind": "note", "id": 3}]  # a kind of record of your own commands: theirs to say


class ReportTest(Scratch):
    def test_what_became_of_what_voice_made(self):
        fates = asyncio.run(usage.fates_of(MADE, FakeTracker()))
        self.assertEqual(fates, {"task": collections.Counter(open=1, done=1, deleted=1),
                                 "message": collections.Counter(kept=1, deleted=1)})
        self.assertIsNone(asyncio.run(usage.fates_of(MADE, FakeTracker(running=False))))

    def test_the_report_counts_commands_what_was_not_run_and_what_was_made(self):
        for outcome in ("done", "done", "fallback"):
            usage.record("command", do="tracker", action="task", via="rule", outcome=outcome)
        usage.record("command", do="tracker", action="open", via="meaning", score=0.74)
        usage.record("unknown", near="tracker/task", score=0.58)
        usage.record("dropped", why="too_long", near="tracker/message", score=0.66)
        usage.record("asked", do="vim", action="clipboard", intent="vim/clipboard", answer="yes")
        usage.record("made", kind="task", id=1)
        usage.record("made", kind="task", id=2)
        out = io.StringIO()
        usage.report(self.events(), {"task": collections.Counter(open=1, done=1)}, out=out, where=self.path)
        text = out.getvalue()
        self.assertRegex(text, r"tracker task +3  \d{4}-\d\d-\d\d  done 2, fallback 1")
        self.assertRegex(text, r"tracker open +1  .* done 1 \(by meaning 1\)")
        self.assertRegex(text, r"no command matched +1  nearest by meaning: tracker/task 1")
        self.assertRegex(text, r"dropped: too long to wait for +1  nearest by meaning tracker/message 1")
        self.assertRegex(text, r'"Did you mean \.\.\.\?" +1  yes 1')
        self.assertRegex(text, r"task +2  open 1, done 1")

    def test_without_the_tracker_the_report_says_where_its_fates_come_from(self):
        usage.record("made", kind="message", id=7, application=9)
        out = io.StringIO()
        usage.report(self.events(), None, out=out, where=self.path)
        self.assertIn("shows while the tracker is running", out.getvalue())

    def test_an_empty_log_says_so(self):
        out = io.StringIO()
        usage.report([], out=out, where=self.path)
        self.assertIn("nothing in", out.getvalue())

    def test_the_command_line_reads_the_log_named(self):
        usage.record("command", do="clipboard", outcome="done")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            usage.main(["--file", self.path, "--no-tracker", "--days", "1"])
        self.assertIn("clipboard", out.getvalue())


class TrackerRequestsTest(unittest.TestCase):
    def test_the_scribe_s_requests_say_so_and_a_missing_record_is_none(self):
        seen = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append((self.path, self.headers.get("X-S2T")))
                missing = self.path.startswith("/api/v1/applications/")
                body = b'{"detail": "Not found"}' if missing else b"[]"
                self.send_response(404 if missing else 200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            jobs = Tracker({"url": f"http://127.0.0.1:{server.server_port}"})
            self.assertEqual(asyncio.run(jobs.tasks()), [])
            self.assertEqual(asyncio.run(jobs.communications(4)), [])  # the application is gone
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(seen, [("/api/v1/tasks", "1"), ("/api/v1/applications/4/communications", "1")])


if __name__ == "__main__":
    unittest.main()
