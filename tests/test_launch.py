import asyncio
import os
import tempfile
import unittest

from s2t import launch


class TimesTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "startups.json")

    def test_the_last_five_starts_are_kept_and_the_median_is_the_estimate(self):
        for seconds in (10, 100, 12, 11, 13, 14):
            launch.remember("x", seconds, self.path)
        self.assertEqual(launch.history("x", self.path), [100, 12, 11, 13, 14])
        self.assertEqual(launch.expected("x", self.path), 13)
        self.assertIsNone(launch.expected("y", self.path))

    def test_spans_in_words(self):
        self.assertEqual([launch.span(s) for s in (45, 90, 95, 120, 600)], ["45 s", "1.5 min", "1.6 min", "2 min", "10 min"])

    def test_the_outlook_and_the_heads_up(self):
        self.assertEqual(launch.outlook(20, None, "a minute or two"), "no earlier start to go by (a minute or two)")
        self.assertEqual(launch.outlook(20, 95), "usually 1.6 min, so about 75 s to go")
        self.assertEqual(launch.outlook(100, 95), "usually 1.6 min, so any moment now")
        self.assertEqual(launch.outlook(200, 95), "longer than its usual 1.6 min")
        self.assertEqual(launch.heads_up("x", self.path, "a while"), "its first start here, so no estimate yet (a while)")
        launch.remember("x", 14, self.path)
        self.assertEqual(launch.heads_up("x", self.path), "usually up in about 14 s")


class WatchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = os.path.join(tmp.name, "startups.json")
        self.log = os.path.join(tmp.name, "x.log")
        with open(self.log, "w") as f:
            f.write("loading weights\n\nstarting the server   \n")
        self.notes = []

    def test_progress_lines_with_the_latest_log_line_then_up_and_the_time_remembered(self):
        polls = []

        async def up():
            polls.append(1)
            return len(polls) >= 4

        asyncio.run(launch.watch("x", up, self.notes.append, log=self.log, every=0.01, poll=0.02, path=self.path,
                                 guess="a while"))
        progress = [n for n in self.notes if "so far" in n]
        self.assertTrue(progress and all("no earlier start to go by (a while)" in n
                                         and n.endswith("Latest in its log: starting the server") for n in progress), self.notes)
        self.assertRegex(self.notes[-1], r"^x is up after \d+s$")
        self.assertEqual(len(launch.history("x", self.path)), 1)

    def test_a_program_that_stops_while_starting_is_reported(self):
        class Proc:
            returncode = 3

        async def never():
            return False

        with self.assertRaises(RuntimeError) as caught:
            asyncio.run(launch.watch("x", never, self.notes.append, proc=Proc(), log=self.log, poll=0.01, path=self.path))
        self.assertIn("x stopped while starting (exit 3); see", str(caught.exception))

    def test_a_start_that_takes_too_long_is_given_up(self):
        async def never():
            return False

        with self.assertRaises(RuntimeError) as caught:
            asyncio.run(launch.watch("x", never, self.notes.append, timeout=0, poll=0.01, path=self.path))
        self.assertEqual(str(caught.exception), "x wasn't up after 0s")
        self.assertEqual(launch.history("x", self.path), [])


if __name__ == "__main__":
    unittest.main()
