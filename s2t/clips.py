"""The audio clips that come with the repo (server/warmup.wav, and server/demo.wav with its two other voices), checked
before anything plays them.

    python -m s2t.clips check server/demo.wav [...]   exit 0 if each may be played, else 1 with the reasons
    python -m s2t.clips line server/demo.wav [...]    their lines for server/SHA256SUMS (scripts/make_clips.sh)

A clip may be played when two things hold. It is the file that was reviewed: its SHA-256 is the one the SHA256SUMS
beside it lists for its name. And, whatever that list says, it is what a clip can be: plain PCM in a WAV file as
Python's wave module reads one (it knows no other kind of file, and no playlists), one channel of 16 bits at 8 to
48 kHz, no longer than MAX_SECONDS and no bigger than that much audio. The first catches a clip that was swapped or
overwritten; the second still holds if the list was changed along with the clip.

scripts/demo.sh, scripts/smoke.sh and server/live.sh (for the warm-up clip) run the check, and don't play a clip that
fails it. tests/test_clips.py runs it too, and checks that the clips listed are the only audio .gitignore lets into
the repo.

Nothing of s2t's is imported here, so the scripts run this file by its path, isolated: python -I s2t/clips.py check ...
"""
import hashlib
import os
import sys
import wave

SUMS = "SHA256SUMS"
MAX_SECONDS = 60.0
RATES = (8000, 48000)  # the sample rates a clip may have, lowest and highest
HEADERS = 4096  # bytes a WAV file may hold besides its audio


def listed(folder):
    """{name: its SHA-256} from the folder's SHA256SUMS, written as sha256sum writes it ("<hex>  <name>"); {} without
    the file."""
    sums = {}
    try:
        with open(os.path.join(folder, SUMS), encoding="utf-8") as f:
            for line in f:
                digest, _, name = line.strip().partition("  ")
                if digest and name:
                    sums[name] = digest.lower()
    except OSError:
        pass
    return sums


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def problem(path, max_seconds=MAX_SECONDS):
    """Why the clip may not be played, or None when it may."""
    name, folder = os.path.basename(path), os.path.dirname(os.path.abspath(path))
    want = listed(folder).get(name)
    if want is None:
        return f"{name} isn't listed in the {SUMS} beside it, so it isn't one of the repo's clips"
    try:
        got, size = sha256(path), os.path.getsize(path)
    except OSError as e:
        return f"{name} can't be read ({e.strerror or e})"
    if got != want:
        return (f"{name} isn't the file {SUMS} lists: its SHA-256 begins {got[:12]}, not {want[:12]}. It was changed "
                "or replaced; scripts/make_clips.sh builds the clips")
    try:
        with wave.open(path, "rb") as w:
            channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
    except (wave.Error, EOFError, OSError) as e:
        return f"{name} isn't a PCM WAV file ({e})"
    if (channels, width) != (1, 2) or not RATES[0] <= rate <= RATES[1]:
        return (f"{name} isn't one channel of 16 bits at {RATES[0]} to {RATES[1]} Hz (it has {channels} of "
                f"{8 * width} bits at {rate} Hz)")
    if frames / rate > max_seconds:
        return f"{name} is {frames / rate:.0f} s long: a clip is {max_seconds:g} s at most"
    if size > frames * channels * width + HEADERS:
        return f"{name} holds {size - frames * channels * width} bytes besides its audio: more than a header"
    return None


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) < 2 or argv[0] not in ("check", "line"):
        print(__doc__.split("\n\n")[1], file=sys.stderr)
        return 2
    if argv[0] == "line":
        for path in argv[1:]:
            print(f"{sha256(path)}  {os.path.basename(path)}")
        return 0
    bad = 0
    for path in argv[1:]:
        why = problem(path)
        if why:
            bad += 1
            print(f"clips: {why}", file=sys.stderr)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
