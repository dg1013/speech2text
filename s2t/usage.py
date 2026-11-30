"""What the scribe's commands are used for, counted: which commands run and how each one ended, what was heard with
the wake word but not run, and what voice made in the tracker. Never the words: a line of the log holds a time,
an event and labels (a command's do: and action: from actions.yaml, how it was matched, how it ended, why a phrase
was passed over, the command a phrase was nearest to by meaning), numbers, and for what was made in the tracker
its ids.

    python -m s2t.usage               the counts, and what became of what voice made in the tracker
    python -m s2t.usage --days 7      the last week's

The scribe keeps the log, ~/.cache/s2t/usage.jsonl, while it records from the microphone; not with --input, whose
files are tests and replays. S2T_USAGE names another file, or "off" keeps none.

How a command ended: done; nothing (no words to act on); declined (you said no, or didn't answer); fallback (the
words went to the clipboard instead of the tracker); question (vimBot asked one back); refused (a vimBot command
that would reach outside a clipboard edit's folder); not done (still starting, or no file); failed (an error, by
its type only). What was heard but not run: a phrase no command matched (with the command nearest by meaning), one
dropped without a word on screen (Grammar.missed in s2t/commands.py), one said without "computer", the answers to
"Did you mean ...?", and lines the wake-word spotter heard "computer" open with no command after it (s2t/spotter.py;
the commands its "computer" made run count as "via spotter").

What became of what voice made is asked of the tracker when it is running, reading only: a task open, done or
deleted; a message kept or deleted; of anything your own commands made, what their client says (its fate()).
"""
import argparse
import asyncio
import collections
import datetime
import json
import os
import sys

import yaml

from s2t.config import with_local
from s2t.sinks.notebook import pretty

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT = os.path.expanduser("~/.cache/s2t/usage.jsonl")
OFF = {"off", "0", "false", "no"}
FIELDS = {"do", "action", "via", "score", "outcome", "error", "seconds", "why", "near", "answer", "intent", "kind",
          "id", "application", "length", "instead", "replaced"}  # what a line may hold besides its time and event:
# labels, numbers, ids; "instead": the command the rules read first, when its slots made it another (s2t/slots.py);
# "replaced": how many of the server's words the spotter's "computer" took the place of (Dispatcher._woken)
VIA = {"meaning": "by meaning", "first_line": 'first line, without "computer"',
       "spotter": '"computer" heard by the spotter', "model": "guessed by vimBot's model, then confirmed"}  # "rule"
# goes without saying
DROPPED = {"mid_line": "dropped: more speech after it on its line",
           "wake_mid_sentence": 'dropped: "computer" didn\'t start its sentence',
           "too_long": "dropped: too long to wait for"}

log_path = None  # the log, while the scribe keeps one (start())


def start(where=None):
    """Keep the log: at `where`, else S2T_USAGE, else DEFAULT. None, and no log, when S2T_USAGE is off."""
    global log_path
    chosen = where or os.environ.get("S2T_USAGE") or DEFAULT
    if chosen.strip().lower() in OFF:
        log_path = None
        return None
    os.makedirs(os.path.dirname(os.path.abspath(chosen)), exist_ok=True)
    log_path = chosen
    return log_path


def stop():
    global log_path
    log_path = None


def record(event, **fields):
    """A line in the log, while one is kept: the time, the event, and of the fields given only those FIELDS names.
    A log that can't be written is skipped: counting never stops a command."""
    if log_path is None:
        return
    line = {"t": datetime.datetime.now().isoformat(timespec="seconds"), "event": event}
    line.update((k, v) for k, v in fields.items() if k in FIELDS and v is not None)
    try:
        with open(log_path, "a", encoding="utf-8") as f:
            f.write(json.dumps(line) + "\n")
    except OSError:
        pass


# --- the report ---

def load(where, since=None):
    """The log's lines from `since` (a datetime) on, oldest first; a line that isn't one is skipped."""
    after = since.isoformat(timespec="seconds") if since else ""
    events = []
    try:
        with open(where, encoding="utf-8") as f:
            for line in f:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict) and "event" in event and event.get("t", "") >= after:
                    events.append(event)
    except FileNotFoundError:
        pass
    return events


def name(event):
    """A command as the report names it: its do: and action: ("tracker task")."""
    return " ".join(str(event[k]) for k in ("do", "action") if event.get(k))


def tally(counter):
    return ", ".join(f"{key} {n}" for key, n in counter.most_common())


