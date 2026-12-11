import asyncio
import json
import types
import unittest
from unittest import mock

import websockets.exceptions

from s2t import client as client_module
from s2t.capture import BYTES_PER_SECOND, Capture, Evicted
from s2t.client import LiveClient, Lines, after


def speech(text, start, end):
    return {"speaker": 1, "text": text, "start": start, "end": end}


def silence(start, end):
    return {"speaker": -2, "text": "", "start": start, "end": end}


def snapshot(*lines):
    state = Lines()
    state.apply({"type": "snapshot", "lines": list(lines)})
    return state


class LinesTest(unittest.TestCase):
    def test_a_changed_line_replaces_its_old_version(self):
        state = snapshot(speech(" Hello", "0:00:00.10", "0:00:00.50"))
        state.apply({"type": "diff", "n_lines": 1, "new_lines": [speech(" Hello world.", "0:00:00.10", "0:00:01.20")]})
        self.assertEqual([line["text"] for line in state.lines], [" Hello world."])

    def test_new_lines_follow_the_unchanged_ones(self):
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"))
        state.apply({"type": "diff", "n_lines": 3, "new_lines": [silence("0:00:01.00", "0:00:03.00"),
                                                                 speech(" Two.", "0:00:03.00", "0:00:04.00")]})
        self.assertEqual([line["text"] for line in state.lines], [" One.", "", " Two."])

    def test_pruned_lines_leave_the_front_and_are_counted(self):
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"), silence("0:00:01.00", "0:00:03.00"),
                         speech(" Two.", "0:00:03.00", "0:00:04.00"))
        state.apply({"type": "diff", "n_lines": 1, "lines_pruned": 2})
        self.assertEqual((state.pruned, [line["text"] for line in state.lines]), (2, [" Two."]))

    def test_a_diff_that_does_not_fit_raises(self):
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"))
        with self.assertRaises(ValueError):
            state.apply({"type": "diff", "n_lines": 5, "new_lines": []})


class HandOverTest(unittest.TestCase):
    def setUp(self):
        self.final = []
        self.client = LiveClient("ws://127.0.0.1:8001/asr", capture=None, on_final=self.final.append)

    def test_a_line_is_final_only_once_more_speech_follows(self):
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"), silence("0:00:01.00", "0:00:02.50"))
        self.assertEqual(self.client._hand_over(state, 0, 0.0), 0)  # a pause alone: the line may still grow
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"), silence("0:00:01.00", "0:00:02.50"),
                         speech(" Two", "0:00:02.50", "0:00:03.00"))
        self.assertEqual(self.client._hand_over(state, 0, 0.0), 2)
        self.assertEqual([seg["text"] for seg in self.final], [" One."])

    def test_everything_is_final_at_the_end_of_the_stream(self):
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"), silence("0:00:01.00", "0:00:02.50"),
                         speech(" Two.", "0:00:02.50", "0:00:03.00"))
        self.client._hand_over(state, 2, 0.0, everything=True)
        self.assertEqual([seg["text"] for seg in self.final], [" Two."])  # One was handed over before

    def test_a_line_starts_no_earlier_than_the_silence_before_it_ends(self):
        # the server dated this line from the start of the pause (17.40); speech resumed at 21.80
        state = snapshot(speech(" Rate.", "0:00:10.00", "0:00:17.26"), silence("0:00:17.40", "0:00:21.80"),
                         speech(" For the bot.", "0:00:17.40", "0:00:24.00"), silence("0:00:24.00", "0:00:26.00"),
                         speech(" Next", "0:00:26.00", "0:00:27.00"))
        self.client._hand_over(state, 0, 0.0)
        self.assertEqual([(seg["start"], seg["end"]) for seg in self.final], [(10.0, 17.26), (21.8, 24.0)])

    def test_a_reconnect_resumes_just_before_speech_and_offsets_times(self):
        state = snapshot(speech(" Rate.", "0:00:10.00", "0:00:17.26"), silence("0:00:17.40", "0:00:21.80"),
                         speech(" For", "0:00:21.80", "0:00:22.30"))
        self.client._hand_over(state, 0, 0.0)
        self.assertAlmostEqual(self.client.resume_at, 21.3)
        self.client._hand_over(snapshot(speech(" For the bot.", "0:00:00.50", "0:00:03.00"),
                                         silence("0:00:03.00", "0:00:05.00"),
                                         speech(" Next", "0:00:05.00", "0:00:06.00")), 0, 21.3)
        self.assertEqual((self.final[-1]["start"], self.final[-1]["end"]), (21.8, 24.3))

    def test_timestamp_tokens_are_removed(self):
        state = snapshot(speech(" the graphics card<|29.90|><|29.90|> and", "0:00:20.00", "0:00:31.00"),
                         silence("0:00:31.00", "0:00:33.00"), speech(" Next", "0:00:33.00", "0:00:34.00"))
        self.client._hand_over(state, 0, 0.0)
        self.assertEqual(self.final[0]["text"], " the graphics card and")

    def test_words_too_short_to_be_spoken_are_dropped_at_the_end(self):
        state = snapshot(speech(" Friday.", "0:00:50.00", "0:00:59.24"), silence("0:00:59.24", "0:00:59.60"),
                         speech(" And", "0:00:59.60", "0:00:59.69"))
        self.client._hand_over(state, 0, 0.0, everything=True)
        self.assertEqual([seg["text"] for seg in self.final], [" Friday."])


