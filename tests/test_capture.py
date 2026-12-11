"""Audio input that fails: ffmpeg missing, or a file it can't read. Capture ends at once with .error set, audio.wav
closed, and whoever waits for audio told it is over; the scribe, given such a file, exits with a failing status."""
import argparse
import asyncio
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from unittest import mock

from s2t import capture
from s2t.capture import NO_FFMPEG, Capture
from s2t.scribe import Scribe

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HAVE_FFMPEG = shutil.which("ffmpeg") is not None


def silence(path, seconds):
    with wave.open(path, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(16000)
        w.writeframes(b"\0\0" * int(16000 * seconds))
    return path


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class CaptureFailsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.wav = os.path.join(self.tmp.name, "audio.wav")

    def tearDown(self):
        self.tmp.cleanup()

    async def capture_and_wait(self, cap):
        """Run a capture with a reader waiting on it, as the live client's sender does."""
        waiting = asyncio.create_task(cap.wait(0))
        await asyncio.wait_for(cap.run(), 10)
        await asyncio.wait_for(waiting, 1)  # told it is over, not left waiting

    def test_without_ffmpeg_capture_ends_at_once_and_says_how_to_get_it(self):
        command = capture.ffmpeg_command
        capture.ffmpeg_command = lambda *a: ["s2t-no-such-program", *command(*a)[1:]]
        try:
            cap = Capture(wav_path=self.wav, source=os.path.join(ROOT, "server", "warmup.wav"))
            asyncio.run(self.capture_and_wait(cap))
        finally:
            capture.ffmpeg_command = command
        self.assertEqual(cap.error, NO_FFMPEG)
        self.assertTrue(cap.done and cap.started.is_set())
        with wave.open(self.wav) as w:  # closed, and readable: no audio in it
            self.assertEqual(w.getnframes(), 0)

    @unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
    def test_a_file_ffmpeg_cannot_read_ends_capture_with_its_error(self):
        bad = os.path.join(self.tmp.name, "not-audio.wav")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("this is not audio\n")
        cap = Capture(wav_path=self.wav, source=bad)
        asyncio.run(self.capture_and_wait(cap))
        self.assertTrue(cap.error)
        self.assertNotEqual(cap.error, NO_FFMPEG)
        self.assertTrue(cap.done)


class EndOfFileTest(unittest.TestCase):
    """A file that plays to its end is no failure, however busy the computer is. ffmpeg is not told to stop then: a
    signal sent while it exits can lose its exit status, which then reads as 255."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    @unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
    def test_ffmpeg_is_left_to_exit_by_itself_at_the_end_of_a_file(self):
        cap = Capture(source=silence(os.path.join(self.tmp.name, "quiet.wav"), 0.3))
        with mock.patch.object(asyncio.subprocess.Process, "terminate") as told_to_stop:
            asyncio.run(asyncio.wait_for(cap.run(), 20))
        told_to_stop.assert_not_called()
        self.assertEqual((cap.error, cap.head), ("", 9600))

    @unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
    def test_an_ffmpeg_still_at_work_is_stopped_with_the_capture(self):
        async def go():
            cap = Capture(source=silence(os.path.join(self.tmp.name, "long.wav"), 30))
            running = asyncio.create_task(cap.run())
            await asyncio.wait_for(cap.started.wait(), 20)
            cap.stop()
            await asyncio.wait_for(running, 20)
            return cap
        cap = asyncio.run(go())
        self.assertTrue(cap.done)
        self.assertEqual(cap.error, "")  # it was asked to stop, so how it ended is no error
        self.assertLess(cap.seconds, 25)


class MislabelledFileTest(unittest.TestCase):
    """A file is read as the kind of audio its name says. A playlist named as audio would otherwise make ffmpeg play
    the files it lists: any other audio on the computer."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.makedirs(os.path.join(self.tmp.name, "elsewhere"))
        self.other = silence(os.path.join(self.tmp.name, "elsewhere", "private.wav"), 1)  # audio the playlists name

    def tearDown(self):
        self.tmp.cleanup()

    def played(self, name, text):
        path = os.path.join(self.tmp.name, name)
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        cap = Capture(source=path)
        asyncio.run(asyncio.wait_for(cap.run(), 20))
        return cap

    def test_the_reader_is_named_for_ffmpeg_and_only_the_file_itself_is_opened(self):
        command = capture.ffmpeg_command("talk.WAV", 2.5)
        self.assertEqual(command[command.index("-f") + 1], "wav")
        self.assertEqual(command[command.index("-protocol_whitelist") + 1], "file")
        self.assertLess(command.index("-f"), command.index("-i"))
        self.assertEqual([capture.reader(n) for n in ("a.m4a", "b.opus", "c.webm", "d.txt", "e")],
                         ["mov", "ogg", "matroska", None, None])

    @unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
    def test_a_playlist_named_as_audio_plays_nothing(self):
        hls = "#EXTM3U\n#EXT-X-TARGETDURATION:10\n#EXTINF:1.0,\n{}\n#EXT-X-ENDLIST\n"
        for name, text in (("list.wav", hls.format(self.other)), ("up.wav", hls.format("elsewhere/private.wav")),
                           ("concat.wav", "ffconcat version 1.0\nfile elsewhere/private.wav\n"),
                           ("list.mp3", hls.format(self.other))):
            cap = self.played(name, text)
            self.assertEqual(cap.head, 0, name)  # none of the other file's audio came through
            self.assertTrue(cap.error and cap.done, name)

    @unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
    def test_real_audio_still_plays(self):
        cap = Capture(source=self.other)
        asyncio.run(asyncio.wait_for(cap.run(), 20))
        self.assertEqual((cap.error, cap.head), ("", 32000))

    def test_a_name_that_says_no_kind_of_audio_is_refused_before_ffmpeg_runs(self):
        with mock.patch.object(asyncio, "create_subprocess_exec") as started:
            cap = self.played("notes.txt", "ffconcat version 1.0\nfile elsewhere/private.wav\n")
        started.assert_not_called()
        self.assertIn("isn't named as audio", cap.error)
        self.assertTrue(cap.done and cap.started.is_set())


class ScribeInputFailsTest(unittest.TestCase):
    """python -m s2t.scribe --input FILE, as a script would run it: no live server, no wake-word spotter, no
    matcher by meaning, no control API, and the repo's actions.yaml without this computer's local.yaml."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.notes = os.path.join(self.tmp.name, "notes")
        self.actions = shutil.copy(os.path.join(ROOT, "actions.yaml"), self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def scribe(self, audio, path=None, finish_timeout=5):
        env = {**os.environ, "HOME": self.tmp.name, "S2T_GUESS": "off"}  # its log goes to a home of its own
        if path is not None:
            env["PATH"] = path
        started = time.monotonic()
        done = subprocess.run([sys.executable, "-m", "s2t.scribe", "--input", audio, "--notes", self.notes,
                               "--actions", self.actions, "--url", f"ws://127.0.0.1:{free_port()}/asr",
                               "--api-port", "0", "--no-spotter", "--no-intents",
                               "--finish-timeout", str(finish_timeout)],
                              cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
        return done, time.monotonic() - started

    def test_a_file_that_is_not_there_fails_before_anything_is_written(self):
        done, _ = self.scribe(os.path.join(self.tmp.name, "missing.wav"))
        self.assertEqual(done.returncode, 1)
        self.assertIn("there is no audio file", done.stderr)
        self.assertFalse(os.path.exists(self.notes))

    @unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
    def test_a_file_ffmpeg_cannot_read_fails_promptly_and_keeps_the_session(self):
        bad = os.path.join(self.tmp.name, "not-audio.wav")
        with open(bad, "w", encoding="utf-8") as f:
            f.write("this is not audio\n")
        done, took = self.scribe(bad)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("the audio input failed", done.stderr)
        self.assertLess(took, 30)
        (day,) = os.listdir(self.notes)
        (session,) = os.listdir(os.path.join(self.notes, day))
        self.assertTrue(os.path.exists(os.path.join(self.notes, day, session, "note.md")))

    def test_without_ffmpeg_on_the_path_the_scribe_fails_promptly_saying_so(self):
        empty = os.path.join(self.tmp.name, "bin")
        os.makedirs(empty)
        done, took = self.scribe(silence(os.path.join(self.tmp.name, "quiet.wav"), 1), path=empty)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("ffmpeg isn't installed", done.stderr)
        self.assertLess(took, 30)

    @unittest.skipUnless(HAVE_FFMPEG, "needs ffmpeg")
    def test_a_server_that_never_finishes_fails_the_run_after_the_timeout(self):
        done, _ = self.scribe(silence(os.path.join(self.tmp.name, "quiet.wav"), 1), finish_timeout=1)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("didn't finish", done.stderr)
        self.assertIn("saved", done.stdout)  # what was final is kept


class ScribeOptionsTest(unittest.TestCase):
    """Options that change, for one run, what the scribe starts and where it writes."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.actions = shutil.copy(os.path.join(ROOT, "actions.yaml"), self.tmp.name)  # without a local.yaml beside it

    def tearDown(self):
        self.tmp.cleanup()

    def scribe(self, **options):
        return Scribe(argparse.Namespace(**{"actions": self.actions, "url": "ws://127.0.0.1:9/asr", "pause": 3.0,
                                            "notes": self.tmp.name, "no_spotter": True, "input": None, **options}))

    def test_the_preset_is_the_first_thing_live_sh_is_told(self):
        command = self.scribe(preset="fast").server.command
        self.assertEqual(command[:2], [os.path.join(ROOT, "server", "live.sh"), "fast"])

    def test_the_notebook_writes_into_the_folder_named_for_the_run(self):
        self.assertEqual(self.scribe(notebook=self.tmp.name).dispatch.notebook.folder, self.tmp.name)


if __name__ == "__main__":
    unittest.main()
