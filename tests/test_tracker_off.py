"""Without the tracker's settings (a fresh checkout has no local.yaml) the scribe never asks a tracker anything; the
files and windows its slot checks look at are kept all the same."""
import asyncio
import unittest

from s2t.commands import EXAMPLE, load
from s2t.dispatch import Dispatcher
from test_commands import FakeScribe, FakeWindows


class FakeJobs:
    def __init__(self):
        self.asked = []
        self.url, self.starting = "http://127.0.0.1:8000", False

    async def up(self):
        self.asked.append("up")
        return True

    async def companies(self):
        self.asked.append("companies")
        return []

    async def all_applications(self, archived=False):
        self.asked.append("applications")
        return []


class Listed(FakeWindows):
    def __init__(self):
        super().__init__()
        self.listed = 0

    async def list(self):
        self.listed += 1
        return self.windows


class TrackerOffTest(unittest.TestCase):
    def watch(self, config, grammar):
        d = Dispatcher(config, grammar, FakeScribe())
        d.jobs, d.windows = FakeJobs(), Listed()
        scans = []
        d.files.scan = lambda: scans.append(1)

        async def go():
            await d.watch_companies()
            await asyncio.sleep(0.05)  # the first scan and listing, done
            d._companies_at = d.files.scanned_at = d._windows_at = float("-inf")  # all of it old: fetched again
            d._world()
            await asyncio.sleep(0.05)
        asyncio.run(go())
        return d, scans

    def test_a_fresh_checkout_never_asks_a_tracker(self):
        config, grammar = load()  # actions.yaml alone: no local.yaml, so no tracker: section
        self.assertNotIn("tracker", config)
        d, scans = self.watch(config, grammar)
        self.assertEqual(d.jobs.asked, [])
        self.assertEqual((len(scans), d.windows.listed), (2, 2))  # the first look, and again once old

    def test_with_its_settings_the_tracker_is_asked(self):
        config, grammar = load(local=EXAMPLE)
        d, _ = self.watch(config, grammar)
        self.assertEqual(d.jobs.asked.count("up"), 2)


if __name__ == "__main__":
    unittest.main()
