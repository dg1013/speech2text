"""vimBot's model as the last resort for words no command took (s2t/guess.py, Dispatcher._guess): what it is asked,
the request as vLLM takes it (against a stand-in server: no real model is ever asked), and the dialogue after its
pick: asked about, run only on a yes, the words saved only on a second yes, or as another command named after a no.
Its own copy of the matcher by meaning, so the grammar the other tests share stays the rules alone; what it learns
goes to a file of its own."""
import asyncio
import contextlib
import io
import json
import os
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from s2t.commands import EXAMPLE, load
from s2t.dispatch import Dispatcher
from s2t.guess import NOT_GUESSED, Guess, describe, main, offered, prompt, read, schema, write
from test_commands import FakeScribe, FakeSession, FakeWindows, seg
from test_intents import HAVE_MODEL

if not HAVE_MODEL:  # every test here reads with the matcher by meaning
    raise unittest.SkipTest("sentence-transformers isn't installed")

CONFIG, GRAMMAR = load(local=EXAMPLE)
TMP = tempfile.mkdtemp()
GRAMMAR.intents.local = os.path.join(TMP, "intents.local.yaml")
GRAMMAR.intents.load()
INTENTS = GRAMMAR.intents


class PromptTest(unittest.TestCase):
    def test_the_nearest_commands_come_first_with_examples_and_every_command_follows(self):
        commands = offered(INTENTS, "hang on to that for pasting")
        names = [c[0] for c in commands]
        self.assertEqual(sorted(names), sorted(n for n in INTENTS.intents if n not in NOT_GUESSED))
        self.assertTrue(all(c[3] for c in commands[:8]) and not any(c[3] for c in commands[8:]))
        text = prompt("hang on to that for pasting", commands)
        self.assertIn('"hang on to that for pasting"', text)
        self.assertIn("windows/copy_last: copy that (put the words said just before the command on the Windows "
                      "clipboard", text)  # its about:
        self.assertNotIn("scribe/learn", text)
        self.assertLess(len(text), 6500)  # about 1,600 tokens: with the system message and the answer, under 2,048

    def test_the_answer_can_only_be_a_command_offered_or_none(self):
        self.assertEqual(schema(["windows/copy_last"])["properties"]["command"]["enum"], ["windows/copy_last", "none"])


class StandIn(BaseHTTPRequestHandler):
    """vLLM's OpenAI-like endpoints, answering what the test sets in `answer`."""
    answer, bodies = '{"command": "windows/copy_last"}', []

    def do_GET(self):
        self._send({"data": [{"id": "qwen3.5-4b"}]})

    def do_POST(self):
        StandIn.bodies.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
        self._send({"choices": [{"message": {"content": StandIn.answer}}]})

    def _send(self, data):
        body = json.dumps(data).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class RequestTest(unittest.TestCase):
    def setUp(self):
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)  # cleanups run last first: shut down, then close
        self.addCleanup(self.server.shutdown)
        self.guess = Guess({}, f"http://127.0.0.1:{self.server.server_port}")
        StandIn.bodies.clear()

    def test_the_request_is_held_to_the_commands_and_the_answer_read(self):
        StandIn.answer = '{"command": "windows/copy_last"}'
        got = asyncio.run(self.guess.pick("hang on to that for pasting", INTENTS))
        self.assertEqual((got["name"], got["model"], got["answer"]),
                         ("windows/copy_last", "qwen3.5-4b", StandIn.answer))
        self.assertEqual(len(got["nearest"]), 8)  # those given with examples, with their scores, for the trace
        self.assertIn('"hang on to that for pasting"', got["prompt"])
        body = StandIn.bodies[-1]
        self.assertEqual(body["model"], "qwen3.5-4b")  # the name the server gave
        self.assertEqual(body["temperature"], 0)
        self.assertEqual(body["chat_template_kwargs"], {"enable_thinking": False})
        enum = body["structured_outputs"]["json"]["properties"]["command"]["enum"]
        self.assertIn("windows/copy_last", enum)
        self.assertEqual(enum[-1], "none")
        self.assertIn('"hang on to that for pasting"', body["messages"][1]["content"])

    def test_none_or_a_command_not_offered_is_no_pick_and_nonsense_an_error(self):
        for answer in ('{"command": "none"}', '{"command": "scribe/learn"}'):
            StandIn.answer = answer
            self.assertIsNone(asyncio.run(self.guess.pick("hello there", INTENTS))["name"], answer)
        StandIn.answer = "not json"
        with self.assertRaises(RuntimeError):
            asyncio.run(self.guess.pick("hello there", INTENTS))

    def test_off_keeps_the_model_out(self):
        self.assertFalse(Guess({"enabled": False}, "http://127.0.0.1:1").on)
        self.assertEqual(CONFIG["guess"], {"enabled": True})  # actions.yaml's key reads as a string, not as YAML's off
        self.assertFalse(Guess({}, "http://127.0.0.1:1").on)  # the tests' S2T_GUESS=off (tests/test_commands.py)


