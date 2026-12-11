import asyncio
import http.server
import json
import os
import signal
import subprocess
import sys
import tempfile
import threading
import unittest

from s2t.sinks.detector import Detector, processes


class StandIn(http.server.BaseHTTPRequestHandler):
    """Enough of the detector's API: health, an upload, a text scan, polling, a batch, the trash, a report, and its
    limit on requests (limited: how many requests to answer 429 first)."""
    seen = []
    polls = 0
    limited = 0

    def log_message(self, *args):
        pass

    def _send(self, code, body, kind="application/json"):
        data = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _limit(self):
        if StandIn.limited:
            StandIn.limited -= 1
            self.send_response(429)
            self.send_header("Retry-After", "0")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return True
        return False

    def do_GET(self):
        if self.path == "/health":
            return self._send(200, {"status": "ok"})
        if self.headers.get("Authorization") != "Bearer admin-key":
            return self._send(401, {"detail": "no key"})
        if self.path == "/v1/batches/batch-2":
            StandIn.polls += 1
            if StandIn.polls < 2:
                return self._send(200, {"id": "batch-2", "finished": False, "items": []})
            return self._send(200, {"id": "batch-2", "finished": True, "items": [  # not in the order sent
                {"id": "p-3", "status": "completed", "result": {"score": 0.04, "label": "human"}},
                {"id": "p-1", "status": "completed", "result": {"score": 0.91, "label": "ai"}},
                {"id": "p-2", "status": "failed", "result": None}]})
        if self.path.startswith("/v1/scans/"):
            StandIn.polls += 1
            if StandIn.polls < 2:
                return self._send(200, {"id": "scan-1", "status": "running"})
            return self._send(200, {"id": "scan-1", "status": "completed", "word_count": 120, "result": {
                "score": 0.93, "label": "ai", "score_type": "ai_intervention",
                "thresholds": {"human_below": 0.2, "ai_at_or_above": 0.8},
                "segments": [{"start": 0, "end": 10, "score": 0.9, "label": "ai"},
                             {"start": 10, "end": 20, "score": 0.1, "label": "human"},
                             {"start": 20, "end": 30, "score": 0.95, "label": "ai"}]}})
        if self.path.startswith("/v1/reports/scan-1?format=pdf"):
            return self._send(200, b"%PDF-1.4 stand-in", "application/pdf")
        self._send(404, {"detail": "no"})

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        StandIn.seen.append((self.path, self.headers.get("Content-Type", ""), body))
        if self.headers.get("Authorization") != "Bearer admin-key":
            return self._send(401, {"detail": "no key"})
        if self._limit():
            return
        if self.path == "/v1/batches":
            docs = json.loads(body)["documents"]
            return self._send(202, {"id": "batch-2", "items": [{"id": f"p-{i}", "status": "queued"}
                                                               for i in range(1, len(docs) + 1)]})
        if self.path == "/v1/uploads":
            return self._send(202, {"id": "batch-1", "items": [{"id": "scan-1", "status": "queued"}], "errors": []})
        if self.path == "/v1/scans":
            return self._send(202, {"id": "scan-1", "status": "queued"})
        self._send(404, {"detail": "no"})

    def do_DELETE(self):
        StandIn.seen.append((self.path, "", b""))
        self._send(200, {"deleted": True, "recoverable": True})


class DetectorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = http.server.HTTPServer(("127.0.0.1", 0), StandIn)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.folder = tempfile.TemporaryDirectory()
        cls.key = os.path.join(cls.folder.name, "admin.key")
        with open(cls.key, "w") as f:
            f.write("admin-key\n")

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.folder.cleanup()

    def setUp(self):
        StandIn.seen, StandIn.polls, StandIn.limited = [], 0, 0
        self.d = Detector({"url": f"http://127.0.0.1:{self.server.server_address[1]}", "key_file": self.key})

    def test_a_file_goes_up_as_a_document_and_the_verdict_comes_back(self):
        path = os.path.join(self.folder.name, "essay.md")
        with open(path, "w") as f:
            f.write("# Essay\n\n" + "word " * 60)
        scan = asyncio.run(self.run_file(path))
        route, kind, body = StandIn.seen[0]
        self.assertEqual(route, "/v1/uploads")
        self.assertTrue(kind.startswith("multipart/form-data; boundary="))
        self.assertIn(b'filename="essay.md"', body)
        self.assertIn(b"# Essay", body)
        self.assertEqual(Detector.verdict(scan), "AI score 0.93: likely AI-written (human below 0.2, AI at or above 0.8); "
                                                 "2 of 3 chunks flagged; 120 words")  # EditLens: chunks, not sentences
        one = {"word_count": 110, "result": {"score": 0.47, "label": "ai_assisted",
                                             "segments": [{"start": 0, "end": 5, "score": 0.47, "label": "ai_assisted"}]}}
        self.assertEqual(Detector.verdict(one), "AI score 0.47: between the thresholds (AI-assisted); 110 words")

    async def run_file(self, path):
        scan_id = await self.d.scan_file(path)
        return await self.d.wait(scan_id, timeout=10)

    def test_text_needs_fifty_words(self):
        with self.assertRaises(RuntimeError):
            asyncio.run(self.d.scan_text("too short", "clipboard"))
        scan_id = asyncio.run(self.d.scan_text("word " * 50, "the clipboard"))
        self.assertEqual(scan_id, "scan-1")
        self.assertEqual(json.loads(StandIn.seen[0][2])["title"], "the clipboard")

    def test_the_report_is_saved(self):
        path = os.path.join(self.folder.name, "essay.md.ai-check.pdf")
        asyncio.run(self.d.report("scan-1", path))
        with open(path, "rb") as f:
            self.assertTrue(f.read().startswith(b"%PDF"))

    def test_only_this_computer(self):
        with self.assertRaises(ValueError):
            asyncio.run(Detector({"url": "http://10.0.0.5:8002", "key_file": self.key}).up())
        self.assertFalse(asyncio.run(Detector({"url": "http://127.0.0.1:9", "key_file": self.key}).up()))

    def test_a_missing_key_is_explained(self):
        d = Detector({"url": self.d.url, "key_file": os.path.join(self.folder.name, "nope.key")})
        with self.assertRaises(RuntimeError) as caught:
            asyncio.run(d.scan_text("word " * 50, "x"))
        self.assertIn("admin key", str(caught.exception))

    def test_the_passages_go_in_one_batch_and_come_back_in_the_texts_order(self):
        text = "\n\n".join(" ".join(f"w{p}x{i}" for i in range(100)) + "." for p in range(3))  # 3 paragraphs
        scan = {"title": "essay.md", "text": text, "model": {"id": "model-1"},
                "result": {"score": 0.5, "label": "ai_assisted"}}
        parts, ids = asyncio.run(self.d.score_passages(scan))
        (route, _, body), = [s for s in StandIn.seen if s[0] == "/v1/batches"]
        docs = json.loads(body)["documents"]
        self.assertEqual([d["title"] for d in docs], [f"essay.md \u00b7 passage {i} of 3" for i in (1, 2, 3)])
        self.assertEqual({d["model_id"] for d in docs}, {"model-1"})  # the scan's own model, not today's default
        self.assertEqual([text[p["start"]:p["end"]] for p in parts], text.split("\n\n"))
        self.assertEqual([(p["score"], p["label"], p["words"]) for p in parts],
                         [(0.91, "ai", 100), (None, None, 100), (0.04, "human", 100)])  # passage 2 failed
        self.assertEqual(ids, ["p-1", "p-2", "p-3"])

    def test_a_short_text_is_one_passage_with_its_own_score(self):
        scan = {"title": "x", "text": "word " * 60, "model": {"id": "m"}, "result": {"score": 0.4, "label": "ai_assisted"}}
        parts, ids = asyncio.run(self.d.score_passages(scan))
        self.assertEqual(([(p["score"], p["words"]) for p in parts], ids), ([(0.4, 60)], []))
        self.assertEqual(StandIn.seen, [])  # no batch

    def test_the_passages_go_to_the_trash(self):
        asyncio.run(self.d.trash(["p-1", "p-2"], pace=0))
        self.assertEqual([s[0] for s in StandIn.seen], ["/v1/scans/p-1", "/v1/scans/p-2"])

    def test_too_many_requests_is_waited_out(self):
        StandIn.limited = 1
        self.assertEqual(asyncio.run(self.d.scan_text("word " * 50, "x")), "scan-1")
        self.assertEqual([s[0] for s in StandIn.seen], ["/v1/scans", "/v1/scans"])

    def test_the_verdict_counts_the_passages(self):
        parts = [{"words": 100, "label": "human", "score": 0.1}, {"words": 60, "label": "ai_assisted", "score": 0.4},
                 {"words": 40, "label": "ai", "score": 0.9}, {"words": 50, "label": None, "score": None}]
        scan = {"word_count": 250, "result": {"score": 0.47, "label": "ai_assisted",
                                              "segments": [{"label": "ai"}, {"label": "human"}]}}
        self.assertEqual(Detector.verdict(scan, parts), "AI score 0.47: between the thresholds (AI-assisted); passages: "
                         "1 human-written, 1 AI-assisted, 1 AI-generated (50 % of the words AI-assisted or "
                         "AI-generated); 250 words")

    def scan_to_draw(self):
        text = "\n\n".join(f"Paragraph {p}: " + "the quick brown fox jumps over the lazy dog " * 12 for p in range(3))
        parts = [{"start": s, "end": s + len(t), "words": len(t.split()), "score": score, "label": label}
                 for (s, t), (score, label) in zip(
                     [(text.index(t), t) for t in text.split("\n\n")],
                     [(0.05, "human"), (0.45, "ai_assisted"), (None, None)])]
        scan = {"title": "fox.md", "text": text, "created_at": "2026-10-24T20:00:00+00:00", "word_count": len(text.split()),
                "model": {"name": "EditLens", "model_id": "DarrenJiaImbue/editlens-qwen3-4b-merged-v3"},
                "result": {"score": 0.3, "label": "ai_assisted", "thresholds": {"human_below": 0.2, "ai_at_or_above": 0.8}}}
        return scan, parts

    def test_a_report_that_cant_be_drawn_says_why(self):
        d = Detector({"url": self.d.url, "key_file": self.key, "python": "/bin/false"})
        scan, parts = self.scan_to_draw()
        with self.assertRaises(RuntimeError) as caught:
            asyncio.run(d.write_report(scan, parts, os.path.join(self.folder.name, "x.pdf")))
        self.assertIn("drawing the report failed", str(caught.exception))

    def test_its_python_and_key_are_in_its_folder_unless_the_settings_name_them(self):
        d = Detector({"dir": "/srv/detector"})
        self.assertEqual((d.python, d.key_file), ("/srv/detector/.venv/bin/python", "/srv/detector/.data/admin.key"))
        self.assertEqual(Detector({"dir": "/srv/detector", "python": "/opt/py"}).python, "/opt/py")
        unset = Detector({})  # no folder in the settings: it says so instead of guessing one
        self.assertEqual((unset.dir, unset.python, unset.key_file), (None, None, None))
        with self.assertRaises(RuntimeError) as caught:
            unset.key()
        self.assertIn("detector: dir: in local.yaml", str(caught.exception))

    def test_the_report_is_drawn_by_the_detectors_python(self):
        python = os.environ.get("S2T_REPORT_PYTHON")  # the tests read no local.yaml, so no detector folder is known
        if not python or not os.path.exists(python) or subprocess.run(
                [python, "-I", "-c", "import reportlab"], capture_output=True).returncode:
            self.skipTest("no Python with reportlab: S2T_REPORT_PYTHON names one, such as the detector's own")
        d = Detector({"url": self.d.url, "key_file": self.key, "python": python})
        scan, parts = self.scan_to_draw()
        path = os.path.join(self.folder.name, "fox.md.ai-check.pdf")
        asyncio.run(d.write_report(scan, parts, path, name="fox.md"))
        with open(path, "rb") as f:
            pdf = f.read()
        self.assertTrue(pdf.startswith(b"%PDF"))
        self.assertGreaterEqual(pdf.count(b"/Type /Page\n"), 2)  # the summary, then the passages

    def test_stop_ends_the_backend_this_scribe_started_and_one_started_elsewhere(self):
        port = 59997  # never the real detector's 8002
        d = Detector({"url": f"http://127.0.0.1:{port}", "key_file": self.key})
        serve = [sys.executable, "-c", "import time; time.sleep(60)", "detector_backend", "serve", "--port",
                 str(port)]  # stand-ins with the backend's command line
        elsewhere = subprocess.Popen(serve)

        async def go():
            d._proc = await asyncio.create_subprocess_exec(*serve, start_new_session=True)
            self.assertEqual(sorted(processes(port)), sorted([elsewhere.pid, d._proc.pid]))
            return await d.stop(timeout=5), await d.stop()
        try:
            self.assertEqual(asyncio.run(go()), (True, False))  # the second time, nothing is left to stop
            self.assertIsNone(d._proc)
            self.assertEqual(elsewhere.wait(5), -signal.SIGTERM)
        finally:
            elsewhere.kill()


