"""A second opinion on a phrase no command matched (Dispatcher._guess): vimBot's model (vim: model: in actions.yaml,
vLLM on 127.0.0.1:8011) is asked which of the scribe's commands the words after "computer" mean, or none. The phrase
reached it because neither a rule (actions.yaml) nor the examples by meaning (intents.yaml, s2t/intents.py) took it.

Retrieval first: the commands the phrase is nearest to by meaning come first, each with a few of its examples, and every
other command follows by its label alone, so the right one can be picked even when its examples are far from the words
("hang on to that for pasting", when no example says "pasting"). An intent's `about:` in intents.yaml says more of what
it does, in other words for it. The answer is held to one of those commands, or "none", by a JSON schema (vLLM's
structured outputs) at temperature 0, so the model can't invent a command. Its pick runs only on your yes to "Run ...?",
never on its word alone, and the words are saved as an example only if you then say yes to "Save ...?"; the next time,
the examples take them without the model. After a no, "computer, I meant <the command>" (or "that was: ...") saves them
as the command you name instead.

The prompt has to fit the 2,048 tokens vimBot serves the model with (its registry's max_seq_len): the labels of 60-odd
commands take about 800, the nearest commands' examples a few hundred. S2T_GUESS=off keeps the model out (the tests
set it: they never ask a real one).

Every time the model is asked, or would have been, one line of JSON goes to ~/.cache/s2t/guesses.jsonl (guess: trace:
in actions.yaml): when and in which recording, the words heard, the commands nearest by meaning with their scores, the
prompt and the model's raw answer, its pick, your answer to "Run ...?", whether it ran and how that ended, your answer
to "Save ...?", and any "computer, I meant ..." (or "that was: ...") said about the same words: what it named, and
whether that saved them. Said while the question is still open, it is written with the rest; said after, as a line of
its own, {"of": the entry's id, "corrected": ...}, which read() puts back into its entry. It stays on this computer,
like the scribe's log; `python -m s2t.guess` shows it.

    python -m s2t.guess              the last 10, newest last
    python -m s2t.guess --last 50
    python -m s2t.guess --json       each as JSON, with its corrections
"""
import argparse
import asyncio
import json
import os
import sys
import time
import urllib.request

TRACE = os.path.expanduser("~/.cache/s2t/guesses.jsonl")

NEAREST = 8  # commands given with their examples, the nearest by meaning
EXAMPLES = 3  # examples each
ANSWER_WAIT = 30  # seconds for the model's answer: about one once it is up, more while vLLM warms
NOT_GUESSED = {"scribe/learn"}  # a correction of the last phrase, not something a phrase could mean
SYSTEM = ("You read commands spoken to a speech-to-text scribe. The user said the wake word \"computer\", then the "
          "words you are given; no command of the scribe matched them. Decide which one listed command they ask for, "
          "or none if they ask for none of them (ordinary speech, or a request the scribe has no command for). Speech "
          "recognition may have misheard a word or two. Pick a command only if the words clearly ask for it.")


def offered(intents, phrase, nearest=NEAREST, examples=EXAMPLES):
    """The commands the model chooses among, in the prompt's order: (name, label, about, examples), the nearest by
    meaning first, each with the example nearest the phrase and a few more ({text} shown as "..."), then every other
    command with its label alone. Only those set up on this computer: never one of a tool of the author's own that
    isn't (Intents.unset, s2t/commands.py)."""
    near = [name for name, _ in intents.nearest(phrase, k=nearest) if name not in NOT_GUESSED]
    closest = {name: example for name, example, _ in intents.examples_near(phrase, k=nearest)}
    out = []
    rest = [n for n in intents.intents if n not in near and n not in NOT_GUESSED and n not in intents.unset]
    for name in near + rest:
        intent = intents.intents[name]
        shown = []
        if name in near:
            for example in [closest.get(name)] + list(intent.get("examples", [])):
                example = example and str(example).replace("{text}", "...")
                if example and example not in shown:
                    shown.append(example)
                if len(shown) == examples:
                    break
        out.append((name, intents.label(name), intent.get("about", ""), shown))
    return out


def prompt(phrase, commands):
    """The user's message: the commands, then the words."""
    lines = ["Commands (id: what it does; examples of saying it):"]
    for name, label, about, examples in commands:
        line = f"- {name}: {label}" + (f" ({about})" if about else "")
        if examples:
            line += "; e.g. " + "; ".join(f'"{e}"' for e in examples)
        lines.append(line)
    lines += ["", f'The words after "computer": "{phrase}"', 'Which command do they ask for? Answer with its id, or "none".']
    return "\n".join(lines)


def schema(names):
    """The answer's JSON schema: one of the ids, or none."""
    return {"type": "object", "properties": {"command": {"type": "string", "enum": list(names) + ["none"]}},
            "required": ["command"], "additionalProperties": False}