class FakeGuess:
    on = True

    def __init__(self, name, trace):
        self.name, self.trace, self.asked = name, trace, []

    async def pick(self, phrase, intents):
        self.asked.append(phrase)
        return {"name": self.name, "seconds": 0.4, "model": "stand-in", "offered": 61,
                "nearest": [["windows/type", 0.5]], "prompt": f'... "{phrase}" ...',
                "answer": json.dumps({"command": self.name or "none"})}


class FailingWindows(FakeWindows):
    async def copy(self, text):
        raise RuntimeError("powershell.exe is missing")


class GuessDialogueTest(unittest.TestCase):
    """vimBot's model is asked about "hang on to that for pasting": its right pick is "computer, copy that", which
    copies the line said before it; its wrong one "computer, list my notes"."""

    def setUp(self):
        self.scribe = FakeScribe()
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = self.windows = FakeWindows()
        self.session = FakeSession()
        self.trace = os.path.join(tempfile.mkdtemp(), "guesses.jsonl")
        INTENTS.learned.clear()
        self.addCleanup(INTENTS.learned.clear)
        self.up = True

        async def model_up():
            return self.up
        self.d.vim.model_up = model_up
        self.starts = []

        async def start_model(note):
            self.starts.append(True)
        self.d.vim.start_model = start_model

    def answers(self, *given):
        """The answers to the scribe's questions, in turn; each question goes into the notes too, where it is asked.
        A function given is what is said instead of an answer, while the question waits: no answer comes."""
        self.questions, queue = [], list(given)

        async def ask(question, timeout=60):
            self.questions.append(question)
            self.scribe.notes.append("? " + question)
            answer = queue.pop(0) if queue else None
            return answer() if callable(answer) else answer
        self.d.ask = ask

    def say(self, at, line):
        """A line said to the scribe, as the server gives it; said instead of an answer, it leaves none."""
        def said():
            self.d.final(seg(at, line), self.session)
        return said

    def guess(self, name, said=" Computer, hang on to that for pasting."):
        self.d.guess = FakeGuess(name, self.trace)
        line = seg(10, said)
        self.d._last_unknown = said
        self.d._reading = (line, self.session)  # the line read, as final() leaves it: something was said before it
        asyncio.run(self.d._guess(said, [["windows/type", 0.5]], line, self.session, self.d._commanded,
                                  self.session.segments[-1]))
        return "\n".join(self.scribe.notes)

    def traced(self):
        return read(self.trace)

    def listed(self):
        """Whether "computer, list my notes" ran: its note names the notebook's folder."""
        return any(n.startswith(("notes in ", "no notes yet in ")) for n in self.scribe.notes)

    def order(self, *parts):
        """The notes (and questions) holding each part, in the order given."""
        places = [next(i for i, n in enumerate(self.scribe.notes) if part in n) for part in parts]
        self.assertEqual(places, sorted(places), parts)

    def test_a_pick_is_said_asked_about_run_then_offered_for_saving(self):
        self.answers(True, True)
        self.guess("windows/copy_last")
        self.assertEqual(self.questions[0], 'Run "computer, copy that" for "hang on to that for pasting"? (vimBot\'s '
                                            "model's pick)")
        self.assertTrue(self.questions[1].startswith('Save "hang on to that for pasting" as a way to say "computer, '
                                                     'copy that"? Then next time those words run it without a '
                                                     "question, and without vimBot's model"))
        self.order('no command matched "hang on to that for pasting"', 'picked "computer, copy that"',
                   "nothing runs without your yes", "? Run ", 'running "computer, copy that", since you said yes',
                   "copied 23 characters", "? Save ", "learned ", "traced in ")
        self.assertEqual(self.windows.copied, ["The first thing I said."])  # the line said before it
        self.assertEqual(INTENTS.learned, {"windows/copy_last": ["hang on to that for pasting"]})
        self.assertEqual(self.d.guess.asked, ["hang on to that for pasting"])  # the words, without "computer"
        [entry] = self.traced()
        self.assertEqual({k: entry[k] for k in ("words", "asked", "model", "pick", "label", "run", "ran", "outcome",
                                                "save", "saved")},
                         {"words": "hang on to that for pasting", "asked": True, "model": "stand-in",
                          "pick": "windows/copy_last", "label": "copy that", "run": "yes",
                          "ran": True, "outcome": "done", "save": "yes", "saved": True})
        self.assertEqual((entry["session"], entry["at"]), (FakeSession.name, 10.0))
        self.assertIn("prompt", entry)
        self.assertIn("answer", entry)

    def test_a_pick_can_run_without_being_saved(self):
        self.answers(True, False)
        notes = self.guess("windows/copy_last")
        self.assertIn("copied 23 characters", notes)
        self.assertIn('"hang on to that for pasting" not saved', notes)
        self.assertEqual(INTENTS.learned, {})
        self.assertEqual((self.traced()[0]["save"], self.traced()[0].get("saved")), ("no", None))

    def test_a_no_runs_nothing_and_the_words_can_be_saved_as_another_command(self):
        self.answers(False)
        notes = self.guess("notebook/list")
        self.assertFalse(self.listed())  # nothing ran
        self.assertEqual(self.questions, [self.questions[0]])  # and nothing more was asked
        self.assertIn('not run: you said no. If you meant another command, say "computer, I meant <the command>" '
                      'and "hang on to that for pasting" is saved', notes)
        self.assertNotIn("ran", self.traced()[0])
        self.assertEqual(self.traced()[0]["run"], "no")
        # an example of the command named: found for sure
        self.say(20, " Computer, I meant: copy the last thing I said.")()
        self.assertEqual(INTENTS.learned, {"windows/copy_last": ["hang on to that for pasting"]})
        self.assertEqual(self.session.segments[-1]["text"], " The first thing I said.")  # the words weren't added twice
        [entry] = self.traced()  # the correction, a line of its own written after the entry, is read back into it
        [c] = entry["corrected"]
        self.assertEqual((c["said"], c["named"], c["intent"], c["saved"]),
                         ("I meant: copy the last thing I said", "copy the last thing I said", "windows/copy_last",
                          True))
        self.assertIn('then "computer, I meant: copy the last thing I said": saved as windows/copy_last "copy that"',
                      describe(entry))
        self.order('learned "hang on to that for pasting"', "with what vimBot's model was asked")
        self.d._learn("copy the last thing I said")  # once taught, the words wait no more: nothing more to trace
        self.assertEqual(len(self.traced()[0]["corrected"]), 1)

    def test_no_i_meant_said_instead_of_an_answer_runs_nothing_and_is_traced_with_the_pick(self):
        self.answers(self.say(12, " Computer, no, I meant copy the last thing I said."))
        notes = self.guess("notebook/list")
        self.assertFalse(self.listed())  # nothing ran
        self.assertEqual(INTENTS.learned, {"windows/copy_last": ["hang on to that for pasting"]})
        self.order("? Run ", 'learned "hang on to that for pasting"', "not run: a command came after it", "traced in ")
        self.assertNotIn("If you meant another command", notes)  # saved already
        [entry] = self.traced()
        self.assertEqual((entry["pick"], entry["run"]), ("notebook/list", "superseded"))
        self.assertEqual([(c["intent"], c["saved"]) for c in entry["corrected"]], [("windows/copy_last", True)])
        self.assertIn('then "computer, no, I meant copy the last thing I said', describe(entry))

    def test_i_meant_said_instead_of_saving_is_traced_and_not_called_not_saved(self):
        self.answers(True, self.say(14, " Computer, I meant copy the last thing I said."))
        notes = self.guess("windows/copy_last")
        self.assertIn("copied 23 characters", notes)  # it ran on the yes
        self.assertNotIn("not saved", notes)  # the correction said what it saved
        [entry] = self.traced()
        self.assertEqual((entry["run"], entry["save"]), ("yes", "superseded"))
        self.assertEqual([(c["intent"], c["saved"]) for c in entry["corrected"]], [("windows/copy_last", True)])

    def test_a_correction_naming_no_command_is_traced_and_the_words_still_wait(self):
        self.answers(False)
        self.guess("notebook/list")
        self.say(20, " Computer, I meant flibber the wobble.")()
        self.assertTrue(any('no command is called "flibber the wobble' in n for n in self.scribe.notes))
        self.assertEqual(INTENTS.learned, {})
        self.assertEqual([c["intent"] for c in self.traced()[0]["corrected"]], [None])
        self.assertEqual(self.d._last_unknown, "hang on to that for pasting")  # to be named again

    def test_a_run_that_fails_is_said_and_traced_and_not_offered_for_saving(self):
        self.d.windows = FailingWindows()
        self.answers(True)
        notes = self.guess("windows/copy_last")
        self.assertIn("powershell.exe is missing", notes)
        self.assertEqual(len(self.questions), 1)  # no "Save ...?"
        self.assertEqual(self.traced()[0]["outcome"], "failed")

    def test_no_pick_is_no_command_as_before(self):
        self.answers()
        notes = self.guess(None)
        self.assertIn("which is no command I know (vimBot's model (stand-in) picked none of them, in 0.4 s)", notes)
        self.assertEqual(self.questions, [])
        self.assertEqual(self.traced()[0]["pick"], None)

    def test_a_model_not_running_is_offered_until_declined_and_traced_as_not_asked(self):
        self.up = False
        self.answers(None)  # no answer: offered again next time
        self.guess("windows/copy_last")
        self.answers(False)
        notes = self.guess("windows/copy_last")
        self.assertTrue(self.questions[0].startswith("That is no command I know. Start vimBot's model"))
        self.assertIn("not offered again while this scribe runs", notes)
        self.answers()
        self.guess("windows/copy_last")
        self.assertEqual(self.questions, [])  # not asked again
        self.assertEqual(self.starts, [])
        self.assertEqual([e["asked"] for e in self.traced()], [False, False, False])
        self.assertNotIn("traced in", "\n".join(self.scribe.notes))  # said on screen only when the model was asked

    def test_a_model_started_on_a_yes_is_then_asked(self):
        self.up = False
        self.answers(True, True, False)
        notes = self.guess("windows/copy_last")
        self.assertEqual(self.starts, [True])
        self.assertIn("copied 23 characters", notes)

    def test_a_phrase_nothing_took_reaches_the_model_in_the_workers_turn(self):
        self.d.guess = FakeGuess(None, self.trace)
        self.answers()

        async def go():
            worker = asyncio.create_task(self.d.run())
            self.d.final(seg(10, " Computer, flibber the wobble."), self.session)  # held, in case more words follow
            self.d.release(self.session)
            for _ in range(200):
                await asyncio.sleep(0.01)
                if not self.d.pending and self.d.guess.asked:
                    break
            worker.cancel()
        asyncio.run(go())
        self.assertEqual(self.d.guess.asked, ["flibber the wobble"])
        self.assertTrue(any("picked none of them" in n for n in self.scribe.notes))

    def test_a_match_by_meaning_runs_on_a_yes_then_asks_about_saving(self):
        self.answers(True, False)
        c = GRAMMAR.guessed("windows/copy_last", "keep what I said for pasting")
        c.score = 0.65
        line = seg(10, " Computer, keep what I said for pasting.")
        ran = asyncio.run(self.d._confirm(c, self.session.segments[-1], line, self.session, self.d._commanded))
        self.assertTrue(ran)
        self.assertEqual(self.questions[0], 'Did you mean "computer, copy that"? (matched at 0.65)')
        self.order("? Did you mean", "copied 23 characters", '? Save "keep what I said for pasting"')
        self.assertNotIn("vimBot's model", self.questions[1])
        self.assertEqual(INTENTS.learned, {})