if __name__ == "__main__":
    unittest.main()


class Redirecting(http.server.BaseHTTPRequestHandler):
    """A server on this computer that redirects: /away to another address, /moved to its own /health."""
    target = None  # the other server's address
    seen = []  # (path, Authorization) of every request

    def do_GET(self):
        Redirecting.seen.append((self.path, self.headers.get("Authorization")))
        if self.path.startswith("/away"):
            self.send_response(307)
            self.send_header("Location", f"{Redirecting.target}/v1/stolen")
        elif self.path.startswith("/moved"):
            self.send_response(302)
            self.send_header("Location", "/health")
        else:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status": "ok"}')
            return
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_POST = do_GET

    def log_message(self, *args):
        pass


class RedirectTest(unittest.TestCase):
    """A redirect is followed only to the address the detector was asked at: its key never goes anywhere else."""

    def setUp(self):
        Redirecting.seen = []
        self.servers = []
        for host in ("127.0.0.1", "127.0.0.2"):  # the second: another address, on this computer only for the test
            server = http.server.ThreadingHTTPServer((host, 0), Redirecting)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.servers.append(server)
        here, there = self.servers
        Redirecting.target = f"http://127.0.0.2:{there.server_address[1]}"
        self.tmp = tempfile.TemporaryDirectory()
        key = os.path.join(self.tmp.name, "admin.key")
        with open(key, "w", encoding="utf-8") as f:
            f.write("not-a-real-key\n")
        self.detector = Detector({"url": f"http://127.0.0.1:{here.server_address[1]}", "key_file": key})

    def tearDown(self):
        for server in self.servers:
            server.shutdown()
            server.server_close()
        self.tmp.cleanup()

    def test_a_redirect_elsewhere_is_refused_and_the_key_stays(self):
        for method in ("GET", "POST"):
            with self.assertRaises(OSError) as refused:
                self.detector._request(method, "/away", body={} if method == "POST" else None)
            self.assertIn("isn't followed", str(refused.exception))
        self.assertEqual([path for path, _ in Redirecting.seen], ["/away", "/away"])  # nothing reached the other
        self.assertTrue(all(auth == "Bearer not-a-real-key" for _, auth in Redirecting.seen))

    def test_a_redirect_to_the_same_address_is_followed(self):
        self.assertEqual(self.detector._request("GET", "/moved"), {"status": "ok"})
        self.assertEqual(Redirecting.seen, [("/moved", "Bearer not-a-real-key"), ("/health", "Bearer not-a-real-key")])