async def fates_of(made, jobs):
    """{kind: Counter of what became of them} for the records voice made in the tracker, read from it; None when
    it isn't running."""
    if not made or not await jobs.up():
        return None
    fates = collections.defaultdict(collections.Counter)
    tasks, messages = None, {}
    for event in made:
        kind, key = event.get("kind"), event.get("id")
        if kind == "task":
            if tasks is None:
                tasks = {task["id"]: task for task in await jobs.tasks()}
            task = tasks.get(key)
            fate = "deleted" if task is None else "done" if task.get("done_at") else "open"
        elif kind == "message":
            application = event.get("application")
            if application not in messages:
                messages[application] = {m["id"] for m in await jobs.communications(application)} \
                    if application is not None else set()
            fate = "kept" if key in messages[application] else "deleted"
        elif hasattr(jobs, "fate"):  # what your own commands made: their client says (s2t/local_tools.py)
            fate = await jobs.fate(event)
            if fate is None:
                continue
        else:
            continue
        fates[kind][fate] += 1
    return fates


def report(events, fates=None, out=None, where=DEFAULT):
    """The counts as text: the commands run and how they ended, what was heard but not run, and what voice made in
    the tracker, with what became of it when fates (fates_of()) are given."""
    out = out or sys.stdout
    if not events:
        out.write(f"nothing in {pretty(where)} yet: the scribe adds to it as it records\n")
        return
    out.write(f"s2t usage {events[0]['t'][:10]} to {events[-1]['t'][:10]}, from {pretty(where)}: counts, never "
              "words\n")
    runs = collections.defaultdict(list)
    for event in events:
        if event["event"] == "command":
            runs[name(event)].append(event)
    if runs:
        out.write(f"\nCommands run{'':16}times  last used   how they ended\n")
        for command, ran in sorted(runs.items(), key=lambda item: (-len(item[1]), item[0])):
            ended = tally(collections.Counter(e.get("outcome", "done") for e in ran))
            via = tally(collections.Counter(VIA[e["via"]] for e in ran if e.get("via") in VIA))
            out.write(f"  {command:26}{len(ran):5}  {ran[-1]['t'][:10]}  {ended}" + (f" ({via})" if via else "") + "\n")
    heard = []
    unknown = [e for e in events if e["event"] == "unknown"]
    if unknown:
        heard.append(("no command matched", len(unknown),
                      "nearest by meaning: " + tally(collections.Counter(e.get("near", "none") for e in unknown))))
    for why, label in DROPPED.items():
        dropped = [e for e in events if e["event"] == "dropped" and e.get("why") == why]
        if dropped:
            heard.append((label, len(dropped), tally(collections.Counter(
                name(e) or (f"nearest by meaning {e['near']}" if e.get("near") else "no command") for e in dropped))))
    for event, label in (("unwoken", 'said without "computer"'), ("asked", '"Did you mean ...?"'),
                         ("learned", "learned (intents.local.yaml)")):
        found = [e for e in events if e["event"] == event]
        if found:
            what = (lambda e: e.get("answer", "none")) if event == "asked" else \
                (lambda e: e.get("intent", "?")) if event == "learned" else name
            heard.append((label, len(found), tally(collections.Counter(what(e) for e in found))))
    spotted = collections.Counter(e.get("outcome") for e in events if e["event"] == "spotted")
    if spotted.get("speech"):
        heard.append(('"computer" only the spotter heard, no command', spotted["speech"],
                      f"{spotted.get('command', 0)} other such lines made a command"))
    if heard:
        out.write("\nHeard, not run\n")
        for label, n, detail in heard:
            out.write(f"  {label:44}{n:5}  {detail}\n")
    made = [e for e in events if e["event"] == "made"]
    if made:
        out.write("\nMade in the tracker by voice\n")
        for kind, n in collections.Counter(e.get("kind", "?") for e in made).most_common():
            fate = (fates or {}).get(kind)
            out.write(f"  {kind:26}{n:5}  {tally(fate) if fate else ''}".rstrip() + "\n")
        if fates is None:
            out.write("  (what became of them shows while the tracker is running)\n")


def settings():
    """actions.yaml's settings, with local.yaml's read on top (s2t/config.py)."""
    path = os.path.join(ROOT, "actions.yaml")
    try:
        with open(path, encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
    except OSError:
        return {}
    return with_local(config, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description="what the scribe's commands are used for: counts, never words")
    ap.add_argument("--days", type=float, help="only the last DAYS days")
    ap.add_argument("--file", help="the log (default: S2T_USAGE, else ~/.cache/s2t/usage.jsonl)")
    ap.add_argument("--no-tracker", action="store_true",
                    help="don't ask the tracker what became of what voice made in it")
    args = ap.parse_args(argv)
    env = os.environ.get("S2T_USAGE", "")
    where = args.file or (env if env.strip() and env.strip().lower() not in OFF else DEFAULT)
    since = datetime.datetime.now() - datetime.timedelta(days=args.days) if args.days else None
    events = load(where, since)
    made = [e for e in events if e["event"] == "made"]
    fates = None
    if made and not args.no_tracker:
        from s2t import local_tools
        config = settings()
        fates = asyncio.run(fates_of(made, local_tools.tracker(config)(dict(config.get("tracker") or {}))))
    report(events, fates, where=where)


if __name__ == "__main__":
    main()
