import asyncio
import io
import os
import tempfile
import unittest

from s2t.canon import canonical
from s2t.commands import EXAMPLE, Grammar, evaluate, load
from s2t.dispatch import Dispatcher

os.environ.setdefault("S2T_GUESS", "off")  # every dispatcher test imports this module: none asks vimBot's real model
CONFIG, GRAMMAR = load(local=EXAMPLE)       # (tests/test_guess.py gives its dispatchers a fake one)


def seg(start, text):
    return {"start": start, "end": start + 2, "speaker": 1, "text": text}


def note(kept):
    """The texts final() puts into the note (commands are only shown)."""
    return [k["text"] for k in kept if not k.get("command")]


def shown(kept):
    return [k["text"] for k in kept if k.get("command")]


class GrammarTest(unittest.TestCase):
    def found(self, text):
        return [(c.do, c.args.get("text")) for c in GRAMMAR.trailing(text)]

    def test_commands_after_the_wake_word(self):
        self.assertEqual(self.found(" Computer, copy that."), [("clipboard", None)])
        self.assertEqual(self.found(" Computer. Type hello world."), [("type", "hello world")])
        self.assertEqual(self.found(' "Computer, type Hello, World!"'), [("type", "Hello, World")])
        self.assertEqual(self.found(" computer vim delete the current line"), [("vim", "delete the current line")])
        self.assertEqual(self.found(" Computer, stop recording."), [("stop", None)])

    def test_type_it_comes_before_type_anything(self):
        self.assertEqual(self.found(" Computer, type it."), [("type", None)])

    def test_the_phrase_must_match_a_rule_entirely(self):
        for text in (" My computer crashed again.", " Computer science is fun.", " Stop recording.",
                     " Computer, copy that and also type hello."):
            self.assertEqual(self.found(text), [], text)

    def test_without_punctuation_the_wake_word_may_stand_mid_sentence(self):
        text = " this sentence goes to the clipboard computer copy that"
        self.assertEqual(self.found(text), [("clipboard", None)])
        self.assertEqual(GRAMMAR.strip(text, GRAMMAR.trailing(text)), " this sentence goes to the clipboard")
        self.assertEqual(self.found(" this goes to the clipboard. computer. copy that."), [("clipboard", None)])

    def test_a_wake_word_ending_a_sentence_does_not_reach_into_the_next(self):
        self.assertEqual(self.found(" I like my computer. Copy that."), [])

    def test_a_phrase_cut_into_sentences_is_put_back_together(self):
        self.assertEqual(self.found(" computer. Vim. Wrap the paragraph at sixty columns"),
                         [("vim", "Wrap the paragraph at sixty columns")])
        self.assertEqual(self.found(" Computer. Type. Hello world."), [("type", "Hello world")])
        self.assertEqual(self.found(" Computer, type hello world. And then I kept talking."), [])

    def test_only_commands_at_the_end_of_the_line_count(self):
        self.assertEqual(self.found(" Computer, copy that. And then I kept talking."), [])
        self.assertEqual(self.found(" Computer, copy that. Computer, type it."), [("clipboard", None), ("type", None)])

    def test_a_rule_that_runs_on_takes_the_sentences_up_to_the_pause(self):
        self.assertEqual(self.found(" Computer, tracker task: email Frostline. Ask about the team. Thanks."),
                         [("tracker", "email Frostline. Ask about the team. Thanks")])
        self.assertEqual(self.found(" Computer, tracker task: one. Two. Three. Four."), [])  # three sentences at most
        self.assertEqual(self.found(" Computer, tracker task: email Frostline. Computer, copy that."),
                         [("tracker", "email Frostline"), ("clipboard", None)])

    def test_strip_leaves_the_speech_before_the_command(self):
        text = " Here is my idea. Computer, copy that."
        self.assertEqual(GRAMMAR.strip(text, GRAMMAR.trailing(text)), " Here is my idea.")

    def test_the_clipboard_catch_all_takes_the_words_from_to_as_the_instruction(self):
        self.assertEqual(self.found(" Computer, put the text from the clipboard into vim to sort the lines."),
                         [("vim", "to sort the lines")])
        self.assertEqual(self.found(" Computer, send the clipboard to vimbot to tidy it up."), [("vim", "to tidy it up")])
        self.assertEqual(self.found(" Computer, take the clipboard text and open it in vim."), [("vim", None)])

    def test_a_longer_phrase_a_rule_matches_beats_a_shorter_one_matched_by_meaning(self):
        grammar = Grammar("computer", CONFIG["commands"], FakeIntents())
        text = " Computer, convert everything that's in the most recent... clipboard copy. And to lowercase using vim"
        self.assertEqual([(c.do, c.rule.get("action"), c.args, c.score) for c in grammar.trailing(text)],
                         [("vim", "clipboard", {"text": "to lowercase"}, 0.8)])  # the catch-all's score

    def test_the_clipboard_by_its_other_names_and_the_words_passed_on_as_said(self):
        (c,) = GRAMMAR.trailing(" Computer, edit the most recently copied item in vim.")
        self.assertEqual((c.do, c.rule.get("action"), c.args, c.score), ("vim", "clipboard", {}, 1.0))
        self.assertEqual(self.found(" Computer, type what I copied."), [("type", "what I copied")])
        self.assertEqual(self.found(" Computer, note: I lost what I just copied."), [("notebook", "I lost what I just copied")])

    def test_a_catch_all_rule_yields_to_a_better_match_by_meaning_that_brings_the_words(self):
        meaning = FakeIntents(score=0.9, status="run", argument="tidy it up", needs_no_vim=False)
        grammar = Grammar("computer", CONFIG["commands"], meaning)
        (c,) = grammar.trailing(" Computer, put what I copied into vim and tidy it up.")
        self.assertEqual((c.rule.get("action"), c.args, c.score), ("clipboard", {"text": "tidy it up"}, 0.9))
        (c,) = grammar.trailing(" Computer, put the clipboard into vim to sort the lines.")  # the rule cut the words
        self.assertEqual((c.args, c.score), ({"text": "to sort the lines"}, 0.8))
        (c,) = grammar.trailing(" Computer, edit the clipboard in vim.")  # a sure rule isn't weighed at all
        self.assertEqual(c.score, 1.0)

    def test_the_regression_set_passes_by_rule_alone(self):
        right, tried, ran = evaluate(GRAMMAR, out=io.StringIO())
        self.assertTrue(tried >= 30 and right == tried and ran == 0, (right, tried, ran))

    def test_the_regression_set_passes_with_the_matcher_by_meaning(self):
        try:
            from test_intents import HAVE_MODEL, loaded
        except ImportError:
            self.skipTest("no intents tests")
        if not HAVE_MODEL:
            self.skipTest("sentence-transformers isn't installed")
        grammar = Grammar(CONFIG["wake_word"], CONFIG["commands"], loaded(), GRAMMAR.slots)  # with the slots: lines
        out = io.StringIO()  # that must be refused need them
        right, tried, ran = evaluate(grammar, out=out)
        self.assertTrue(right == tried and ran == 0, out.getvalue())