class Guess:
    def __init__(self, conf, url):
        self.url = str(conf.get("url") or url).rstrip("/")  # vimBot's model server, as vim: model: names it
        self.on = conf.get("enabled", True) is not False and \
            os.environ.get("S2T_GUESS", "").lower() not in ("off", "0", "no", "false")  # guess: enabled: false, or the env
        self.nearest = int(conf.get("nearest", NEAREST))
        self.trace = os.path.expanduser(conf.get("trace") or TRACE)  # what happened each time (write, describe)
        self._served = None  # the model's name on the server, as /v1/models gives it
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # this computer only: no proxy

    async def pick(self, phrase, intents):
        """What the model made of the words: {name (the intent it picked, or None for none of them), seconds, model
        (its name on the server), offered (how many commands it chose among), nearest ([intent, score] of those given
        with examples), prompt, answer (its raw reply)}."""
        commands = offered(intents, phrase, self.nearest)
        names = [c[0] for c in commands]
        near = dict(intents.nearest(phrase, k=self.nearest + 1))
        began = time.monotonic()
        if self._served is None:
            models = await asyncio.to_thread(self._call, "/v1/models", None, 10)
            self._served = models["data"][0]["id"]
        text = prompt(phrase, commands)
        body = {"model": self._served, "temperature": 0, "max_tokens": 40,
                "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": text}],
                "structured_outputs": {"json": schema(names)},  # vLLM's: the answer can only be one of these
                "chat_template_kwargs": {"enable_thinking": False}}  # Qwen3.5 thinks unless told not to
        answer = await asyncio.to_thread(self._call, "/v1/chat/completions", body, ANSWER_WAIT)
        try:
            content = answer["choices"][0]["message"]["content"]
            name = json.loads(content)["command"]
        except (KeyError, IndexError, TypeError, ValueError):
            raise RuntimeError(f"vimBot's model answered {str(answer)[:120]!r}") from None
        return {"name": name if name in names else None, "seconds": time.monotonic() - began, "model": self._served,
                "offered": len(names), "prompt": text, "answer": content,
                "nearest": [[c[0], round(near.get(c[0], 0.0), 2)] for c in commands if c[3]]}

    def _call(self, path, body, timeout):
        request = urllib.request.Request(self.url + path, data=json.dumps(body).encode() if body is not None else None,
                                         headers={"Content-Type": "application/json"})
        with self._opener.open(request, timeout=timeout) as response:
            return json.load(response)


# --- the trace: what happened each time ---

def write(entry, path=TRACE):
    """One consultation, as a line of JSON. A trace that can't be written is skipped: it never stops a command."""
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def read(path=TRACE):
    """The consultations, oldest first, each with the corrections said about it afterwards (lines of their own,
    {"of": its id, "corrected": ...}) put back into its "corrected" list. A correction whose entry is gone is left
    out."""
    entries, by_id = [], {}
    try:
        with open(path, encoding="utf-8") as f:
            for line in f:
                try:
                    e = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(e, dict):
                    continue
                if "of" in e:
                    if e["of"] in by_id and isinstance(e.get("corrected"), dict):
                        by_id[e["of"]].setdefault("corrected", []).append(e["corrected"])
                    continue
                entries.append(e)
                if e.get("id"):
                    by_id[e["id"]] = e
    except OSError:
        pass
    return entries


def describe(e):
    """A consultation in a few lines, for `python -m s2t.guess`."""
    lines = [f'{e.get("t", "?").replace("T", " ")}  "{e.get("words", "")}"'
             + (f'  (recording {e["session"]}, at {e["at"]} s)' if e.get("session") else "")]
    if e.get("nearest"):
        lines.append("    nearest by meaning: " + ", ".join(f"{n} {s:.2f}" for n, s in e["nearest"][:5]))
    if not e.get("asked"):
        lines.append(f'    vimBot\'s model not asked: {e.get("why") or "?"}')
    elif e.get("error"):
        lines.append(f'    vimBot\'s model failed: {e["error"]}')
    else:
        pick = f'{e["pick"]} "{e.get("label", "")}"' if e.get("pick") else "none"
        lines.append(f'    vimBot\'s model ({e.get("model", "?")}, {e.get("seconds", 0):.1f} s, of '
                     f'{e.get("offered", "?")} commands): {pick}')
        if e.get("pick"):
            steps = [f'run? {e.get("run", "not asked")}']
            if e.get("ran"):
                steps.append(f'ran: {e.get("outcome", "?")}' + (f' ({e["failure"]})' if e.get("failure") else ""))
            if e.get("save"):
                steps.append(f'save? {e["save"]}' + (" -> saved" if e.get("saved") else ""))
            lines.append("    " + "; ".join(steps))
    lines += ["    then " + corrected(c) for c in e.get("corrected") or []]
    return "\n".join(lines)


def corrected(c):
    """A correction said about the words ("computer, I meant ..."), as `describe` shows it."""
    said = f'"computer, {c["said"]}"' if c.get("said") else f'a correction naming "{c.get("named", "")}"'
    if not c.get("intent"):
        return f"{said}: no command is called that, so nothing was saved"
    what = f'saved as {c["intent"]} "{c.get("label", "")}"' if c.get("saved") else \
        f'not saved: a way to say {c["intent"]} already'
    near = f' (near "{c["near"][0]}" too, {c["near"][1]:.2f})' if c.get("near") else ""
    return f"{said}: {what}{near}"


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m s2t.guess", description="what vimBot's model was asked, and what came of "
                                "it (~/.cache/s2t/guesses.jsonl)")
    p.add_argument("--last", type=int, default=10, help="how many, the newest last (default 10)")
    p.add_argument("--json", action="store_true", help="each as JSON, with its corrections")
    p.add_argument("--file", default=TRACE, help=argparse.SUPPRESS)
    args = p.parse_args(argv)
    entries = read(args.file)[-args.last:] if args.last > 0 else read(args.file)
    if not entries:
        print(f"nothing traced yet in {args.file}")
        return 0
    for e in entries:
        print(json.dumps(e, ensure_ascii=False) if args.json else describe(e) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
