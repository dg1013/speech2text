import asyncio
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest

from s2t.live_server import LiveServer, serving

STAND_IN = """
import http.server, json, os, time
time.sleep(1)  # loading
class Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        body = json.dumps({"status": "ok", "ready": True}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
    def log_message(self, *args):
        pass
http.server.HTTPServer((os.environ["HOST"], int(os.environ["PORT"])), Health).serve_forever()
"""


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LiveServerTest(unittest.TestCase):
    def setUp(self):
        self.port, self.notes = free_port(), []
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.log = os.path.join(folder.name, "live-server.log")

    def server(self, code=STAND_IN, url=None):
        return LiveServer(url or f"ws://127.0.0.1:{self.port}/asr", command=[sys.executable, "-c", code], log=self.log)

    def test_starts_one_when_none_answers_and_stops_it(self):
        async def go():
            server = self.server()
            server.ensure(self.notes.append)
            self.assertTrue(server.loading)
            await asyncio.wait_for(server.loaded(), 20)
            self.assertTrue(server.started and await server.ready())
            pid = server._proc.pid
            await server.stop()
            self.assertFalse(server.started)
            return pid
        pid = asyncio.run(go())
        self.assertFalse(os.path.exists(f"/proc/{pid}"))
        self.assertTrue(self.notes[0].startswith("starting the live server"), self.notes)
        self.assertRegex(self.notes[1], r"^the live server is up after \d+s$")
        self.assertEqual(len(self.notes), 2)  # stopping it on purpose isn't news
        with open(self.log) as log:
            self.assertIn("the scribe starts", log.read())

    def test_a_server_already_up_is_left_alone(self):
        async def go():
            first, second = self.server(), self.server()
            first.ensure(self.notes.append)
            await first.loaded()
            second.ensure(self.notes.append)
            await second.loaded()
            self.assertFalse(second.started)
            await second.stop()  # not its server: still running
            self.assertTrue(first.started)
            await first.stop()
        asyncio.run(go())

    def test_a_server_that_stops_while_loading_is_reported(self):
        async def go():
            server = self.server("import sys; sys.exit(3)")
            server.ensure(self.notes.append)
            await asyncio.wait_for(server.loaded(), 20)
            await asyncio.wait_for(server._task, 5)
        asyncio.run(go())
        self.assertTrue(self.notes[-1].startswith("the live server stopped (exit 3"), self.notes)

    def test_another_computer_is_never_started(self):
        async def go():
            server = self.server(url="ws://192.0.2.20:8001/asr")
            server.ensure(self.notes.append)
            self.assertFalse(server.loading or server.started)
        asyncio.run(go())

    def test_a_loading_server_is_seen_by_its_command_line(self):
        loading = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "wlk", "serve", "--port",
                                    str(self.port)])
        try:
            for _ in range(50):
                if serving(self.port):
                    break
                time.sleep(0.05)
            self.assertTrue(serving(self.port))
            self.assertFalse(serving(self.port + 1))
        finally:
            loading.kill()
            loading.wait()


if __name__ == "__main__":
    unittest.main()
