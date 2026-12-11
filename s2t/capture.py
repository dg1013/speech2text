"""Microphone audio for the live server: 16 kHz mono 16-bit frames, written to the session's audio.wav and kept
in memory so a client can send, or resend, from any recent position.

The microphone comes from WSLg's PulseAudio server (PULSE_SERVER, set by WSLg) through ffmpeg, so nothing else
needs installing. A file can stand in for the microphone: it plays at real-time pace, as if someone were talking.
A file is read as the kind of audio its name says (READERS), and as no other. Left to look at the content, ffmpeg
takes a playlist that is named clip.wav for a playlist, and plays the files it lists instead: other audio on this
computer, by any path. With the reader named, such a file is no audio at all, and nothing is played.

usage: python -m s2t.capture [--seconds 5] [--input FILE]
    shows the input level while it listens, then peak, RMS and whether audio kept up; saves nothing.
    scripts/mic_check.sh runs this; speak while it listens.
"""
import argparse
import asyncio
import os
import sys
import time
import wave

import numpy as np

RATE = 16000
BYTES_PER_SECOND = RATE * 2  # s16le mono
FRAME = BYTES_PER_SECOND // 10  # 100 ms
TRIM = 60 * BYTES_PER_SECOND  # memory is trimmed back to `keep` once it holds this much more (a minute at a time)
NO_FFMPEG = "ffmpeg isn't installed or isn't on PATH (on Ubuntu or WSL: sudo apt install ffmpeg)"


class Evicted(Exception):
    """Audio asked for is older than memory keeps: a reader fell more than `keep` seconds behind."""

    def __init__(self, pos, base):
        self.pos, self.base = pos, base
        self.lost = (base - pos) / BYTES_PER_SECOND  # seconds of it gone
        super().__init__(f"{self.lost:.1f} s of audio after {pos / BYTES_PER_SECOND:.1f} s are no longer in memory")


READERS = {".wav": "wav", ".mp3": "mp3", ".flac": "flac", ".ogg": "ogg", ".oga": "ogg", ".opus": "ogg",
           ".aac": "aac", ".m4a": "mov", ".mp4": "mov", ".mov": "mov", ".webm": "matroska", ".mkv": "matroska"}
# the ending of a file's name -> ffmpeg's reader for it


def reader(source):
    """ffmpeg's reader for an audio file, by the ending of its name; None for one the scribe doesn't play."""
    return READERS.get(os.path.splitext(source)[1].lower())


def ffmpeg_command(source=None, offset=0.0):
    if source:  # a file, at real-time pace, from offset seconds in: read as what its name says, and only that file
        inp = ["-f", reader(source), "-protocol_whitelist", "file", "-ss", f"{offset:.3f}", "-re", "-i", source]
    else:
        inp = ["-f", "pulse", "-i", os.environ.get("S2T_PULSE_SOURCE", "default")]
    return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", *inp,
            "-ac", "1", "-ar", str(RATE), "-f", "s16le", "-"]


