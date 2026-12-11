"""The AI-text detector for "computer, check the file for AI": Open Text Detector, someone else's project
(https://opentextdetector.com, Apache-2.0), whose FastAPI backend runs on this computer (detector: dir: in
local.yaml). A file goes up as a document (POST /v1/uploads: text, Markdown, CSV, RTF, DOCX, text PDF, 20 MiB at
most), text as a scan (POST /v1/scans: 50 words at least); the scan is polled until it completes, and the verdict is
read from its result: a score from 0 to 1 and the label the workspace's thresholds give it ("human" below the lower
one, "ai" at or above the upper one, "ai_assisted" between). Which parts of the text are which: the model (EditLens)
scores chunks of about 1000 tokens, so the text is cut into passages of about 100 words that are scored one by one, as
a batch (POST /v1/batches, then GET /v1/batches/{id}), and moved to the detector's trash afterwards, so its history
keeps one scan per check. The report (s2t/sinks/ai_report.py) marks each passage; the detector's own Python draws it,
since its environment has reportlab. If that fails, the report is the detector's own (GET
/v1/reports/{id}?format=pdf), which has the whole text's score only.

The API takes 120 requests a minute for a key: polling is a request a second or two, the trash one a second, and
a "too many requests" answer is waited out.

The backend answers on 127.0.0.1:8002 (its own default, 8000, is the tracker's), loopback only, as for the
http action; its admin key is read from backend/.data/admin.key, a local file, and sent as a bearer token. start()
runs the start command in the backend folder through a login shell (which has uv on its path), its log going to
~/.cache/s2t/detector.log. The first scan after a start loads the model, which takes a minute or two and then holds
about 8 GB of GPU memory until the backend stops: stop() ends it, whoever started it. The scribe starts it, without
asking, when a check finds it down, and stops it once each check is done.
"""
import asyncio
import json
import mimetypes
import os
import signal
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from s2t import launch
from s2t.sinks import ai_report
from s2t.sinks.http import local_opener, local_url

REPORTER = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ai_report.py")
LOGS = os.path.expanduser("~/.cache/s2t")
LOG = os.path.join(LOGS, "detector.log")
NAME = "the AI-text detector"
UNSET = "the AI-text detector's folder isn't set: give it as detector: dir: in local.yaml"
GUESS = "a few seconds; the first scan then loads the model, which takes a minute or two"
LABELS = {"human": "likely human-written", "ai": "likely AI-written", "ai_assisted": "between the thresholds (AI-assisted)",
          "uncertain": "uncertain", "ai_evidence": "AI evidence found", "below_threshold": "no AI evidence found",
          "low_evidence": "little AI evidence"}
FLAGGED = {"ai", "ai_evidence"}
MINIMUM_WORDS = 50
MODULE = "detector_backend"  # the backend's Python module, in its processes' command lines (detector: module:)