class SettledTest(unittest.TestCase):
    def setUp(self):
        self.settled = []
        self.client = LiveClient("ws://127.0.0.1:8001/asr", capture=None, on_final=lambda seg: None,
                                 on_settled=self.settled.append, settle=1.5)

    def test_a_line_settles_once_after_a_long_enough_pause(self):
        one = speech(" One.", "0:00:00.10", "0:00:01.00")
        self.client._check_settled(snapshot(one, silence("0:00:01.00", "0:00:02.00")), 0.0, "")  # 1.0 s: not yet
        state = snapshot(one, silence("0:00:01.00", "0:00:02.60"))
        self.client._check_settled(state, 0.0, "")  # 1.6 s: settled
        self.client._check_settled(state, 0.0, "")  # only once
        self.assertEqual([seg["text"] for seg in self.settled], [" One."])

    def test_words_still_being_decided_hold_it_back(self):
        state = snapshot(speech(" One", "0:00:00.10", "0:00:01.00"), silence("0:00:01.00", "0:00:03.00"))
        self.client._check_settled(state, 0.0, " two")
        self.assertEqual(self.settled, [])

    def test_longer_pauses_settle_the_line_again_marked_with_how_long(self):
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"))
        for quiet in (1.6, 2.0, 3.1, 3.5, 6.1, 9.0):
            self.client._check_settled(state, 0.0, "", quiet=quiet)
        self.assertEqual([seg.get("wait", 1) for seg in self.settled], [1, 3, 4])

    def test_a_pause_that_has_ended_is_not_long(self):
        state = snapshot(speech(" Computer, edit the clipboard.", "0:00:00.10", "0:00:01.00"),
                         silence("0:00:01.00", "0:00:05.00"))  # speech has resumed: the speaker is going on
        self.client._check_settled(state, 0.0, "")
        self.assertEqual([seg.get("wait", 1) for seg in self.settled], [1])

    def test_a_pause_still_going_on_settles_the_line_through_the_servers_lag(self):
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"))  # no silence line until speech resumes
        self.client._check_settled(state, 0.0, "", quiet=1.0)
        self.assertEqual(self.settled, [])
        self.client._check_settled(state, 0.0, "", quiet=1.6)
        self.client._check_settled(state, 0.0, "", quiet=1.8)  # only once
        self.assertEqual([seg["text"] for seg in self.settled], [" One."])


