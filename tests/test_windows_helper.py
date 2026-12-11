"""The Windows helper (one powershell.exe, s2t/sinks/windows.py) answers each request with the request's number, and
a request given up on ends the helper: a late answer can't be taken for the next request's."""
import asyncio
import base64
import os
import re
import shutil
import subprocess
import unittest

from s2t.sinks import windows
from s2t.sinks.windows import POWERSHELL, Windows


def b64(text):
    return base64.b64encode(text.encode()).decode()


class FakeHelper:
    """Stands in for powershell.exe: answers "title" with a window title after `delay` seconds, and "get" with the
    clipboard's text at once."""

    def __init__(self, delay=0.0, stale=None):
        self.delay, self.killed, self.returncode = delay, False, None
        self.stdout = asyncio.StreamReader()
        self.stdin = self
        self.requests = []
        if stale:  # a reply already waiting, to a request this helper never had
            self.stdout.feed_data(stale.encode())

    def write(self, data):
        number, op, arg = (data.decode().strip().split(" ", 2) + [""])[:3]
        self.requests.append(op)
        answer = {"title": "Untitled - Notepad", "get": "what was copied"}[op]
        loop = asyncio.get_running_loop()
        loop.call_later(self.delay if op == "title" else 0, self._answer, f"{number} ok {b64(answer)}\r\n")

    def _answer(self, line):
        if not self.killed:
            self.stdout.feed_data(line.encode())

    async def drain(self):
        pass

    def kill(self):
        self.killed, self.returncode = True, -9


class ProtocolTest(unittest.TestCase):
    def setUp(self):
        self.helpers = []
        self.start = Windows._start

    def tearDown(self):
        Windows._start = self.start

    def helpers_are(self, *helpers):
        """Each start of the helper makes the next of these (FakeHelper's arguments), in the running loop."""
        made = iter(helpers)

        async def start(self_):
            helper = FakeHelper(**next(made))
            self.helpers.append(helper)
            return helper
        Windows._start = start

    def test_a_late_title_is_not_taken_for_the_clipboard(self):
        self.helpers_are({"delay": 0.2}, {})

        async def go():
            w = Windows()
            with self.assertRaises(asyncio.TimeoutError):
                await w._call("title", timeout=0.05)
            text = await w.clipboard()
            await asyncio.sleep(0.3)  # the first helper's answer would have come by now
            return text
        self.assertEqual(asyncio.run(go()), "what was copied")
        first, second = self.helpers
        self.assertTrue(first.killed)  # given up on: ended
        self.assertEqual(second.requests, ["get"])

    def test_a_cancelled_request_ends_the_helper_too(self):
        self.helpers_are({"delay": 0.2}, {})

        async def go():
            w = Windows()
            asking = asyncio.create_task(w.title())
            await asyncio.sleep(0.05)
            asking.cancel()
            await asyncio.gather(asking, return_exceptions=True)
            return await w.clipboard()
        self.assertEqual(asyncio.run(go()), "what was copied")
        self.assertTrue(self.helpers[0].killed)

    def test_a_reply_naming_another_request_is_passed_over(self):
        self.helpers_are({"stale": f"7 ok {b64('Old window title')}\r\n"})

        async def go():
            return await Windows().clipboard()
        self.assertEqual(asyncio.run(go()), "what was copied")

    def test_the_helper_answers_with_the_request_number(self):
        self.assertIn("$id, $op, $arg = $line.Split(' ', 3)", POWERSHELL)
        self.assertEqual(len(re.findall(r'WriteLine\("\$id (?:ok|err) "', POWERSHELL)), 2)


class PasteTest(unittest.TestCase):
    def test_pasting_gives_the_clipboard_back_in_every_format_only_if_still_lent(self):
        paste = POWERSHELL[POWERSHELL.index("'paste' {"):POWERSHELL.index("    [Console]::Out.WriteLine(\"$id ok")]
        self.assertIn("$saved = SaveClipboard", paste)
        self.assertIn("GetClipboardSequenceNumber() -eq $lent", paste)
        self.assertNotIn("GetText", paste)  # not the text alone
        save = POWERSHELL[POWERSHELL.index("function SaveClipboard"):POWERSHELL.index("function Encode")]
        self.assertIn("GetFormats($false)", save)


@unittest.skipUnless(shutil.which("powershell.exe"), "needs Windows PowerShell (WSL)")
class ScriptParsesTest(unittest.TestCase):
    def test_the_helper_script_has_no_syntax_errors(self):
        script = base64.b64encode(POWERSHELL.encode("utf-16-le")).decode()
        check = ("$errors = $null; $src = [Text.Encoding]::Unicode.GetString([Convert]::FromBase64String("
                 "$env:S2T_SCRIPT)); [System.Management.Automation.Language.Parser]::ParseInput($src, [ref]$null, "
                 "[ref]$errors) | Out-Null; $errors.Count; $src.Length; $errors | ForEach-Object { $_.Message }")
        done = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", check],
                              env={**os.environ, "S2T_SCRIPT": script, "WSLENV": "S2T_SCRIPT"},
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.stdout.strip().splitlines()[:2], ["0", str(len(POWERSHELL))], done.stdout)


if __name__ == "__main__":
    unittest.main()