class Capture:
    """Audio since the start of the session, addressed by byte position (0 = first sample). The last `keep`
    seconds stay in memory; everything goes to wav_path as it arrives, with the header kept valid."""

    def __init__(self, wav_path=None, source=None, keep=600.0, offset=0.0):
        self.wav_path, self.source, self.offset = wav_path, source, offset
        self.keep = int(keep * BYTES_PER_SECOND)
        self.trim = TRIM
        self.buf = bytearray()
        self.base = 0  # position of buf[0]
        self.head = 0  # bytes captured so far
        self.level = 0.0  # peak of the latest frame, 0..1
        self.done = False
        self.error = ""
        self.started = asyncio.Event()  # set once the first audio has arrived (or capture failed to start)
        self._arrived = asyncio.Event()
        self._proc = None
        self.stopping = False

    @property
    def seconds(self):
        return self.head / BYTES_PER_SECOND

    async def run(self):
        """Capture until stop(), the end of the input file, or ffmpeg failing (then .error says why). However it ends,
        audio.wav is closed and whoever waits for audio (started, wait()) is told it is over."""
        wav, ended = None, False  # ended: ffmpeg closed its output, so it is exiting by itself
        try:
            if self.source and reader(self.source) is None:
                self.error = (f"{os.path.basename(self.source)} isn't named as audio the scribe plays "
                              f"({', '.join(sorted(READERS))})")
                return
            if self.wav_path:
                wav = wave.open(self.wav_path, "wb")
                wav.setnchannels(1)
                wav.setsampwidth(2)
                wav.setframerate(RATE)
            try:  # own session: Ctrl+C reaches the scribe, which then stops ffmpeg itself
                self._proc = await asyncio.create_subprocess_exec(
                    *ffmpeg_command(self.source, self.offset), stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE, start_new_session=True)
            except FileNotFoundError:
                self.error = NO_FFMPEG
                return
            except OSError as e:
                self.error = f"ffmpeg couldn't start: {e}"
                return
            while True:
                try:
                    frame = await self._proc.stdout.readexactly(FRAME)
                except asyncio.IncompleteReadError as end:
                    ended = True
                    frame = end.partial[:len(end.partial) // 2 * 2]
                    if frame:
                        self._add(frame, wav)
                    break
                self._add(frame, wav)
        finally:
            try:
                if self._proc is not None:
                    # Only an ffmpeg still at work is told to stop. A signal to one that is just exiting can lose its
                    # exit status: sending it first looks whether the process is gone, which takes the status, and
                    # asyncio then reports 255 for a file that was played to its end.
                    if not ended and self._proc.returncode is None:
                        self._proc.terminate()
                    err = (await self._proc.stderr.read()).decode(errors="replace").strip()
                    code = await self._proc.wait()
                    if code != 0 and not self.stopping:  # a file ends with 0; the microphone only ends when stopped
                        self.error = err.splitlines()[-1] if err else f"ffmpeg exited with {code}"
            finally:
                if wav:
                    wav.close()
                self.done = True
                self.started.set()
                self._arrived.set()

    def _add(self, frame, wav):
        if wav:
            wav.writeframes(frame)  # patches the header each time, so the file stays readable after a crash
        self.buf += frame
        self.head += len(frame)
        if len(self.buf) > self.keep + self.trim:  # trim a minute at a time, not every frame
            cut = len(self.buf) - self.keep
            del self.buf[:cut]
            self.base += cut
        self.level = float(np.abs(np.frombuffer(frame, dtype=np.int16)).max(initial=0)) / 32768
        self.started.set()
        self._arrived.set()
        self._arrived.clear()

    def read(self, pos, limit=BYTES_PER_SECOND // 2):
        """Up to limit bytes from position pos on. Evicted when pos is older than .base, the oldest kept: what was
        there is gone from memory (it is in audio.wav)."""
        if pos < self.base:
            raise Evicted(pos, self.base)
        start = pos - self.base
        return bytes(self.buf[start:start + limit])

    async def wait(self, pos):
        """Until audio past pos exists or capture has ended."""
        while self.head <= pos and not self.done:
            await self._arrived.wait()

    def stop(self):
        self.stopping = True
        if self._proc and self._proc.returncode is None:
            self._proc.terminate()


async def check(seconds, source=None):
    cap = Capture(source=source)
    task = asyncio.create_task(cap.run())
    t0 = time.monotonic()
    tty = sys.stdout.isatty()
    while not cap.done and time.monotonic() - t0 < seconds:
        await asyncio.sleep(0.25)
        if tty:
            bar = "#" * int(min(cap.level, 1.0) * 40)
            print(f"\r  level {bar:<40} {cap.level:5.3f}", end="", flush=True)
    cap.stop()
    await task
    wall = time.monotonic() - t0
    if tty:
        print("\r\033[K", end="")
    if cap.error:
        print(f"no audio: {cap.error}")
        return 1
    x = np.frombuffer(bytes(cap.buf), dtype=np.int16).astype(np.float32) / 32768
    if not len(x):
        print("no audio arrived")
        return 1
    peak, rms = float(np.abs(x).max()), float(np.sqrt(np.mean(x ** 2)))
    db = lambda v: f"{20 * np.log10(max(v, 1e-9)):6.1f} dBFS"
    print(f"peak {peak:.3f} ({db(peak)})   RMS {rms:.4f} ({db(rms)})   "
          f"{len(x) / RATE:.1f}s of audio in {wall:.1f}s")
    if len(x) / RATE < 0.9 * wall - 0.5:
        print("audio arrived slower than real time: the WSLg microphone is choppy")
    if peak < 0.001:
        print("silent: no sound at all. If you were speaking, Windows isn't passing the microphone through: check "
              "Settings > Privacy & security > Microphone (let desktop apps use it) and the default recording "
              "device in Sound settings.")
        return 1
    if peak < 0.05:
        print("quiet: if you were speaking, raise the microphone level in Windows Sound settings or move closer.")
        return 1
    print("ok" if source else "ok: the microphone reaches WSL")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--seconds", type=float, default=5.0)
    ap.add_argument("--input", help="a file instead of the microphone")
    args = ap.parse_args()
    sys.exit(asyncio.run(check(args.seconds, args.input)))


if __name__ == "__main__":
    main()