class EndLineTest(unittest.TestCase):
    def setUp(self):
        self.final, self.settled, self.live = [], [], []
        self.client = LiveClient("ws://127.0.0.1:8001/asr", capture=None, on_final=self.final.append,
                                 on_settled=self.settled.append, on_live=lambda line, buffer: self.live.append(line),
                                 settle=1.5)

    def test_enter_makes_the_line_on_screen_final_with_its_words_in_progress(self):
        state = snapshot(speech(" Here it is. Computer, copy", "0:00:00.10", "0:00:02.00"))
        self.client._latest = (state, 10.0, " that.")
        self.assertIsNotNone(self.client.end_line())
        self.assertIsNone(self.client.end_line())  # nothing new
        self.assertEqual([(seg["start"], seg["text"], seg["enter"]) for seg in self.final],
                         [(10.1, " Here it is. Computer, copy that.", True)])

    def test_words_in_progress_after_a_pause_are_a_line_of_their_own(self):
        state = snapshot(speech(" One.", "0:00:00.10", "0:00:01.00"), silence("0:00:01.00", "0:00:03.00"))
        self.client._latest = (state, 0.0, "Computer, copy that.")
        self.client.end_line()
        self.assertEqual([(seg["start"], seg["text"]) for seg in self.final], [(3.0, " Computer, copy that.")])

    def test_what_the_server_adds_to_the_line_after_enter_is_a_line_of_its_own(self):
        self.client._latest = (snapshot(speech(" Computer, type hello", "0:00:00.10", "0:00:01.00")), 0.0, "")
        self.client.end_line()
        grown = snapshot(speech(" Computer, type hello world.", "0:00:00.10", "0:00:02.00"),
                         silence("0:00:02.00", "0:00:04.00"))
        self.client._check_settled(grown, 0.0, "")
        self.client._hand_over(snapshot(*grown.lines, speech(" Next", "0:00:04.00", "0:00:05.00")), 0, 0.0)
        self.assertEqual([(seg["start"], seg["text"], seg.get("enter", False)) for seg in self.settled],
                         [(0.1, " Computer, type hello", True), (1.0, " world.", False)])
        self.assertEqual([(seg["start"], seg["text"]) for seg in self.final],
                         [(0.1, " Computer, type hello"), (1.0, " world.")])

    def test_a_word_the_server_writes_again_differently_does_not_come_back(self):
        self.assertEqual(after("copy that.".split(), "copytha"), [])  # the word in progress, now committed
        self.assertEqual(after("make it lower case.".split(), "makeitlowercase"), [])  # split differently
        self.assertEqual(after("hello world.".split(), "hello"), ["world."])
        self.assertEqual(after("hello".split(), "helloworld"), [])  # the server took a word back
        self.assertEqual(after("hello".split(), ""), ["hello"])

    def test_enter_twice_on_a_growing_line_gives_the_new_words_only(self):
        self.client._latest = (snapshot(speech(" Computer, type", "0:00:00.10", "0:00:01.00")), 0.0, "hello")
        self.client.end_line()
        self.client._latest = (snapshot(speech(" Computer, type hello", "0:00:00.10", "0:00:01.50")), 0.0, "world")
        self.client.end_line()
        self.assertEqual([seg["text"] for seg in self.final], [" Computer, type hello", " world"])

    def test_nothing_heard_yet(self):
        self.assertIsNone(self.client.end_line())
        self.client._latest = (Lines(), 0.0, "")
        self.assertIsNone(self.client.end_line())


if __name__ == "__main__":
    unittest.main()


class FakeServer:
    """The live server as the client sees it, one connection at a time: the config message, then whatever the test
    sends as the server's messages; the audio the client sends is kept, and each send can be made slow."""

    def __init__(self):
        self.connections = []

    def connect(self, url, **kwargs):
        ws = FakeConnection(self)
        self.connections.append(ws)
        return ws


