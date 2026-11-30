"""A note-taking session on disk, in notes/YYYY-MM-DD/HHMMSS/:
    audio.wav          everything the microphone heard (written by s2t.capture)
    transcript.jsonl   one final segment per line: {"start", "end", "speaker", "text"} and "language" when the
                       server detected it; times in seconds from the start of audio.wav, text exactly as the
                       server sent it (a leading space starts a word; none means it continues the one before)
    note.md            the readable note, rebuilt from the segments after each one
A paragraph starts after a pause of at least `pause` seconds, or where "new paragraph" is said at the start or
end of a segment; those two words are left out of the note. (Not "a pause after a full stop": streamed Whisper
often leaves the stop off the last word before a pause, and puts one in where a sentence merely paused.)
Each paragraph is headed by the time it starts in audio.wav.
"""
import datetime
import json
import os
import re

LEADING_BREAK = re.compile(r"^[\W_]*new[\W_]+paragraph\b[\W_]*", re.I)
TRAILING_BREAK = re.compile(r"[\s,;:]*\bnew[\W_]+paragraph[\W_]*$", re.I)  # keeps the mark ending the sentence
CLOSING = re.compile(r"^[.,;:!?…'\"’”)\]]+")  # punctuation that belongs to the sentence before
STRAY_MARKS = re.compile(r"([.!?…])(?:\s+[.,;:!?…])+")  # "Friday. ." from the server's last decode


def clock(seconds):
    h, rem = divmod(int(seconds), 3600)
    m, s = divmod(rem, 60)
    return f"{h:02d}:{m:02d}:{s:02d}"


def paragraphs(segments, pause=3.0):
    """[(start, text)]: segments joined as the server spelled them, split into paragraphs."""
    paras, prev_end, pending = [], None, False
    for seg in segments:
        text = seg["text"]
        closing = CLOSING.match(text)
        if paras and closing:  # a sentence's last mark that arrived with the next words stays with that sentence
            paras[-1][1] += closing.group()
            text = text[closing.end():]
        lead = LEADING_BREAK.match(text)
        if lead:
            text, pending = text[lead.end():], True
        trail = TRAILING_BREAK.search(text)
        if trail:
            text = text[:trail.start()]
        if text.strip():
            paused = prev_end is not None and seg["start"] - prev_end >= pause
            if not paras or pending or paused:
                paras.append([seg["start"], ""])
                pending = False
            paras[-1][1] += text
        pending = pending or bool(trail)
        prev_end = seg["end"]
    return [(start, STRAY_MARKS.sub(r"\1", " ".join(text.split()))) for start, text in paras if text.strip()]


def render(segments, started, pause=3.0):
    out = [f"# Note {started:%Y-%m-%d %H:%M}", ""]
    for start, text in paragraphs(segments, pause):
        out += [f"**{clock(start)}** {text}", ""]
    return "\n".join(out)


class Session:
    def __init__(self, root, pause=3.0, now=None):
        self.started = now or datetime.datetime.now()
        self.pause = pause
        base = os.path.join(root, f"{self.started:%Y-%m-%d}", f"{self.started:%H%M%S}")
        self.dir, n = base, 1
        while True:  # two sessions in the same second get -2, -3, ...
            try:
                os.makedirs(self.dir)
                break
            except FileExistsError:
                n += 1
                self.dir = f"{base}-{n}"
        self.name = os.path.relpath(self.dir, root)  # e.g. 2026-10-20/143012
        self.audio_path = os.path.join(self.dir, "audio.wav")
        self.note_path = os.path.join(self.dir, "note.md")
        self.segments = []
        self._jsonl = open(os.path.join(self.dir, "transcript.jsonl"), "a", encoding="utf-8")
        self.write_note()

    def add(self, seg):
        self.segments.append(seg)
        self._jsonl.write(json.dumps(seg, ensure_ascii=False) + "\n")
        self._jsonl.flush()
        self.write_note()

    def write_note(self):
        tmp = self.note_path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(render(self.segments, self.started, self.pause))
        os.replace(tmp, self.note_path)  # readers never see half a note

    def close(self):
        self._jsonl.close()
        self.write_note()
