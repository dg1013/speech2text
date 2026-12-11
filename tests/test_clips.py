"""The repo's clips (server/*.wav) are played only when they are the files that were reviewed, and plain audio:
s2t/clips.py. The clips made here are silence and made-up bytes."""
import array
import importlib.util
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from types import SimpleNamespace
from unittest import mock

from s2t import clips
from s2t.clips import SUMS, listed, problem, sha256

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "server")


def tone(path, seconds=1.0, rate=16000, channels=1, width=2):
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(b"\0" * int(rate * seconds) * channels * width)
    return path


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.tmp.cleanup()

    def path(self, name):
        return os.path.join(self.tmp.name, name)

    def list(self, *names):
        """Write SHA256SUMS for these files of the folder, as sha256sum would: as if they had been reviewed."""
        with open(self.path(SUMS), "w", encoding="utf-8") as f:
            for name in names:
                f.write(f"{sha256(self.path(name))}  {name}\n")


class TheReposClipsTest(unittest.TestCase):
    def test_each_clip_listed_is_there_and_may_be_played(self):
        sums = listed(SERVER)
        self.assertEqual(sorted(sums), ["demo-bella.wav", "demo-puck.wav", "demo.wav", "warmup.wav"])
        for name in sums:
            self.assertIsNone(problem(os.path.join(SERVER, name)), name)

    def test_each_voice_the_demo_offers_has_its_clip(self):
        with open(os.path.join(ROOT, "scripts", "demo.sh"), encoding="utf-8") as f:
            voices = re.search(r"^ +([a-z|]+)\) CLIP=.*demo-\$2\.wav", f.read(), re.M)[1].split("|")
        self.assertEqual(sorted(f"demo-{voice}.wav" for voice in voices),
                         sorted(name for name in listed(SERVER) if name.startswith("demo-")))

    def test_the_clips_listed_are_the_only_audio_git_lets_in(self):
        with open(os.path.join(ROOT, ".gitignore"), encoding="utf-8") as f:
            lines = [line.strip() for line in f]
        self.assertIn("*.wav", lines)  # audio is kept out
        excepted = sorted(line[1:] for line in lines if re.fullmatch(r"!\S+\.(?:wav|mp3|m4a|flac|ogg|opus|webm)", line))
        self.assertEqual(excepted, sorted(f"server/{name}" for name in listed(SERVER)))

    def test_the_scripts_check_a_clip_before_they_play_it(self):
        for script in ("scripts/demo.sh", "scripts/smoke.sh", "server/live.sh"):
            with open(os.path.join(ROOT, script), encoding="utf-8") as f:
                self.assertIn("s2t/clips.py\" check", f.read(), script)
        with open(os.path.join(ROOT, "scripts", "demo.sh"), encoding="utf-8") as f:
            self.assertIn("--file-commands notebook", f.read())  # and the demo's file may write notes, nothing more


class ReviewedFileTest(Folder):
    def test_a_clip_as_listed_may_be_played(self):
        tone(self.path("clip.wav"))
        self.list("clip.wav")
        self.assertIsNone(problem(self.path("clip.wav")))

    def test_a_clip_that_was_replaced_may_not(self):
        tone(self.path("clip.wav"))
        self.list("clip.wav")
        tone(self.path("clip.wav"), seconds=1.5)  # as a recording copied over it would be
        self.assertIn("changed or replaced", problem(self.path("clip.wav")))

    def test_one_changed_byte_is_enough(self):
        tone(self.path("clip.wav"))
        self.list("clip.wav")
        with open(self.path("clip.wav"), "r+b") as f:
            f.seek(1000)
            f.write(b"\x01")
        self.assertIn("isn't the file", problem(self.path("clip.wav")))

    def test_a_file_that_is_not_listed_is_no_clip_of_the_repos(self):
        tone(self.path("clip.wav"))
        tone(self.path("other.wav"))
        self.assertIn("isn't listed", problem(self.path("clip.wav")))  # no list at all
        self.list("clip.wav")
        self.assertIn("isn't listed", problem(self.path("other.wav")))
        self.assertIn("isn't listed", problem(self.path("missing.wav")))