class FakeIntents:
    """Stands in for s2t.intents: a match for words about the clipboard, middling and only while "vim" isn't said
    unless told otherwise."""
    ready = True
    intents = {"vim/clipboard": {"rule": {"do": "vim", "action": "clipboard", "bare": True},
                                 "label": "edit the clipboard in vim", "argument": {"anchors": ["clipboard"], "after": ["to"]}}}

    def __init__(self, score=0.69, status="ask", argument="", needs_no_vim=True):
        self.score, self.status, self.argument, self.needs_no_vim = score, status, argument, needs_no_vim

    def match(self, phrase, bare=False):
        low = canonical(phrase).lower()  # as the real matcher reads it: things by their one name
        if "clipboard" in low and (not self.needs_no_vim or "vim" not in low):
            return "vim/clipboard", self.score, self.status
        return None

    def argument_of(self, phrase, name):
        return self.argument

    def label(self, name):
        return "edit the clipboard in vim"

    def nearest(self, phrase, k=1):
        return []

    def examples_near(self, phrase, k=5, every=False):
        return []


class FakeScribe:
    def __init__(self):
        self.notes, self.events, self.later_calls = [], [], []
        self.recording = True
        self.view = self

    def note(self, text):
        self.notes.append(text)

    def publish(self, event):
        self.events.append(event)

    def later(self, coro):
        self.later_calls.append(coro)
        coro.close()

    async def stop(self, why):
        pass

    async def new_note(self):
        pass



class FakeSession:
    name, pause = "2026-10-20/120000", 3.0

    def __init__(self):
        self.segments = [seg(0, " The first thing I said.")]

    def add(self, segment):
        self.segments.append(segment)


