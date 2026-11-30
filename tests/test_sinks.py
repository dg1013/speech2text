import asyncio
import http.server
import json
import threading
import unittest

from s2t.sinks import http as http_sink
from s2t.sinks import shell
from s2t.sinks.windows import Windows, as_keystrokes, sendkeys


class SendKeysTest(unittest.TestCase):
    def test_special_characters_go_in_braces(self):
        self.assertEqual(sendkeys("a+b (c) {d} 100% ~x [y]\nz"), "a{+}b {(}c{)} {{}d{}} 100{%} {~}x {[}y{]}{ENTER}z")

    def test_long_or_non_ascii_text_is_pasted_instead(self):
        self.assertTrue(as_keystrokes("hello world"))
        self.assertFalse(as_keystrokes("x" * 500))
        self.assertFalse(as_keystrokes("ഇപ്പൊ ഒരു company"))


class BrowserPagesTest(unittest.TestCase):
    def test_pages_found_a_page_shown_and_the_program_a_page_opens_with(self):
        w, calls = Windows(), []

        async def call(op, text="", timeout=30):  # stands in for the powershell.exe helper
            calls.append((op, text))
            return {"pages": "123\t\tfirefox\t2\t1\tBoard · Tracker — Mozilla Firefox\n"
                              "456\t0\tchrome\t5\t0\tBoard · Tracker",
                    "windows": "", "show": "behind"}.get(op, "")
        w._call = call
        pages = asyncio.run(w.pages("Tracker", tabs=True))
        self.assertEqual(pages, [{"handle": 123, "tab": None, "process": "firefox", "rank": 2, "active": True,
                                  "title": "Board · Tracker — Mozilla Firefox"},
                                 {"handle": 456, "tab": 0, "process": "chrome", "rank": 5, "active": False,
                                  "title": "Board · Tracker"}])
        self.assertEqual(asyncio.run(w.browser_windows()), [])
        self.assertFalse(asyncio.run(w.show(pages[1])))
        asyncio.run(w.browse("http://localhost:5173/board", [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                                                             "--app={url}"]))
        asyncio.run(w.browse("http://localhost:5173/"))
        self.assertEqual(calls[1], ("windows", ""))  # every browser window
        self.assertEqual(calls[2:], [("show", "456\t0"),
                                     ("browse", "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe\t"
                                                "--app=http://localhost:5173/board"),
                                     ("browse", "http://localhost:5173/")])


class HttpTest(unittest.TestCase):
    def test_only_this_computer(self):
        for url in ("http://example.com/x", "https://127.0.0.1/x", "http://10.0.0.5:9000/x"):
            with self.assertRaises(ValueError):
                http_sink.local_url(url)
        self.assertEqual(http_sink.local_url("http://localhost:9000/x"), "http://127.0.0.1:9000/x")

    def test_posts_json(self):
        got = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                got.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
                self.send_response(204)
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.handle_request, daemon=True).start()
        status = asyncio.run(http_sink.post(f"http://127.0.0.1:{server.server_port}/speech", {"text": "hello"}))
        server.server_close()
        self.assertEqual((status, got), (204, [{"text": "hello"}]))


class ShellTest(unittest.TestCase):
    def test_text_goes_in_as_an_argument_and_json(self):
        out = asyncio.run(shell.run(["python3", "-c", "import sys, json; print(sys.argv[1], json.load(sys.stdin)['n'])",
                                     "{text}"], "hello; rm -rf /", {"n": 3}))
        self.assertEqual(out, "hello; rm -rf / 3")  # one argument, never a shell command

    def test_a_slow_program_is_stopped(self):
        with self.assertRaises(RuntimeError):
            asyncio.run(shell.run(["sleep", "5"], "", {}, timeout=0.2))


if __name__ == "__main__":
    unittest.main()
