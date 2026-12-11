"""Client for the live server (server/live.sh): streams a Capture to ws://.../asr?mode=diff and turns the server's
updates into final segments and the words still in progress.

The server sends a snapshot of its transcript lines, then diffs: lines_pruned lines dropped from the front, then
new_lines replacing everything after the lines that stayed the same, n_lines in all. A speech line is final once
another speech line follows it (the server starts a new line only when speech resumes after a pause), or when the
stream ends. Silence lines (speaker -2) separate, and they are timed right where speech lines are not: the line
after a pause can carry the time the pause began, so a segment starts no earlier than the silence before it ends.
If the connection drops, for example because the server restarted, or the sending falls so far behind that the audio
it would send next is no longer in memory (Capture keeps the last ten minutes), the client reconnects with backoff
and resends the audio from shortly before speech resumed after the last final segment, so words that weren't final
yet are transcribed again instead of lost. (Not from the segment's end: the server's end time can fall inside the
last word, and Whisper turns that scrap into a word like "you" and then writes the rest of the session in lower case
without punctuation.)

Whisper's timestamp tokens sometimes leak into the server's text (<|29.90|>, near the end of its 30 s window);
they are removed here. When the stream ends, the server's last decode can invent a word in the silence ("And",
"This"), always shorter than any spoken word; segments that short are dropped at the end.

A line also settles: when the speaker has been quiet for `settle` seconds after it and nothing is still being decided,
on_settled gets it, once, as a segment, and again after each of WAITS times that, marked "wait". With settle at least
the server's pause for starting a new line (server/live.sh: 1.5 s), a settled line won't grow any more, so commands
and dictation can act on it a whole sentence before it turns final, which needs the next line to start. The server
writes a pause as a silence line only once speech resumes, so a pause still going on shows in its processing lag
instead: with everything it has processed committed and nothing being decided, the lag is audio it had no speech in.

end_line() (the scribe's Enter) doesn't wait for the pause: the newest line turns final at once, as the screen
shows it with the words still being decided, and whatever the server adds to that line afterwards comes as a line
of its own. (Not by ending the stream there: the server's last decode then writes the last words twice.)
"""
import asyncio
import json
import re

import websockets

from s2t.capture import BYTES_PER_SECOND, Evicted

SPECIAL_TOKEN = re.compile(r"<\|[^|<>]*\|>")
LEAD_IN = 0.5  # seconds of the pause resent before speech resumes
SHORTEST_WORD = 0.2  # seconds; at the end of the stream, segments shorter than this were invented
UNREACHABLE = "can't reach the server"  # how on_status news of a server not (yet) there begins
SETTLED_POLICY = 1.0  # seconds of processed audio left uncommitted that still count as all committed: with nothing
# in progress, the server sits 0.1-0.5 s past the last word it committed, for as long as the pause lasts
WAITS = (3, 4)  # the line settles again after these many times settle, marked "wait": for commands that wait longer
# (a pause looks about a second longer than it is: speech resuming shows only once the server has decoded some of it)


def seconds(stamp):
    """'H:MM:SS.cc', the server's time format, in seconds."""
    h, m, s = stamp.split(":")
    return int(h) * 3600 + int(m) * 60 + float(s)


def text_of(line):
    return SPECIAL_TOKEN.sub("", line.get("text") or "")


def is_speech(line):
    return line.get("speaker") != -2 and bool(text_of(line).strip())


def letters(text):
    """The text's letters and digits run together in lower case: how words are compared across the server's
    revisions of a line."""
    return "".join(ch for ch in text.lower() if ch.isalnum())


def after(words, shown):
    """The words that go on past what end_line() made final (shown, as letters()): those beginning after the
    longest run of letters the two share, so a word the server wrote again differently (a word in progress now
    committed, or "lower case" for "lowercase") doesn't come back."""
    if not shown:
        return words
    text, common = letters(" ".join(words)), 0
    for a, b in zip(letters(" ".join(words)), shown):
        if a != b:
            break
        common += 1
    out, at = [], 0
    for word in words:
        if at >= common:
            out.append(word)
        at += len(letters(word))
    return out


class Lines:
    """The server's line list, rebuilt from its snapshot and diff messages."""

    def __init__(self):
        self.lines = []
        self.pruned = 0  # lines dropped from the front so far

    def apply(self, msg):
        if msg["type"] == "snapshot":
            self.lines = list(msg.get("lines", []))
            return
        n = msg.get("lines_pruned", 0)
        del self.lines[:n]
        self.pruned += n
        new = msg.get("new_lines", [])
        keep = msg["n_lines"] - len(new)
        if not 0 <= keep <= len(self.lines):
            raise ValueError(f"diff out of step: keep {keep} of {len(self.lines)} lines")
        self.lines[keep:] = new


