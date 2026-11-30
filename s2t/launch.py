"""Watching a program the scribe starts come up: vimBot's model server, the live server, the tracker, the
AI-text detector. While it loads, a status line every few seconds says how long it has been, how long it usually
takes (from its last starts, kept in ~/.cache/s2t/startups.json) and so roughly how much longer, and repeats the
program's latest log line, so a start that takes a minute or two can be followed rather than waited out.

    note("starting vimBot's model server ...; " + launch.heads_up(NAME, path, "vLLM usually takes a minute or two"))
    await launch.watch(NAME, up, note, proc=proc, log=log_path, timeout=600, guess="...")
"""
import asyncio
import json
import os
import statistics
import time

TIMES = os.path.expanduser("~/.cache/s2t/startups.json")
KEEP = 5  # starts remembered per program
EVERY = 10.0  # seconds between progress lines


def history(name, path=TIMES):
    try:
        with open(path, encoding="utf-8") as f:
            return [float(s) for s in (json.load(f) or {}).get(name, [])]
    except (OSError, ValueError, TypeError):
        return []


def remember(name, seconds, path=TIMES):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f) or {}
    except (OSError, ValueError):
        data = {}
    data[name] = (list(data.get(name, [])) + [round(seconds, 1)])[-KEEP:]
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def expected(name, path=TIMES):
    """Seconds the program usually takes to come up (the median of its last starts), or None before the first."""
    past = history(name, path)
    return statistics.median(past) if past else None


def span(seconds):
    """Seconds in words: "45 s", "1.5 min", "3 min"."""
    seconds = max(0.0, seconds)
    if seconds < 90:
        return f"{seconds:.0f} s"
    minutes = seconds / 60
    return f"{minutes:.0f} min" if minutes >= 5 or abs(minutes - round(minutes)) < 0.1 else f"{minutes:.1f} min"


def outlook(elapsed, usual, guess=None):
    """What to expect, in words, from how long the program usually takes; `guess` stands in before the first
    start has been timed."""
    if usual is None:
        return "no earlier start to go by" + (f" ({guess})" if guess else "")
    if elapsed < usual:
        return f"usually {span(usual)}, so about {span(usual - elapsed)} to go"
    if elapsed < usual * 1.5:
        return f"usually {span(usual)}, so any moment now"
    return f"longer than its usual {span(usual)}"


def heads_up(name, path=TIMES, guess=None):
    """For the line that announces a start: how long to expect."""
    usual = expected(name, path)
    if usual is None:
        return "its first start here, so no estimate yet" + (f" ({guess})" if guess else "")
    return f"usually up in about {span(usual)}"


def last_line(log, width=110):
    """The log's last line that says something, shortened to `width`; "" without one."""
    try:
        with open(log, "rb") as f:
            f.seek(0, os.SEEK_END)
            f.seek(max(0, f.tell() - 8192))
            tail = f.read().decode(errors="replace")
    except OSError:
        return ""
    lines = [line.strip() for line in tail.splitlines() if line.strip()]
    if not lines:
        return ""
    line = " ".join(lines[-1].split())
    return line if len(line) <= width else "…" + line[-(width - 1):]


def pretty(path):
    home = os.path.expanduser("~")
    return "~" + path[len(home):] if path and path.startswith(home + os.sep) else path


async def watch(name, up, note, proc=None, log=None, timeout=600, guess=None, every=EVERY, poll=2.0, path=TIMES):
    """Until up() answers True: a progress line every `every` seconds, then "<name> is up after Ns", and the time
    it took is remembered for the next estimate. RuntimeError when the process ends first, or the timeout (None:
    none) passes."""
    t0 = time.monotonic()
    usual = expected(name, path)
    shown = t0
    where = f"; see {pretty(log)}" if log else ""
    while True:
        if await up():
            took = time.monotonic() - t0
            remember(name, took, path)
            note(f"{name} is up after {took:.0f}s")
            return took
        elapsed = time.monotonic() - t0
        if proc is not None and proc.returncode is not None:
            raise RuntimeError(f"{name} stopped while starting (exit {proc.returncode}){where}")
        if timeout is not None and elapsed > timeout:
            raise RuntimeError(f"{name} wasn't up after {timeout:.0f}s{where}")
        if time.monotonic() - shown >= every:
            shown = time.monotonic()
            latest = last_line(log) if log else ""
            note(f"{name}: {span(elapsed)} so far, {outlook(elapsed, usual, guess)}"
                 + (f". Latest in its log: {latest}" if latest else ""))
        await asyncio.sleep(poll)