class PlainAudioTest(Folder):
    """What a clip can be, even when the list was changed along with it."""

    def refused(self, name):
        self.list(name)
        return problem(self.path(name))

    def test_a_playlist_named_as_a_clip_is_refused_though_its_checksum_is_listed(self):
        with open(self.path("clip.wav"), "w", encoding="utf-8") as f:
            f.write("#EXTM3U\n#EXTINF:7.0,\n/somewhere/else/recording.wav\n#EXT-X-ENDLIST\n")
        self.assertIn("isn't a PCM WAV file", self.refused("clip.wav"))

    def test_a_clip_that_goes_on_too_long_is_refused(self):
        tone(self.path("clip.wav"), seconds=clips.MAX_SECONDS + 1, rate=8000)
        self.assertIn("at most", self.refused("clip.wav"))

    def test_a_clip_at_a_crawl_is_refused(self):
        tone(self.path("clip.wav"), seconds=2000, rate=10)  # a few bytes that would play for half an hour
        self.assertIn("Hz", self.refused("clip.wav"))

    def test_two_channels_or_eight_bits_are_refused(self):
        tone(self.path("stereo.wav"), channels=2)
        tone(self.path("eight.wav"), width=1)
        self.assertIn("one channel of 16 bits", self.refused("stereo.wav"))
        self.assertIn("one channel of 16 bits", self.refused("eight.wav"))

    def test_bytes_hidden_after_the_audio_are_refused(self):
        tone(self.path("clip.wav"))
        with open(self.path("clip.wav"), "ab") as f:
            f.write(b"\x07" * 100000)
        self.assertIn("besides its audio", self.refused("clip.wav"))


class SpeakTest(Folder):
    """scripts/speak.py, which speaks the repo's clips, with a stand-in for its voice model."""

    def test_the_words_come_after_their_pauses_and_every_voice_at_one_volume(self):
        spec = importlib.util.spec_from_file_location("speak", os.path.join(ROOT, "scripts", "speak.py"))
        speak = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(speak)
        said = []

        class Voice:
            sample_rate = 8000

            def generate(self, words, sid, speed):
                said.append((words, sid, speed))
                return SimpleNamespace(samples=[0.1, -0.2] * 2000)  # half a second, and not loud
        with mock.patch.object(speak, "speaker", Voice):
            speak.main(["puck", "0.9", self.path("clip.wav"), "0.5", "One.", "2", "Two.", "1"])
        self.assertEqual(said, [("One.", speak.VOICES["puck"], 0.9), ("Two.", speak.VOICES["puck"], 0.9)])
        with wave.open(self.path("clip.wav")) as w:
            self.assertEqual((w.getframerate(), w.getnframes()), (8000, 8000 * (0.5 + 0.5 + 2 + 0.5 + 1)))
            samples = array.array("h", w.readframes(w.getnframes()))
        heard = [any(samples[i:i + 4000]) for i in range(0, len(samples), 4000)]  # half a second at a time
        self.assertEqual(heard, [False, True, False, False, False, False, True, False, False])
        self.assertEqual(max(abs(s) for s in samples), int(speak.LOUDEST * 32767))
        self.list("clip.wav")
        self.assertIsNone(problem(self.path("clip.wav")))


class CommandLineTest(Folder):
    def run_it(self, *argv, by_path=False):
        how = ["-I", os.path.join(ROOT, "s2t", "clips.py")] if by_path else ["-m", "s2t.clips"]
        return subprocess.run([sys.executable, *how, *argv], cwd=ROOT, capture_output=True, text=True, timeout=60)

    def test_check_passes_the_repos_clips_as_a_module_and_by_its_path_alone(self):
        names = [os.path.join(SERVER, name) for name in sorted(listed(SERVER))]
        for by_path in (False, True):  # the scripts run it by its path, isolated from the folder they are in
            done = self.run_it("check", *names, by_path=by_path)
            self.assertEqual((done.returncode, done.stderr), (0, ""))

    def test_check_fails_with_the_reason_for_each_bad_clip(self):
        tone(self.path("clip.wav"))
        self.list("clip.wav")
        shutil.copy(os.path.join(SERVER, "warmup.wav"), self.path("clip.wav"))
        done = self.run_it("check", self.path("clip.wav"), self.path("stray.wav"), by_path=True)
        self.assertEqual(done.returncode, 1)
        self.assertEqual(len(done.stderr.strip().splitlines()), 2, done.stderr)
        self.assertIn("changed or replaced", done.stderr)

    def test_line_is_what_sha256sum_would_write(self):
        tone(self.path("clip.wav"))
        done = self.run_it("line", self.path("clip.wav"))
        self.assertEqual(done.stdout, f"{sha256(self.path('clip.wav'))}  clip.wav\n")


if __name__ == "__main__":
    unittest.main()