class FakeWindows:
    def __init__(self):
        self.copied, self.typed, self.fronted = [], [], []
        self.windows = [{"handle": 1, "process": "notepad", "title": "Untitled - Notepad", "rank": 0}]  # open windows
        self.front_ok = True  # whether Windows lets a window be brought forward

    async def copy(self, text):
        self.copied.append(text)

    async def type(self, text):
        self.typed.append(text)

    async def list(self):
        return self.windows

    async def front(self, window):
        self.fronted.append(window["title"])
        return self.front_ok

    async def close(self):
        pass


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.scribe = FakeScribe()
        self.d = Dispatcher(CONFIG, GRAMMAR, self.scribe)
        self.d.windows = self.windows = FakeWindows()
        self.session = FakeSession()
        settled, final = self.d.settled, self.d.final
        self.d.settled = lambda seg: settled(seg, self.session)
        self.d.final = lambda seg: final(seg, self.session)

    def drain(self):
        async def go():
            worker = asyncio.create_task(self.d.run())
            while not self.d.queue.empty():
                await asyncio.sleep(0)
            await asyncio.sleep(0.01)
            worker.cancel()
        asyncio.run(go())

    def test_a_command_runs_once_and_stays_out_of_the_note(self):
        line = seg(10, " Here is my idea. Computer, copy that.")
        self.d.settled(line)
        kept = self.d.final(line)  # the same line again, now final
        self.drain()
        self.assertEqual(self.windows.copied, ["Here is my idea."])
        self.assertEqual((note(kept), shown(kept)), ([" Here is my idea."], [" Computer, copy that."]))

    def test_copy_that_on_its_own_copies_the_last_saved_speech(self):
        self.d.settled(seg(10, " Computer, copy that."))
        self.drain()
        self.assertEqual(self.windows.copied, ["The first thing I said."])
        self.assertEqual(note(self.d.final(seg(10, " Computer, copy that."))), [])

    def test_a_command_that_never_settled_runs_when_the_recording_ends(self):
        self.d.final(seg(10, " Computer, type hello world."))  # waits: more words could follow
        self.d.release(self.session)
        self.drain()
        self.assertEqual(self.windows.typed, ["hello world"])

    def test_a_resent_line_after_a_reconnect_does_not_run_twice(self):
        self.d.settled({**seg(10.0, " Computer, type hello world."), "wait": 3})
        self.d.settled({**seg(10.4, " Computer, type hello world."), "wait": 3})
        self.drain()
        self.assertEqual(self.windows.typed, ["hello world"])

    def test_a_command_acted_on_early_runs_once_though_its_last_word_changes(self):
        self.d.settled(seg(10.0, " Here it is. Computer, copy this"))  # Enter, with the last word in progress
        self.d.final(seg(10.0, " Here it is. Computer, copy that."))
        self.drain()
        self.assertEqual(self.windows.copied, ["Here it is."])

    def test_two_commands_of_one_kind_in_a_line_both_run(self):
        self.d.settled({**seg(10.0, " Computer, type hello. Computer, type world."), "wait": 3})
        self.d.final(seg(10.0, " Computer, type hello. Computer, type world."))
        self.drain()
        self.assertEqual(self.windows.typed, ["hello", "world"])

    def test_dictation_types_settled_lines_while_on(self):
        self.d.settled(seg(0, " Computer, dictation mode on."))
        self.d.settled(seg(3, " This goes into the window."))
        self.d.settled(seg(6, " So does this. Computer, dictation mode off."))
        self.d.settled(seg(9, " But not this."))
        self.drain()
        self.assertEqual(self.windows.typed, ["This goes into the window. ", "So does this. "])

    def test_typing_into_a_named_window_brings_it_forward(self):
        self.d.settled({**seg(10.0, " Computer, type hello world into Notepad."), "wait": 3})
        self.drain()
        self.assertEqual((self.windows.fronted, self.windows.typed), (["Untitled - Notepad"], ["hello world"]))

    def test_a_name_no_window_has_is_part_of_the_words(self):
        self.d.settled({**seg(10.0, " Computer, type I walked into the room."), "wait": 3})
        self.drain()
        self.assertEqual((self.windows.fronted, self.windows.typed), ([], ["I walked into the room"]))
        self.assertTrue(any('no open window is called "the room"' in n for n in self.scribe.notes))

    def test_the_last_into_names_the_window(self):
        self.d.settled({**seg(10.0, " Computer, type I am in the office tomorrow into Notepad."), "wait": 3})
        self.drain()
        self.assertEqual((self.windows.fronted, self.windows.typed),
                         (["Untitled - Notepad"], ["I am in the office tomorrow"]))

    def test_type_it_into_a_named_window(self):
        self.d.result = ':exe "normal! dd"'
        self.d.settled(seg(10.0, " Computer, type it into Notepad."))  # a fixed phrase: runs at the first pause
        self.d.settled(seg(20.0, " Computer, type it into the room."))
        self.drain()
        self.assertEqual((self.windows.fronted, self.windows.typed), (["Untitled - Notepad"], [':exe "normal! dd"']))
        self.assertTrue(any('no open window is called "the room", so nothing was typed' in n for n in self.scribe.notes))

    def test_a_window_kept_behind_gets_nothing_typed(self):
        self.windows.front_ok = False
        self.d.settled({**seg(10.0, " Computer, type hello world into Notepad."), "wait": 3})
        self.drain()
        self.assertEqual(self.windows.typed, [])
        self.assertTrue(any('Windows kept "Untitled - Notepad" behind' in n for n in self.scribe.notes))

    def test_dictation_into_a_named_window(self):
        self.d.settled(seg(0, " Computer, type what I say into Notepad."))
        self.d.settled(seg(3, " This goes into the window."))
        self.d.settled(seg(6, " Computer, dictation mode off."))
        self.drain()
        self.assertEqual((self.windows.fronted, self.windows.typed), (["Untitled - Notepad"], ["This goes into the window. "]))
        self.assertTrue(any('typed into "Notepad"' in n for n in self.scribe.notes))

    def test_copy_that_with_nothing_said_yet_is_refused(self):
        self.session.segments = []
        self.d.settled(seg(0, " Computer, copy that."))
        self.drain()
        self.assertEqual(self.windows.copied, [])
        self.assertTrue(any("nothing has been said yet, so nothing was done" in n for n in self.scribe.notes))

    def test_type_it_with_no_result_shown_is_refused(self):
        self.d.settled(seg(0, " Computer, type it."))
        self.drain()
        self.assertEqual(self.windows.typed, [])
        self.assertTrue(any("shown no result yet to type, so nothing was done" in n for n in self.scribe.notes))

    def test_new_paragraph_becomes_the_notes_mark(self):
        kept = self.d.final(seg(5, " That ends it. Computer, new paragraph."))
        self.assertEqual((note(kept), shown(kept)), ([" That ends it. New paragraph."], []))

    def test_stop_is_a_switch(self):
        self.d.settled(seg(5, " Computer, stop recording."))
        self.assertEqual(len(self.scribe.later_calls), 1)

    def test_yes_answers_a_pending_question(self):
        async def go():
            asking = asyncio.create_task(self.d.ask("start it?", timeout=5))
            await asyncio.sleep(0)
            self.d.settled(seg(5, " Computer, yes."))
            return await asking
        self.assertTrue(asyncio.run(go()))

    def test_a_key_answers_too(self):
        async def go():
            asking = asyncio.create_task(self.d.ask("start it?", timeout=5))
            await asyncio.sleep(0)
            self.d.key("n")
            return await asking
        self.assertFalse(asyncio.run(go()))

    def test_vimbot_question_then_your_answer_then_the_command(self):
        class FakeVim:
            model_url = "http://127.0.0.1:8011"

            def __init__(self):
                self.replies = []

            async def model_up(self):
                return True

            async def translate(self, instruction):
                return {"type": "question", "question": "Which line?", "dialogue_id": "d1", "from_vim": True}

            async def reply(self, dialogue_id, answer):
                self.replies.append((dialogue_id, answer))
                return {"type": "command", "command": "dd", "paste": ':exe "normal! dd"'}

            async def to_command_line(self, command):
                return True

        self.d.vim = vim = FakeVim()
        self.d.settled({**seg(5, " Computer, vim: delete a line."), "wait": 3})
        self.drain()
        self.assertTrue(any("Which line?" in n for n in self.scribe.notes))
        answer = seg(9, " The one the cursor is on.")
        self.d.settled(answer)
        self.drain()
        self.assertEqual(vim.replies, [("d1", "The one the cursor is on.")])
        self.assertEqual((self.windows.copied, self.d.result), ([':exe "normal! dd"'], ':exe "normal! dd"'))
        self.assertEqual(self.d.final(answer), [])  # an answer to vimBot isn't note text

    def test_a_command_can_go_on_across_a_pause(self):
        first = self.d.final(seg(3, " Computer, use vim on the last saved. Um... clipboard command"))
        self.assertEqual((first, self.d.holding(self.session)),
                         ([], "Computer, use vim on the last saved. Um... clipboard command"))
        self.d.settled({**seg(9, ". To make all characters lowercase."), "wait": 2})
        self.assertTrue(self.d.queue.empty())  # your words: it waits for the longer pause
        self.d.settled({**seg(9, ". To make all characters lowercase."), "wait": 3})
        kept = self.d.final(seg(9, ". To make all characters lowercase."))
        self.assertEqual(note(kept), [])
        self.assertEqual([k["start"] for k in kept], [3])  # shown once, as one command
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual((c.do, c.rule.get("action"), c.args), ("vim", "clipboard", {"text": "make all characters lowercase"}))

    def test_a_command_that_can_take_more_words_waits_for_the_long_pause(self):
        line = seg(3, " Computer, edit the clipboard.")
        self.d.settled(line)
        self.d.settled({**line, "wait": 3})
        self.assertTrue(self.d.queue.empty())  # an instruction may still follow
        self.d.settled({**line, "wait": 4})
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual((c.rule.get("action"), c.args), ("clipboard", {}))
        self.assertEqual(note(self.d.final(line)), [])  # it ran: not held again

    def test_the_next_line_can_give_it_the_words(self):
        self.d.final(seg(3, " Computer, edit the clipboard."))
        self.d.final({**seg(6, ". Make it all lowercase."), "enter": True})
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.args, {"text": "Make it all lowercase"})

    def test_three_lines_with_pauses_in_them_make_one_command(self):
        self.d.final(seg(1, " Computer, use vim on the last saved."))
        self.d.settled(seg(4, " Um... clipboard command."))
        self.d.final(seg(4, " Um... clipboard command."))
        self.assertTrue(self.d.queue.empty())  # "edit the clipboard" so far, which can take more words
        self.d.settled(seg(8, ". To make all characters lowercase."))
        self.assertTrue(self.d.queue.empty())  # an instruction: it waits for the long pause, or Enter
        self.d.settled({**seg(8, ". To make all characters lowercase."), "wait": 3})
        kept = self.d.final(seg(8, ". To make all characters lowercase."))
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual((c.rule.get("action"), c.args), ("clipboard", {"text": "make all characters lowercase"}))
        self.assertTrue(self.d.queue.empty())  # once
        self.assertEqual(note(kept), [])

    def test_within_its_wait_a_whole_command_takes_the_next_line_in(self):
        self.d.final(seg(3, " Computer, vim: delete the line"))
        self.d.settled({**seg(6, ". So, the next topic."), "wait": 3})
        kept = self.d.final(seg(6, ". So, the next topic."))
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.args, {"text": "delete the line So, the next topic"})
        self.assertEqual((shown(kept), note(kept)), ([" Computer, vim: delete the line So, the next topic."], []))

    def test_after_its_wait_a_whole_command_has_run_and_the_next_line_is_speech(self):
        line = seg(3, " Computer, vim: delete the line.")
        self.d.settled(line)
        self.d.settled({**line, "wait": 3})
        kept = self.d.final(line) + self.d.final(seg(9, " So, the next topic."))
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.args, {"text": "delete the line"})
        self.assertEqual((shown(kept), note(kept)), ([" Computer, vim: delete the line."], [" So, the next topic."]))

    def test_a_whole_command_said_with_more_to_come_takes_the_next_line_in(self):
        self.d.final(seg(3, " Computer, vim: make the first line"))  # no full stop: said with more to come
        self.d.settled(seg(6, " lowercase."))
        self.d.settled({**seg(6, " lowercase."), "wait": 3})
        kept = self.d.final(seg(6, " lowercase."))
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.args, {"text": "make the first line lowercase"})
        self.assertEqual((note(kept), shown(kept)), ([], [" Computer, vim: make the first line lowercase."]))

    def test_the_stop_whisper_puts_at_the_start_of_the_next_line_is_left_out(self):
        self.d.final(seg(3, " Computer, vim: make the first line"))
        line = {**seg(6, " . Lowercase."), "enter": True}
        self.d.settled(line)
        self.d.final(line)
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.args, {"text": "make the first line Lowercase"})

    def test_with_enter_the_next_line_is_part_of_the_command(self):
        self.d.final(seg(3, " Computer, vim: make the first line"))
        kept = self.d.final({**seg(6, " uppercase."), "enter": True})
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.args, {"text": "make the first line uppercase"})
        self.assertEqual(note(kept), [])

    def test_enter_sends_an_answer_to_vimbot_instead_of_noting_it(self):
        self.d._reply_to = "d1"
        replies = []

        async def reply(dialogue_id, answer):
            replies.append((dialogue_id, answer))
            return {"type": "command", "command": "dd"}
        self.d.vim.reply = reply
        self.d.vim.to_command_line = lambda command: asyncio.sleep(0, True)
        answer = {**seg(9, " The one the cursor is on"), "enter": True}
        self.d.settled(answer)
        kept = self.d.final(answer)
        self.drain()
        self.assertEqual((replies, kept), ([("d1", "The one the cursor is on")], []))

    def test_enter_types_the_line_in_dictation_mode(self):
        self.d.set_dictation(True)
        line = {**seg(9, " Hello there"), "enter": True}
        self.d.settled(line)
        self.d.final(line)
        self.drain()
        self.assertEqual(self.windows.typed, ["Hello there "])

    def test_enter_on_the_second_line_runs_the_whole_command_once(self):
        self.d.final(seg(3, " Computer, vim: make the first line"))
        line = {**seg(6, " uppercase."), "enter": True}
        self.d.settled(line)
        self.d.final(line)
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.args, {"text": "make the first line uppercase"})
        self.assertTrue(self.d.queue.empty())

    def test_the_first_line_of_a_recording_is_a_command_without_the_wake_word(self):
        self.session.segments = []  # nothing recorded yet
        line = seg(1, " Use Vim on the last copied item from the clipboard to make all characters lowercase.")
        self.d.settled(line)
        self.d.settled({**line, "wait": 3})
        kept = self.d.final(line)
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual((c.rule.get("action"), c.args), ("clipboard", {"text": "make all characters lowercase"}))
        self.assertEqual(note(kept), [])
        self.assertTrue(any("wasn't heard" in n for n in self.scribe.notes))

    def test_the_first_line_taken_without_the_wake_word_runs_even_if_it_never_settled(self):
        self.session.segments = []
        kept = self.d.final(seg(1, " Use vim on the clipboard to make it lowercase."))  # final straight away
        self.assertEqual((kept, self.d.holding(self.session)), ([], "Use vim on the clipboard to make it lowercase."))
        self.assertEqual(note(self.d.release(self.session)), [])  # the recording ends: it runs
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.args, {"text": "make it lowercase"})

    def test_a_later_line_needs_the_wake_word(self):
        kept = self.d.final(seg(12, " Vim on the clipboard, make it lowercase."))  # the note has a line already
        self.assertEqual(note(kept), [" Vim on the clipboard, make it lowercase."])
        self.assertTrue(self.d.queue.empty())

    def test_an_ordinary_first_line_stays_speech(self):
        self.session.segments = []
        for text in (" Use the new recipe for dinner tonight.", " Copy that.", " Type hello.", " Vim is an editor."):
            self.assertEqual(note(self.d.final(seg(1, text))), [text], text)
        self.assertTrue(self.d.queue.empty())

    def test_a_spoken_correction_teaches_the_phrase_held_before_it(self):
        class FakeIntents:
            ready, learned = True, []

            def find_intent(self, said):
                return "vim/clipboard" if "clipboard" in said else None

            def learn(self, phrase, name):
                self.learned.append((phrase, name))
                return True

            def label(self, name):
                return "edit the clipboard in vim"

            def nearest(self, said, k=1):
                return [("vim/clipboard", 0.54)]

            def examples_near(self, said, k=5, every=False):
                return [("vim/clipboard", "edit the clipboard", 0.54)]

            def match(self, phrase, bare=False):
                return None
        self.addCleanup(setattr, GRAMMAR, "intents", GRAMMAR.intents)  # the grammar is shared by every test here
        self.d.grammar.intents = fake = FakeIntents()
        self.d.final(seg(3, " Computer, shove it into the editor."))  # no command: held, in case more follows
        correction = seg(8, " Computer, that was: edit the clipboard.")
        self.d.settled(correction)
        kept = self.d.final(correction)
        self.assertEqual(fake.learned, [("Computer, shove it into the editor.", "vim/clipboard")])
        self.assertEqual(note(kept), [" Computer, shove it into the editor."])  # the words stay in the note
        self.assertFalse(any("no command I know" in n for n in self.scribe.notes))
        self.assertTrue(any("learned" in n for n in self.scribe.notes))

    def test_a_waiting_command_runs_when_the_recording_ends(self):
        self.d.final(seg(3, " Computer, edit the clipboard."))
        self.assertEqual(note(self.d.release(self.session)), [])
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual(c.rule.get("action"), "clipboard")

    def test_stop_recording_said_across_a_pause(self):
        self.d.final(seg(3, " Computer,"))
        self.d.settled(seg(6, ". Stop recording."))
        self.assertEqual(len(self.scribe.later_calls), 1)
        self.assertEqual(note(self.d.final(seg(6, ". Stop recording."))), [])

    def test_speech_that_only_begins_with_the_wake_word_reaches_the_note_in_order(self):
        kept = [self.d.final(seg(t, text)) for t, text in [(3, " Computer science is fun."), (6, " It has many fields."),
                                                           (9, " And many people.")]]
        self.assertEqual([note(k) for k in kept], [[], [], [" Computer science is fun.", " It has many fields.",
                                                             " And many people."]])

    def test_enter_on_words_that_are_not_a_command_says_so_and_keeps_them(self):
        self.d.final(seg(3, " Computer, do something clever"))
        kept = self.d.final({**seg(6, " with all of this."), "enter": True})
        self.assertEqual(note(kept), [" Computer, do something clever", " with all of this."])
        self.assertTrue(any("no command I know" in n for n in self.scribe.notes))

    def test_a_new_command_while_words_are_held_runs_and_the_held_words_are_speech(self):
        self.d.final(seg(3, " Computer, hmm"))
        kept = self.d.final(seg(6, " Computer, copy that."))
        self.drain()
        self.assertEqual((note(kept), shown(kept)), ([" Computer, hmm"], [" Computer, copy that."]))
        self.assertEqual(self.windows.copied, ["The first thing I said."])  # the speech before, not the false start

    def test_copy_that_after_a_pause_in_the_command_copies_the_speech_before_it(self):
        self.session.segments.append(seg(1, " Here is the plan."))
        self.d.final(seg(3, " Computer, um"))
        self.d.final(seg(6, ". copy that."))
        self.drain()
        self.assertEqual(self.windows.copied, ["Here is the plan."])

    def test_words_held_when_the_recording_ends_go_into_the_note(self):
        self.d.final(seg(3, " Computer, what was"))
        self.assertEqual([k["text"] for k in self.d.release(self.session)], [" Computer, what was"])
        self.assertEqual(self.d.holding(self.session), "")

    def test_enter_on_a_command_cut_into_more_than_three_sentences_runs_it(self):
        line = {**seg(10, " Computer, use vim. On the. Last saved. Clipboard."), "enter": True}
        self.d.settled(line)
        kept = self.d.final(line)
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual((c.rule.get("action"), c.args), ("clipboard", {}))
        self.assertEqual((note(kept), shown(kept)), ([], [" Computer, use vim. On the. Last saved. Clipboard."]))
        self.assertFalse(any("no command I know" in n for n in self.scribe.notes))

    def unwoken(self):
        """The log lines saying a command was heard without the wake word."""
        return [n for n in self.scribe.notes if 'without "computer"' in n]

    def test_stop_recording_needs_the_wake_word_and_the_log_says_so(self):
        """Every command needs "computer", though the live server sometimes writes other words for it (here two
        words, lower case, no stops)."""
        line = seg(150, " oh well stop recording")
        self.d.settled(line)
        kept = self.d.final(line)
        self.assertEqual(self.scribe.later_calls, [])  # not stopped
        self.assertEqual((note(kept), shown(kept)), ([" oh well stop recording"], []))
        self.assertEqual(self.unwoken(), ['heard "stop recording" without "computer", so not run: a command needs the '
                                          'wake word ("computer, stop recording")'])  # once, though seen twice

    def test_a_sentence_about_stopping_the_recording_stays_speech_and_isnt_noted(self):
        for start, text in ((20, " Don't stop recording."), (30, " We had to stop recording the lecture halfway through.")):
            self.d.settled(seg(start, text))
            self.assertEqual(note(self.d.final(seg(start, text))), [text])
        self.assertEqual((self.scribe.later_calls, self.unwoken()), ([], []))

    def test_stop_recording_without_the_wake_word_isnt_a_held_commands_instruction(self):
        self.d.final(seg(10, " Computer, edit the clipboard."))  # waits for an instruction
        line = seg(14, " okay stop recording please")
        self.d.settled(line)
        kept = self.d.final(line)
        self.assertEqual(self.scribe.later_calls, [])  # not stopped
        self.assertIn(" okay stop recording please", note(kept))  # speech, not the edit's instruction
        _, c, *_ = self.d.queue.get_nowait()
        self.assertEqual((c.rule.get("action"), c.args), ("clipboard", {}))
        self.assertEqual(len(self.unwoken()), 1)

    def test_an_answer_needs_the_wake_word_and_is_noted_only_while_a_question_waits(self):
        self.assertEqual(note(self.d.final(seg(20, " Yes."))), [" Yes."])  # nothing was asked: speech, not noted
        self.assertEqual(self.unwoken(), [])

        async def go():
            asking = asyncio.create_task(self.d.ask("start it?", timeout=5))
            await asyncio.sleep(0)
            line = seg(30, " Yes.")
            self.d.settled(line)
            await asyncio.sleep(0)
            waiting = not asking.done()
            self.d.key("n")
            return waiting, await asking, self.d.final(line)
        waiting, answer, kept = asyncio.run(go())
        self.assertTrue(waiting)  # " Yes." didn't answer it; the n key did
        self.assertFalse(answer)
        self.assertEqual(note(kept), [" Yes."])
        self.assertEqual(self.unwoken(), ['heard "yes" without "computer", so not taken as the answer: a command needs '
                                          'the wake word ("computer, yes")'])

    def test_a_number_needs_the_wake_word_to_answer_a_choice(self):
        async def go():
            choosing = asyncio.create_task(self.d.choose("Which file?", ["a.md", "b.md"], timeout=5))
            await asyncio.sleep(0)
            self.d.settled(seg(30, " Two."))
            await asyncio.sleep(0)
            waiting = not choosing.done()
            self.d.settled(seg(40, " Computer, two."))
            return waiting, await choosing
        self.assertEqual(asyncio.run(go()), (True, 1))
        self.assertEqual(len(self.unwoken()), 1)

    def test_did_you_mean_waits_for_the_long_pause(self):
        self.addCleanup(setattr, GRAMMAR, "intents", GRAMMAR.intents)  # the grammar is shared by every test here
        self.d.grammar.intents = FakeIntents()
        line = seg(10, " Computer, do something with the clipboard.")
        self.d.settled(line)  # 1.5 s of quiet: the sentence may go on
        self.assertTrue(self.d.queue.empty())
        self.d.settled({**line, "wait": 4})
        self.assertEqual(self.d.queue.get_nowait()[0], "confirm")

    def test_a_newer_command_drops_the_did_you_mean_being_asked(self):
        self.addCleanup(setattr, GRAMMAR, "intents", GRAMMAR.intents)
        self.d.grammar.intents = FakeIntents()

        async def go():
            worker = asyncio.create_task(self.d.run())
            self.d.settled({**seg(10, " Computer, do something with the clipboard."), "wait": 4})
            for _ in range(5):
                await asyncio.sleep(0)
            asked = self.d._asked("yes")
            self.d.settled({**seg(20, " Computer, type hello."), "wait": 3})
            for _ in range(20):
                await asyncio.sleep(0)
            worker.cancel()
            return asked
        self.assertTrue(asyncio.run(go()))  # unanswered, it would hold up the commands after it
        self.assertEqual(self.windows.typed, ["hello"])
        self.assertTrue(any("not waiting for that answer" in n for n in self.scribe.notes))
        self.assertEqual(self.session.segments[-1]["text"], " Computer, do something with the clipboard.")

    def test_a_did_you_mean_still_queued_is_not_asked_after_a_newer_command(self):
        self.addCleanup(setattr, GRAMMAR, "intents", GRAMMAR.intents)
        self.d.grammar.intents = FakeIntents()
        self.d.settled({**seg(10, " Computer, do something with the clipboard."), "wait": 4})
        self.d.settled({**seg(20, " Computer, type hello."), "wait": 3})
        self.drain()
        self.assertEqual(self.windows.typed, ["hello"])
        self.assertFalse(any("Did you mean" in n for n in self.scribe.notes))

    def test_a_did_you_mean_held_for_the_rest_of_its_sentence_is_dropped_by_a_newer_command(self):
        self.addCleanup(setattr, GRAMMAR, "intents", GRAMMAR.intents)
        self.d.grammar.intents = FakeIntents()
        self.d.final(seg(10, " Computer, do something with the clipboard."))  # held: the sentence may go on
        line = seg(14, " Computer, type hello.")
        self.d.settled({**line, "wait": 3})
        kept = self.d.final(line)
        self.drain()
        self.assertEqual(note(kept), [" Computer, do something with the clipboard."])
        self.assertEqual(self.windows.typed, ["hello"])
        self.assertFalse(any("Did you mean" in n for n in self.scribe.notes))

    def test_a_command_said_during_a_question_says_it_waits_for_the_answer(self):
        async def go():
            asking = asyncio.create_task(self.d.ask("Start the detector?", timeout=5))
            await asyncio.sleep(0)
            self.d.settled({**seg(20, " Computer, type hello."), "wait": 3})
            self.d.key("n")
            await asking
        asyncio.run(go())
        self.assertTrue(any("runs once the question above is answered" in n for n in self.scribe.notes))

    def test_file_action_appends(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "inbox.md")
            rule = {"say": "log that", "do": "file", "path": path, "text": "last"}
            from s2t.commands import Grammar
            self.d.grammar = Grammar("computer", [rule])
            self.d.settled(seg(5, " Remember the milk. Computer, log that."))
            self.drain()
            with open(path) as f:
                self.assertTrue(f.read().rstrip().endswith("Remember the milk."))


class DeferTest(unittest.TestCase):
    def test_a_rule_that_defers_leaves_its_phrases_to_their_meaning(self):
        grammar = Grammar("computer", [{"say": "take notes on the weather.*", "do": "weather", "defer": True},
                                       {"say": "take notes on (?P<name>.+)", "do": "notebook", "action": "take"}])
        self.assertEqual(grammar.trailing(" Computer, take notes on the weather report."), [])  # no meaning loaded
        self.assertEqual([c.do for c in grammar.trailing(" Computer, take notes on the budget.")], ["notebook"])


if __name__ == "__main__":
    unittest.main()