class FakeConnection:
    def __init__(self, server):
        self.server, self.sent, self.closed = server, [], False
        self.messages = asyncio.Queue()
        self.slow = None  # an Event each send waits for, when set

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        self.closed = True

    async def recv(self):
        return json.dumps({"type": "config", "useAudioWorklet": True})

    async def send(self, data):
        self.sent.append(data)
        if self.slow is not None:
            await self.slow.wait()
        if data == b"":  # the end of the audio: the server's last line, then it stops
            self.messages.put_nowait(json.dumps({"type": "snapshot",
                                                 "lines": [speech(" Hello.", "0:00:00.50", "0:00:01.00")]}))
            self.messages.put_nowait(json.dumps({"type": "ready_to_stop"}))

    async def close(self):
        self.closed = True
        self.messages.put_nowait(None)

    def __aiter__(self):
        return self

    async def __anext__(self):
        msg = await self.messages.get()
        if msg is None:
            raise StopAsyncIteration
        return msg


class EvictedTest(unittest.TestCase):
    """A sender that falls behind the audio memory keeps: it never sends other audio in its place, doesn't spin, and
    the next connection starts at the oldest audio kept with its times offset from there."""

    def test_a_slow_sender_starts_again_from_the_oldest_audio_kept(self):
        heard = bytearray()  # everything captured, to check what was sent against

        def add(cap, seconds):
            frame = bytes((len(heard) + i) % 251 for i in range(int(seconds * BYTES_PER_SECOND)))
            heard.extend(frame)
            cap._add(frame, None)

        async def go():
            cap = Capture(keep=1.0)
            cap.trim = 0  # trim every frame: memory holds one second
            server = FakeServer()
            final, news = [], []
            client = LiveClient("ws://127.0.0.1:8001/asr", cap, on_final=final.append, on_status=news.append)
            add(cap, 1.0)
            fake = types.SimpleNamespace(connect=server.connect, exceptions=websockets.exceptions)
            with mock.patch.object(client_module, "websockets", fake):
                running = asyncio.create_task(client.run())
                while not server.connections or not server.connections[0].sent:
                    await asyncio.sleep(0)
                first = server.connections[0]
                first.slow = asyncio.Event()  # the server stops reading...
                await asyncio.sleep(0.01)
                add(cap, 3.0)  # ...while three seconds more are captured, and the oldest go
                first.slow.set()
                for _ in range(200):
                    if len(server.connections) > 1:
                        break
                    await asyncio.sleep(0.01)
                second = server.connections[1]
                cap.done = True
                cap._arrived.set()
                await asyncio.wait_for(running, 5)
            return cap, server, first, second, final, news

        cap, server, first, second, final, news = asyncio.run(go())
        self.assertTrue(first.closed)
        sent = b"".join(first.sent)
        self.assertEqual(sent, bytes(heard[:len(sent)]))  # only the audio from the start, in order
        resent = b"".join(second.sent)
        self.assertEqual(resent, bytes(heard[cap.base:]))  # the next connection: from the oldest kept on
        self.assertTrue(any("fell behind" in n for n in news), news)
        self.assertTrue(any("older than memory" in n for n in news), news)
        (seg,) = final
        self.assertAlmostEqual(seg["start"], cap.base / BYTES_PER_SECOND + 0.5)  # in the capture's time

    def test_reading_audio_older_than_memory_raises(self):
        cap = Capture(keep=1.0)
        cap.trim = 0
        cap._add(b"\1\0" * BYTES_PER_SECOND, None)  # two seconds
        self.assertEqual(cap.base, BYTES_PER_SECOND)
        with self.assertRaises(Evicted) as gone:
            cap.read(10)
        self.assertAlmostEqual(gone.exception.lost, (BYTES_PER_SECOND - 10) / BYTES_PER_SECOND)
        self.assertEqual(len(cap.read(cap.base)), BYTES_PER_SECOND // 2)
