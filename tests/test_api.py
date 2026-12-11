"""The scribe's control API lets programs on this computer in and keeps web pages out (s2t/guard.py)."""
import unittest

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from s2t import api

PORT = 8765
LOCAL = f"http://127.0.0.1:{PORT}"
STREAM = f"ws://127.0.0.1:{PORT}/stream"
HEADER = {"X-S2T": "1"}


class FakeDispatch:
    def __init__(self):
        self.dictation = False

    def set_dictation(self, on):
        self.dictation = on


class FakeScribe:
    def __init__(self):
        self.recording = False
        self.dispatch = FakeDispatch()
        self.recent = [{"start": 0.0, "end": 1.0, "speaker": 1, "text": " Hello."}]
        self.subscribers = set()
        self.stops = 0

    def status(self):
        return {"recording": self.recording, "dictation": self.dispatch.dictation}

    async def start(self):
        self.recording = True

    async def stop(self, why):
        self.recording = False

    def later(self, coro):
        self.stops += 1
        coro.close()


class ControlApiTest(unittest.TestCase):
    def setUp(self):
        self.scribe = FakeScribe()
        self.app = api.build(self.scribe, PORT)
        self.client = TestClient(self.app, base_url=LOCAL)

    # --- programs on this computer ---

    def test_the_hotkey_toggles_recording_with_its_header(self):
        self.assertTrue(self.client.post("/toggle", headers=HEADER).json()["recording"])
        self.assertFalse(self.client.post("/toggle", headers=HEADER).json()["recording"])
        self.assertEqual(self.scribe.stops, 1)

    def test_localhost_is_this_computer_too(self):
        client = TestClient(self.app, base_url=f"http://localhost:{PORT}")
        self.assertEqual(client.post("/start", headers=HEADER).status_code, 200)
        self.assertEqual(client.get("/status").json(), {"recording": True, "dictation": False})

    def test_reading_needs_no_header(self):
        self.assertEqual(self.client.get("/status").status_code, 200)
        self.assertEqual(self.client.get("/last").json()[0]["text"], " Hello.")

    def test_dictation_mode_is_set_with_the_header(self):
        self.assertTrue(self.client.post("/mode", params={"dictation": "true"}, headers=HEADER).json()["dictation"])

    def test_a_program_streams_without_an_origin(self):
        with self.client.websocket_connect(STREAM) as ws:
            (queue,) = self.scribe.subscribers
            queue.put_nowait({"type": "segment", "text": " Hi."})
            self.assertEqual(ws.receive_json(), {"type": "segment", "text": " Hi."})

    def test_the_servers_own_origin_may_stream(self):
        with self.client.websocket_connect(STREAM, headers={"Origin": LOCAL}):
            self.assertEqual(len(self.scribe.subscribers), 1)

    # --- web pages, and requests addressed elsewhere ---

    def test_a_change_without_the_header_is_refused(self):
        for path in ("/start", "/stop", "/toggle", "/mode?dictation=true"):
            response = self.client.post(path)
            self.assertEqual(response.status_code, 403, path)
            self.assertIn("X-S2T", response.json()["detail"])
        self.assertEqual((self.scribe.recording, self.scribe.stops, self.scribe.dispatch.dictation), (False, 0, False))

    def test_another_web_page_is_refused_even_with_the_header(self):
        evil = {**HEADER, "Origin": "https://example.com"}
        self.assertEqual(self.client.post("/toggle", headers=evil).status_code, 403)
        self.assertEqual(self.client.get("/last", headers={"Origin": "https://example.com"}).status_code, 403)
        self.assertEqual(self.client.post("/toggle", headers={**HEADER, "Origin": "null"}).status_code, 403)
        self.assertFalse(self.scribe.recording)

    def test_a_request_naming_another_host_is_refused(self):
        for base in ("http://rebound.example:8765", "http://127.0.0.1:9999", "http://testserver"):
            client = TestClient(self.app, base_url=base)
            self.assertEqual(client.get("/status").status_code, 403, base)
            self.assertEqual(client.post("/toggle", headers=HEADER).status_code, 403, base)
        self.assertFalse(self.scribe.recording)

    def test_a_web_page_cannot_open_the_stream(self):
        for headers in ({"Origin": "https://example.com"}, {"Origin": "null"}):
            with self.assertRaises(WebSocketDisconnect) as refused:
                with self.client.websocket_connect(STREAM, headers=headers):
                    pass
            self.assertEqual(refused.exception.code, 1008)
        self.assertEqual(self.scribe.subscribers, set())

    def test_the_stream_addressed_to_another_host_is_refused(self):
        client = TestClient(self.app, base_url="http://rebound.example:8765")
        with self.assertRaises(WebSocketDisconnect):
            with client.websocket_connect("ws://rebound.example:8765/stream"):
                pass
        self.assertEqual(self.scribe.subscribers, set())


class ToggleScriptTest(unittest.TestCase):
    def test_the_hotkey_sends_the_header(self):
        with open(api.__file__.replace("s2t/api.py", "scripts/win/s2t-toggle.ps1"), encoding="utf-8") as f:
            script = f.read()
        self.assertIn("'X-S2T' = '1'", script)


if __name__ == "__main__":
    unittest.main()