class TraceTest(unittest.TestCase):
    def test_the_trace_reads_back_in_a_few_lines(self):
        path = os.path.join(tempfile.mkdtemp(), "guesses.jsonl")
        write({"t": "2026-11-21T20:00:00", "session": "2026-11-21/195900", "at": 10.0, "words": "keep that handy",
               "nearest": [["windows/copy_last", 0.59], ["windows/type", 0.57]], "asked": True, "model": "qwen3.5-4b",
               "seconds": 0.9, "offered": 61, "pick": "windows/copy_last", "label": "copy that",
               "run": "yes", "ran": True, "outcome": "done", "save": "yes", "saved": True}, path)
        write({"t": "2026-11-21T20:01:00", "words": "hello", "nearest": [], "asked": False,
               "why": "vimBot's model isn't running, so it wasn't asked"}, path)
        text = describe(read(path)[0])
        self.assertIn('2026-11-21 20:00:00  "keep that handy"  (recording 2026-11-21/195900, at 10.0 s)', text)
        self.assertIn("nearest by meaning: windows/copy_last 0.59, windows/type 0.57", text)
        self.assertIn('vimBot\'s model (qwen3.5-4b, 0.9 s, of 61 commands): windows/copy_last "copy that"', text)
        self.assertIn("run? yes; ran: done; save? yes -> saved", text)
        self.assertIn("not asked: vimBot's model isn't running", describe(read(path)[1]))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["--file", path, "--last", "1"])
        self.assertIn('"hello"', out.getvalue())
        self.assertNotIn("keep that handy", out.getvalue())

    def test_a_correction_said_afterwards_is_read_back_into_its_entry(self):
        path = os.path.join(tempfile.mkdtemp(), "guesses.jsonl")
        write({"id": "a1", "t": "2026-11-21T20:00:00", "words": "keep that handy", "asked": True, "model": "qwen3.5-4b",
               "seconds": 0.9, "offered": 61, "pick": "notebook/list", "label": "list my notes", "run": "no"}, path)
        write({"id": "b2", "t": "2026-11-21T20:01:00", "words": "wibble", "asked": False, "why": "off"}, path)
        write({"of": "a1", "corrected": {"t": "2026-11-21T20:00:20", "said": "I meant copy that",
                                         "named": "copy that", "intent": "windows/copy_last",
                                         "label": "copy that", "saved": True,
                                         "near": ["list my notes", 0.61]}}, path)
        write({"of": "b2", "corrected": {"said": "I meant wobble", "named": "wobble", "intent": None}}, path)
        write({"of": "gone", "corrected": {"intent": "windows/copy_last"}}, path)  # its entry isn't in the file
        first, second = read(path)
        self.assertEqual([c["intent"] for c in first["corrected"]], ["windows/copy_last"])
        text = describe(first)
        self.assertIn("run? no", text)
        self.assertIn('then "computer, I meant copy that": saved as windows/copy_last "copy that" (near "list my '
                      'notes" too, 0.61)', text)
        self.assertIn("not asked: off\n    then \"computer, I meant wobble\": no command is called that, so nothing "
                      "was saved", describe(second))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            main(["--file", path, "--json"])
        printed = [json.loads(line) for line in out.getvalue().splitlines()]
        self.assertEqual([e["id"] for e in printed], ["a1", "b2"])  # one each, its corrections in it
        self.assertEqual(printed[0]["corrected"][0]["intent"], "windows/copy_last")


if __name__ == "__main__":
    unittest.main()