class LiveClient:
    """on_final(segment) gets each final segment, times in seconds from the start of the capture;
    on_settled(segment) each line the speaker paused `settle` seconds after; on_live(line, buffer) the newest
    line's committed words and the words in progress; on_status(text) connection news."""

    def __init__(self, url, capture, on_final, on_live=None, on_status=None, on_settled=None, settle=None):
        self.url = url if "mode=diff" in url else url + ("&" if "?" in url else "?") + "mode=diff"
        self.capture = capture
        self.on_final = on_final
        self.on_live = on_live or (lambda line, buffer: None)
        self.on_status = on_status or (lambda text: None)
        self.on_settled = on_settled or (lambda segment: None)
        self.settle = settle
        self.resume_at = 0.0  # where a new connection starts sending: just before the speech after the last final
        self.connections = 0
        self._settled = {}  # wait level -> ((connection, line number), text) of the last line handed to on_settled
        self._latest = None  # (lines, offset, buffer) of the open connection's latest update, for end_line()
        self._cuts = {}  # (connection, line number) -> (letters() of the line as end_line() made it final, when)
        self._evicted = None  # the Evicted that ended the sending of the connection, which then starts over

    async def run(self):
        """Until the capture has ended and the server has finished its last words."""
        delay, told, told_at = 0.5, None, 0.0
        while True:
            try:
                async with websockets.connect(self.url, max_size=None, open_timeout=5) as ws:
                    delay, told = 0.5, None
                    if await self._session(ws):
                        return
                    reason = "the server closed the connection"
            except Evicted as e:  # the times of a new connection start at the oldest audio kept, and stay right
                reason = f"sending fell behind: {e}; starting again from the oldest audio kept"
            except websockets.exceptions.ConnectionClosed as e:
                reason = f"lost the connection to the server ({type(e).__name__})"
            except (OSError, websockets.exceptions.WebSocketException) as e:
                reason = f"{UNREACHABLE} at {self.url.split('?')[0]} ({type(e).__name__})"
            except ValueError as e:  # a diff that doesn't fit, or a garbled message: start over from resume_at
                reason = f"lost track of the server's lines ({e})"
            now = asyncio.get_running_loop().time()
            if reason != told or now - told_at > 30:  # don't repeat the same news every few seconds
                self.on_status(f"{reason}; retrying")
                told, told_at = reason, now
            await asyncio.sleep(delay)
            delay = min(delay * 2, 5)

    def end_line(self):
        """Make the newest line final now, as the screen shows it, its words still being decided included: it goes
        to on_settled and then on_final as a segment marked "enter", which is also returned. None when nothing new
        has been heard."""
        if self._latest is None:
            return None
        lines, offset, buffer = self._latest
        key, words, i = self._newest(lines, buffer)
        shown, cut_at = self._cuts.get(key, ("", None))
        new = after(words, shown)
        if not new:
            return None
        if i is None:  # the words in progress begin a line after a pause
            start = end = offset + (seconds(lines.lines[-1]["end"]) if lines.lines else 0.0)
            speaker = 1
        else:
            first = self._segment(lines, i, offset)
            start, end, speaker = first["start"], first["end"], first["speaker"]
        if cut_at is not None:
            start = min(max(start, cut_at), end)
        seg = {"start": round(start, 2), "end": round(max(end, start), 2), "speaker": speaker,
               "text": " " + " ".join(new), "enter": True}
        self._cuts[key] = (letters(" ".join(words)), seg["end"])
        self.resume_at = max(self.resume_at, seg["end"])  # a reconnect mustn't bring these words back
        self.on_settled(seg)  # what a settled line gets: typing in dictation mode, an answer to vimBot
        self.on_final(seg)
        return seg

    def _newest(self, lines, buffer):
        """(key, words, line index) of the newest line as the screen shows it, its words in progress included;
        the index is None when those words begin a line the server hasn't started yet."""
        i = len(lines.lines) - 1
        while i >= 0 and not is_speech(lines.lines[i]):
            i -= 1
        extra = buffer.split()
        if extra and (i < 0 or i < len(lines.lines) - 1):
            return (self.connections, lines.pruned + len(lines.lines)), extra, None
        if i < 0:
            return None, [], None
        return (self.connections, lines.pruned + i), text_of(lines.lines[i]).split() + extra, i

    def _rest(self, lines, i, offset):
        """Line i as a segment, less the words end_line() has made final already; None if nothing is left."""
        seg = self._segment(lines, i, offset)
        shown, cut_at = self._cuts.get((self.connections, lines.pruned + i), ("", None))
        if not shown:
            return seg
        words = after(seg["text"].split(), shown)
        if not words:
            return None
        return {**seg, "start": round(min(max(seg["start"], cut_at), seg["end"]), 2), "text": " " + " ".join(words)}

    def _settle(self, key, seg):
        level = seg.get("wait", 1)
        if self._settled.get(level) == (key, seg["text"]):
            return False
        self._settled[level] = (key, seg["text"])
        self.on_settled(seg)
        return True

    async def _session(self, ws):
        """One connection; True when the server finished the stream."""
        config = json.loads(await ws.recv())
        if config.get("type") == "config" and not config.get("useAudioWorklet"):
            raise RuntimeError("the server expects encoded audio, not PCM; start it with server/live.sh")
        start = int(self.resume_at * BYTES_PER_SECOND) // 2 * 2
        if start < self.capture.base:
            self.on_status(f"{(self.capture.base - start) / BYTES_PER_SECOND:.0f}s of audio were older than "
                           "memory and won't be transcribed (they are in audio.wav)")
            start = self.capture.base
        offset = start / BYTES_PER_SECOND
        self.connections += 1
        backlog = (self.capture.head - start) / BYTES_PER_SECOND
        if self.connections > 1:
            self.on_status(f"reconnected; resending from {offset:.1f}s")
        elif backlog >= 1:
            self.on_status(f"connected; sending the {backlog:.0f}s recorded while waiting")
        lines, done = Lines(), 0  # done: lines, counted from this connection's first, already handed over
        self._cuts = {}
        sender = asyncio.create_task(self._send(ws, start))
        try:
            async for raw in ws:
                msg = json.loads(raw)
                if msg.get("type") == "ready_to_stop":
                    self._hand_over(lines, done, offset, everything=True)
                    return True
                if msg.get("type") not in ("snapshot", "diff"):
                    continue
                if msg.get("error"):
                    self.on_status(f"server: {msg['error']}")
                lines.apply(msg)
                done = self._hand_over(lines, done, offset)
                buffer = SPECIAL_TOKEN.sub("", msg.get("buffer_transcription") or "")
                key, words, _ = self._newest(lines, buffer)
                self.on_live(" ".join(after(words, self._cuts.get(key, ("", None))[0])), "")
                self._latest = (lines, offset, buffer)
                policy = msg.get("remaining_time_transcription_policy")
                quiet = msg.get("remaining_time_transcription_processing") or 0.0
                self._check_settled(lines, offset, buffer,
                                    quiet if policy is not None and policy <= SETTLED_POLICY else 0.0)
        finally:
            self._latest = None
            sender.cancel()
            await asyncio.gather(sender, return_exceptions=True)
        if self._evicted:  # the sender closed the connection: what it would send next was gone from memory
            evicted, self._evicted = self._evicted, None
            raise evicted
        return False

    async def _send(self, ws, pos):
        """The capture's audio from pos on. The server's times count from where the connection began, so audio can't
        be skipped within a connection: once what comes next is no longer in memory, the connection is closed, and
        the next begins at the oldest audio kept (_session), its times offset from there."""
        cap = self.capture
        while True:
            try:
                data = cap.read(pos)
            except Evicted as e:
                self._evicted = e
                await ws.close()
                return
            if data:
                await ws.send(data)
                pos += len(data)
            elif cap.done:
                await ws.send(b"")  # end of audio: the server finishes, then sends ready_to_stop
                return
            else:
                await cap.wait(pos)

    def _hand_over(self, lines, done, offset, everything=False):
        """Pass on the speech lines that can't change any more: all but the last speech line, or all of them
        once the stream has ended. Returns the new count of lines handled."""
        speech = [i for i, line in enumerate(lines.lines) if is_speech(line)]
        upto = len(lines.lines) if everything else (speech[-1] if speech else 0)
        for i in range(max(done - lines.pruned, 0), upto):
            line = lines.lines[i]
            if not is_speech(line):
                continue
            seg = self._rest(lines, i, offset)
            if seg is None or (everything and seg["end"] - seg["start"] < SHORTEST_WORD):
                continue
            resume = seconds(line["end"])
            j = i + 1
            while j < len(lines.lines) and lines.lines[j].get("speaker") == -2:  # the pause after it
                resume = max(resume, seconds(lines.lines[j]["end"]) - LEAD_IN)
                j += 1
            self.resume_at = max(self.resume_at, offset + resume)
            self.on_final(seg)
        return max(done, lines.pruned + upto)

    def _check_settled(self, lines, offset, buffer, quiet=0.0):
        """quiet: seconds of audio after the last speech line that the server had no speech in, while the
        pause hasn't yet become a silence line."""
        if self.settle is None or buffer.strip() or not lines.lines:
            return
        last = lines.lines[-1]
        ended = last.get("speaker") == -2  # a silence line: a pause the server writes once speech has resumed
        pause = seconds(last["end"]) - seconds(last["start"]) if ended else quiet
        if pause < self.settle:
            return
        i = len(lines.lines) - 1
        while i >= 0 and not is_speech(lines.lines[i]):
            i -= 1
        if i >= 0 and (seg := self._rest(lines, i, offset)):
            key = (self.connections, lines.pruned + i)
            self._settle(key, seg)
            for level in WAITS:
                if pause >= level * self.settle and not ended:  # the speaker is still quiet, not already going on
                    self._settle(key, {**seg, "wait": level})

    def _segment(self, lines, i, offset):
        """Line i as a segment in capture time, starting no earlier than the silence before it ends."""
        line = lines.lines[i]
        start, end = seconds(line["start"]), seconds(line["end"])
        j = i - 1
        while j >= 0 and lines.lines[j].get("speaker") == -2:
            start = min(max(start, seconds(lines.lines[j]["end"])), end)
            j -= 1
        seg = {"start": round(offset + start, 2), "end": round(offset + end, 2),
               "speaker": line.get("speaker", 1), "text": text_of(line)}
        if line.get("detected_language"):
            seg["language"] = line["detected_language"]
        return seg