class Detector:
    def __init__(self, conf):
        self.url = conf.get("url", "http://127.0.0.1:8002").rstrip("/")
        self.port = urllib.parse.urlsplit(self.url).port or 80
        self.dir = os.path.expanduser(conf["dir"]) if conf.get("dir") else None  # local.yaml's detector: dir:
        self.module = conf.get("module", MODULE)  # local.yaml's detector: module:
        self.start_command = conf.get("start", f"uv run python -m {self.module} serve --port {self.port}")
        self.key_file = self._in_dir(conf.get("key_file"), ".data", "admin.key")
        self.model_id = conf.get("model")  # None: the workspace's default model
        self.python = self._in_dir(conf.get("python"), ".venv", "bin", "python")
        self.starting = False
        self._proc = None
        self._opener = local_opener()  # never through a proxy

    def _in_dir(self, given, *parts):
        """A file the settings name, else that file in the backend's folder; None when neither is set."""
        if given:
            return os.path.expanduser(given)
        return os.path.join(self.dir, *parts) if self.dir else None

    def key(self):
        if not self.key_file:
            raise RuntimeError(UNSET)
        try:
            with open(self.key_file, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            raise RuntimeError(f"the detector's admin key isn't at {self.key_file} (start the backend once; it "
                               "writes the key)") from None

    def _request(self, method, path, body=None, params=None, files=None, fields=None, raw=False, timeout=60):
        url = f"{local_url(self.url)}{path}" + ("?" + urllib.parse.urlencode(params) if params else "")
        headers = {} if path == "/health" else {"Authorization": f"Bearer {self.key()}"}
        data = None
        if files:
            boundary = uuid.uuid4().hex
            parts = []
            for name, value in (fields or {}).items():
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())
            for field, filename, content, kind in files:
                parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{filename}"'
                             f"\r\nContent-Type: {kind}\r\n\r\n".encode() + content + b"\r\n")
            data = b"".join(parts) + f"--{boundary}--\r\n".encode()
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        for tries_left in (2, 1, 0):
            request = urllib.request.Request(url, data=data, method=method, headers=headers)
            try:
                with self._opener.open(request, timeout=timeout) as response:
                    content = response.read()
                break
            except urllib.error.HTTPError as e:
                if e.code == 429 and tries_left:  # over the key's requests a minute: wait as long as it says
                    e.close()
                    time.sleep(min(60.0, float(e.headers.get("Retry-After") or 30)))
                    continue
                detail = e.read().decode(errors="replace")[:300]
                try:
                    detail = json.loads(detail).get("detail", detail)
                except (ValueError, AttributeError):
                    pass
                raise RuntimeError(f"the detector answered {e.code}: {detail}") from None
        if raw:
            return content
        return json.loads(content) if content else None

    async def _call(self, *args, **kwargs):
        return await asyncio.to_thread(self._request, *args, **kwargs)

    # --- the backend ---

    async def up(self):
        local_url(self.url)  # a detector off this computer is refused, not taken for one that isn't running
        try:
            return (await self._call("GET", "/health", timeout=5) or {}).get("status") == "ok"
        except (OSError, RuntimeError, ValueError):
            return False

    async def start(self, note, timeout=600):
        """Run the start command in the backend's folder and wait until it answers, with a progress line every few
        seconds (s2t/launch.py)."""
        if not self.dir:
            raise RuntimeError(UNSET)
        os.makedirs(LOGS, exist_ok=True)
        self.starting = True
        try:
            with open(LOG, "ab") as log:
                self._proc = await asyncio.create_subprocess_exec(
                    "bash", "-lc", self.start_command, cwd=self.dir, stdin=asyncio.subprocess.DEVNULL, stdout=log,
                    stderr=log, start_new_session=True)
            note(f"starting the AI-text detector ({self.start_command} in {self.dir}; log: ~/.cache/s2t/detector.log); "
                 f"{launch.heads_up(NAME, guess=GUESS)}")
            await launch.watch(NAME, self.up, note, proc=self._proc, log=LOG, timeout=timeout, guess=GUESS)
        finally:
            self.starting = False

    @property
    def started(self):
        """True while a backend this scribe started is running."""
        return self._proc is not None and self._proc.returncode is None

    async def stop(self, timeout=20):
        """Stop the backend, and with it the GPU memory its model holds: the one this scribe started (its process
        group) and any other serving this port (its processes, found by their command lines). True if one was
        running."""
        ours = self._proc if self.started else None
        pids = processes(self.port, self.module)
        if not ours and not pids:
            return False

        def left():
            return ours is not None and ours.returncode is None or any(alive(pid) for pid in pids)

        for sig, wait in ((signal.SIGTERM, timeout), (signal.SIGKILL, 5)):  # SIGKILL for what outlasts SIGTERM
            if ours:
                kill(ours.pid, sig, group=True)
            for pid in pids:
                kill(pid, sig)
            deadline = time.monotonic() + wait
            while left() and time.monotonic() < deadline:
                await asyncio.sleep(0.2)
            if not left():
                break
        else:
            raise RuntimeError(f"the detector on port {self.port} was still running after SIGKILL")
        self._proc = None
        return True

    # --- scans ---

    async def scan_file(self, path):
        """Upload the file as a document; the scan's id."""
        with open(path, "rb") as f:
            content = f.read()
        name = os.path.basename(path)
        kind = mimetypes.guess_type(name)[0] or "application/octet-stream"
        fields = {"model_id": self.model_id} if self.model_id else {}
        batch = await self._call("POST", "/v1/uploads", files=[("files", name, content, kind)], fields=fields,
                                 timeout=120)
        if not batch.get("items"):
            errors = "; ".join(e.get("error", "?") for e in batch.get("errors", [])) or "no scan was made"
            raise RuntimeError(f"the detector didn't take {name}: {errors}")
        return batch["items"][0]["id"]

    async def scan_text(self, text, title):
        """Scan the text (50 words at least); the scan's id."""
        if len(text.split()) < MINIMUM_WORDS:
            raise RuntimeError(f"the detector needs at least {MINIMUM_WORDS} words; this is {len(text.split())}")
        body = {"text": text, "title": title[:200]}
        if self.model_id:
            body["model_id"] = self.model_id
        return (await self._call("POST", "/v1/scans", body))["id"]

    async def wait(self, scan_id, note=None, timeout=900):
        """The scan once it has completed; a RuntimeError if it failed or was cancelled."""
        t0, told = time.monotonic(), False
        while True:
            scan = await self._call("GET", f"/v1/scans/{scan_id}")
            status = scan.get("status")
            if status == "completed":
                return scan
            if status in ("failed", "cancelled"):
                raise RuntimeError(f"the scan {status}: {scan.get('error') or 'no reason given'}")
            if time.monotonic() - t0 > timeout:
                raise RuntimeError(f"the scan wasn't done after {timeout}s (status {status})")
            if note and not told and time.monotonic() - t0 > 20:
                note("the detector is still working (its first scan loads the model, a minute or two)")
                told = True
            await asyncio.sleep(2)

    async def score_passages(self, scan, note=None, timeout=600):
        """(passages, their scans' ids): the completed scan's text cut into passages (s2t/sinks/ai_report.py),
        each scored on its own with the scan's model, in one batch: [{start, end, words, score, label}] in the
        text's order, score and label None where a passage's scan failed. A text too short to cut is one passage
        with the scan's own score, and no scans of its own."""
        text, result = scan.get("text") or "", scan.get("result") or {}
        spans = ai_report.passages(text)
        if len(spans) <= 1:
            return [part(text, s, e, result.get("score"), result.get("label")) for s, e in spans], []
        title = (scan.get("title") or "text")[:150]
        model = {"model_id": scan["model"]["id"]} if (scan.get("model") or {}).get("id") else {}
        docs = [{"text": text[s:e], "title": f"{title} · passage {i} of {len(spans)}", **model}
                for i, (s, e) in enumerate(spans, 1)]
        if note:
            note(f"scoring the text in {len(spans)} passages of about {ai_report.TARGET_WORDS} words, one by one")
        batch = await self._call("POST", "/v1/batches", {"documents": docs}, timeout=120)
        ids = [item["id"] for item in batch["items"]]  # in the order sent
        t0 = time.monotonic()
        while not (state := await self._call("GET", f"/v1/batches/{batch['id']}")).get("finished"):
            if time.monotonic() - t0 > timeout:  # their scans stay in the detector's history
                raise RuntimeError(f"the passages weren't scored after {timeout}s")
            await asyncio.sleep(1)
        done = {item["id"]: item.get("result") or {} for item in state["items"] if item.get("status") == "completed"}
        return [part(text, s, e, done.get(i, {}).get("score"), done.get(i, {}).get("label"))
                for (s, e), i in zip(spans, ids)], ids

    async def trash(self, ids, pace=1.0):
        """Move scans to the detector's trash (it keeps them there, restorable), one a second: the scribe's own
        requests share the key's 120 a minute."""
        for i in ids:
            try:
                await self._call("DELETE", f"/v1/scans/{i}")
            except (OSError, RuntimeError):
                pass  # gone already, or the detector stopped: it stays in the history
            await asyncio.sleep(pace)

    async def write_report(self, scan, passages, path, name=None, timeout=120):
        """The report with each passage marked (s2t/sinks/ai_report.py), drawn to path by the detector's own
        Python, whose environment has reportlab."""
        result, model = scan.get("result") or {}, scan.get("model") or {}
        thresholds = result.get("thresholds") or {}
        if not {"human_below", "ai_at_or_above"} <= thresholds.keys():  # a model with other kinds of labels
            thresholds = {"human_below": model.get("lower_threshold", 0.2),
                          "ai_at_or_above": model.get("upper_threshold", 0.8)}
        report = {"name": name or scan.get("title") or os.path.basename(path), "checked": scan.get("created_at"),
                  "model": model.get("name"), "model_id": model.get("model_id"), "words": scan.get("word_count"),
                  "score": result.get("score"), "label": result.get("label"), "thresholds": thresholds,
                  "text": scan.get("text") or "", "passages": passages}
        if not self.python:
            raise RuntimeError(UNSET)
        proc = await asyncio.create_subprocess_exec(self.python, "-I", REPORTER, path, stdin=asyncio.subprocess.PIPE,
                                                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE)
        try:
            _, err = await asyncio.wait_for(proc.communicate(json.dumps(report).encode()), timeout)
        except asyncio.TimeoutError:
            proc.kill()
            raise RuntimeError(f"drawing the report took over {timeout}s") from None
        if proc.returncode:
            last = (err.decode(errors="replace").strip().splitlines() or ["no message"])[-1]
            raise RuntimeError(f"drawing the report failed: {last}")
        return path

    async def report(self, scan_id, path, kind="pdf"):
        """Save the detector's own report of the scan (pdf, json or csv) to path."""
        content = await self._call("GET", f"/v1/reports/{scan_id}", params={"format": kind}, raw=True, timeout=120)
        with open(path, "wb") as f:
            f.write(content)
        return path

    @staticmethod
    def verdict(scan, passages=None):
        """One line: the score, what the thresholds make of it, the passages by label (or else the model's own
        segments flagged), the words."""
        result = scan.get("result") or {}
        score, label = result.get("score"), result.get("label", "")
        if score is None:
            return "no score in the result"
        parts = [f"AI score {score:.2f}: {LABELS.get(label, label or 'no label')}"]
        thresholds = result.get("thresholds") or {}
        if "human_below" in thresholds and "ai_at_or_above" in thresholds:
            parts[0] += f" (human below {thresholds['human_below']}, AI at or above {thresholds['ai_at_or_above']})"
        segments = result.get("segments") or []
        if passages and len(passages) > 1:
            counts = ai_report.shares(passages)
            marked = ai_report.percent(counts["ai_assisted"][2] + counts["ai"][2])
            parts.append(f"passages: {counts['human'][0]} human-written, {counts['ai_assisted'][0]} AI-assisted, "
                         f"{counts['ai'][0]} AI-generated ({marked} of the words AI-assisted or AI-generated)")
        elif len(segments) > 1:  # one segment is the whole document
            kind = "sentences" if "sentence" in (result.get("localization") or {}).get("granularity", "") else "chunks"
            flagged = sum(1 for s in segments if s.get("label") in FLAGGED)
            parts.append(f"{flagged} of {len(segments)} {kind} flagged")
        if scan.get("word_count"):
            parts.append(f"{scan['word_count']} words")
        return "; ".join(parts)


def part(text, start, end, score, label):
    """A passage of the report: where it is, its words, its score and label."""
    return {"start": start, "end": end, "words": len(text[start:end].split()), "score": score, "label": label}


def processes(port, module=MODULE):
    """The ids of this user's processes serving the detector (its module) on this port, `uv run ... serve --port N`
    and its Python alike, by their command lines: whoever started them."""
    port, module, found = str(port).encode(), module.encode(), []
    for pid in os.listdir("/proc"):
        try:
            if not pid.isdigit() or os.stat(f"/proc/{pid}").st_uid != os.getuid():
                continue
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                args = f.read().split(b"\0")
        except OSError:  # gone meanwhile
            continue
        if module in args and b"serve" in args and any(a == b"--port" and b == port for a, b in zip(args, args[1:])):
            found.append(int(pid))
    return found


def alive(pid):
    """Whether the process still runs: neither gone nor a zombie its parent hasn't collected yet."""
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            return f.read().rpartition(b")")[2].split()[0] != b"Z"
    except (OSError, IndexError):
        return False


def kill(pid, sig, group=False):
    """Signal a process, or with group=True its process group; one gone already is no matter."""
    try:
        (os.killpg if group else os.kill)(pid, sig)
    except ProcessLookupError:
        pass
