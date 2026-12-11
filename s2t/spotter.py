"""Hearing the wake word in the audio itself: a small keyword spotter listens to what the live server gets and notes
each time it hears "computer".

The live server sometimes loses the first word after a long pause, "computer" included: the wake word gone or other
words written for it. The spotter, sherpa-onnx's English keyword model (a 3.3M-parameter zipformer, Apache-2.0 by its
author; its training data, GigaSpeech, has terms of its own), listens to the same audio for "computer" alone. The
scribe marks a line whose start it heard "computer" at (seg["wake"]), and the dispatcher puts the wake word back when
the server's words lack it and that makes a command (Grammar.woken): a command still needs "computer", which is only
heard better.

It runs on the CPU, about 1 % of one core, and needs nothing beyond this computer: sherpa-onnx 1.13.8 bundles its own
ONNX Runtime, built without network code (no telemetry, unlike the pip onnxruntime, s2t/config.py), which
scripts/offline_check.sh confirms. The model is a one-time download into MODEL (scripts/get_models.sh, which checks it
against its SHA-256); without it, or without sherpa-onnx, the spotter is off and the scribe works without one.
"""
import asyncio
import os
import threading

import numpy as np

from s2t.capture import BYTES_PER_SECOND, RATE

MODEL = os.path.expanduser("~/.cache/s2t/models/kws/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01")
PART = "{}-epoch-12-avg-2-chunk-16-left-64.int8.onnx"  # the model's encoder, decoder and joiner, 8-bit
WORD = "computer"  # the one wake word KEYWORD spells
KEYWORD = "▁COMP U TER @COMPUTER"  # "computer" in the model's word pieces (from its bpe.model), and the name it reports
BEFORE, AFTER = 1.0, 2.5  # seconds: a detection this near a line's start is the wake word opening it. One comes 0.7 to
# 1.6 s after "computer" begins, and a line whose first word the server lost starts at the next word
STEP = BYTES_PER_SECOND // 10  # audio fed at a time, so a detection is timed to within 0.1 s


class Heard:
    """When one recording's spotter heard the wake word: seconds from the start of its capture."""

    def __init__(self):
        self.times = []

    def at(self, start):
        """The detection that says a line beginning at `start` opened with the wake word, or None."""
        return next((t for t in self.times if start - BEFORE <= t <= start + AFTER), None)


class Spotter:
    """The model, loaded once in a thread of its own (start()); follow() listens to one recording's capture."""

    def __init__(self, model=MODEL, keyword=KEYWORD, keywords=None):
        """keywords: where the keyword is written for the model to read, beside the model folder unless given (the
        folder stays as it came, its checksums with it)."""
        self.model, self.keyword = model, keyword
        self.keywords = keywords or os.path.join(os.path.dirname(model), "keywords.txt")
        self.kws = None
        self.error = None  # why the spotter is off, once loading failed
        self.note = lambda text: None

    @property
    def ready(self):
        return self.kws is not None

    def start(self, note=None):
        """Load the model in a thread; note(text) gets the news."""
        self.note = note or self.note
        threading.Thread(target=self._load, name="spotter", daemon=True).start()

    def _load(self):
        try:
            self.kws = self.load()
            self.note(f'wake-word spotter ready: "{WORD}" is heard in the audio too')
        except Exception as e:  # noqa: BLE001  no package or no model: the transcript alone has the wake word
            self.error = str(e) or type(e).__name__
            self.note(f"wake-word spotter off ({self.error}); only the transcript has the wake word")

    def load(self):
        import sherpa_onnx
        if not os.path.isfile(os.path.join(self.model, "tokens.txt")):
            raise FileNotFoundError(f"no model in {self.model}")
        try:
            with open(self.keywords, encoding="utf-8") as f:
                written = f.read()
        except FileNotFoundError:
            written = None
        if written != self.keyword + "\n":
            with open(self.keywords, "w", encoding="utf-8") as f:
                f.write(self.keyword + "\n")
        part = lambda name: os.path.join(self.model, PART.format(name))  # noqa: E731
        return sherpa_onnx.KeywordSpotter(tokens=os.path.join(self.model, "tokens.txt"), encoder=part("encoder"),
                                          decoder=part("decoder"), joiner=part("joiner"), keywords_file=self.keywords,
                                          num_threads=1, provider="cpu")

    async def follow(self, capture, heard):
        """Listen to a capture from its first audio to its end, noting in `heard` each time the wake word is said.
        Until the model has loaded the audio waits in the capture's memory, so nothing is missed."""
        while not self.ready:
            if self.error is not None:
                return
            await asyncio.sleep(0.1)
        kws = self.kws
        stream, pos = kws.create_stream(), capture.base
        try:
            while True:
                pos = max(pos, capture.base)  # behind what the capture still keeps (never, in practice): from there on
                data = capture.read(pos, STEP)
                if data:
                    pos += len(data)
                    stream.accept_waveform(RATE, np.frombuffer(data, np.int16).astype(np.float32) / 32768)
                    while kws.is_ready(stream):
                        kws.decode_stream(stream)
                        if kws.get_result(stream):
                            heard.times.append(round(pos / BYTES_PER_SECOND, 2))
                            kws.reset_stream(stream)
                    await asyncio.sleep(0)  # catching up, the rest of the scribe goes on between steps
                elif capture.done:
                    return
                else:
                    await capture.wait(pos)
        except Exception as e:  # noqa: BLE001  the recording goes on without it
            self.note(f"wake-word spotter stopped for this recording ({type(e).__name__}: {e})")
