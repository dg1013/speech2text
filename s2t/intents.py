"""Commands matched by meaning, behind the regular expressions in actions.yaml.

intents.yaml gives each command (an application and an action) example sentences; each is turned into a vector
with a small sentence-embedding model (all-MiniLM-L6-v2, 384 numbers, run on the CPU), and what you say after
"computer" is compared with them all: the nearest example's intent wins when its score is high enough. The
vectors are kept in a NumPy matrix, cached in ~/.cache/s2t/intents.npz (rebuilt when the examples or the model
change); sqlite-vec can take the matrix's place later without changing anything above `Index`.

Scores (cosine, 0..1): at RUN or more, and MARGIN above the runner-up intent, the command runs; between ASK and
RUN the scribe asks "Did you mean ...?"; below, it is no command, and vimBot's model may be asked (s2t/guess.py).
Confirmed matches you agree to save (the scribe asks), and spoken corrections, are added to intents.local.yaml, read
along with intents.yaml. `python -m s2t.intents test "phrase"` shows the nearest
intents with their scores; `eval` runs tests/intents_eval.yaml, the development set the thresholds were tuned on, and
`eval --set heldout` tests/intents_heldout.yaml, phrases never used for tuning; either exits 1 when it misses its
targets (TARGET of the positives right, no negative run) and 2 when the model can't load. Neither reads the phrases
learned on this computer. `add "phrase" intent` teaches by hand.

The intents of a tool of the author's own that isn't set up on this computer (s2t/commands.py, OWN_TOOLS) stay in the
index, so every phrase scores as it would on the author's computer, but they are never named or offered
(Intents.unset): match() reads among all of them, and its caller makes such a reading no command.

The model loads in a thread (about 2 s and 300 MB), so the scribe doesn't wait for it: until it is ready, the
regular expressions alone decide. Loading never goes online: the model is read from the Hugging Face cache.
"""
import dataclasses
import hashlib
import os
import re
import sys
import threading

import yaml

from s2t.canon import canonical

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INTENTS = os.path.join(ROOT, "intents.yaml")
LOCAL = os.path.join(ROOT, "intents.local.yaml")
CACHE = os.path.expanduser("~/.cache/s2t/intents.npz")
RUN, ASK, MARGIN = 0.70, 0.60, 0.08  # tuned with `python -m s2t.intents eval` (tests/intents_eval.yaml); a
# plain sentence only gets here after the wake word
TARGET = 0.9  # the evaluation sets' positives that must find their intent (s2t/intents.py eval)
RUN_BARE = 0.85  # without the wake word (a recording's first line) only a near-certain match runs, and none asks
FILLERS = re.compile(r"\b(?:u+m+|u+h+m*|e+r+m+|a+h+|h+m+|please|computer)\b[\s.,!?…]*", re.I)


def normalize(phrase, keep_case=False, canon=True):
    """The phrase as the examples are written: lower case (unless keep_case), each thing by its one name
    (s2t/canon.py: "what I copied" is "the clipboard"; unless canon=False, for the words a command passes on),
    fillers and punctuation (apart from a colon, a connector) gone, single spaces."""
    text = FILLERS.sub(" ", phrase)
    if canon:
        text = canonical(text)
    text = re.sub(r"[^\w\s:]+", " ", text)
    return " ".join((text if keep_case else text.lower()).split())


def span(phrase, spec):
    """(first, end) of the argument among a normalized phrase's words, or None when it has none. It comes after
    the first connector that follows the first anchor word (longer connectors first: "so that" before "so"); a
    place (places:, "in vim") ends the command's words there too, a connector right after it included ("into vim
    and ..."). Else, with before:, it is the words between the first and a phrase that leads up to an anchor
    ("select {text} as the file", "make {text} the current file"); else, with direct: true, the words after the last
    anchor, less the skip: words right after it ("one question was {text}")."""
    words = phrase.split()
    lower = [w.lower() for w in words]
    if not spec or not words:
        return None
    if spec.get("whole"):  # the whole phrase is the argument: it says, in its own words, which file
        return 0, len(words)
    said = lambda key: [str(c).lower() for c in spec.get(key, [])]  # noqa: E731  str: YAML's "on" is True
    anchors, places = said("anchors"), said("places")
    connectors = sorted(said("after") + places, key=len, reverse=True)
    starts = [i for i, w in enumerate(lower) if w in anchors or w.rstrip(":") in anchors]
    first = starts[0] if starts else -1
    for i in range(first + 1, len(words)):
        if lower[i - 1].endswith(":") and i and ":" in connectors:
            return i, len(words)
        for c in connectors:
            parts = c.split()
            if c != ":" and lower[i:i + len(parts)] == parts:
                at = i + len(parts)
                if c in places:
                    at += next((len(d.split()) for d in connectors if d != ":" and d not in places
                                and lower[at:at + len(d.split())] == d.split()), 0)
                return at, len(words)
    for a in reversed(starts):
        for lead in sorted((b.split() for b in said("before")), key=len, reverse=True):
            at = a - len(lead)
            if at > 1 and lower[at:a] == lead:
                return 1, at
    if spec.get("direct") and starts:
        at = starts[-1] + 1
        while at < len(words) and lower[at] in said("skip"):
            at += 1
        return at, len(words)
    return None


def split(phrase, spec):
    """(the command's own words, its argument) for a normalized phrase (span() says where the argument is); with no
    argument found, (the whole phrase, "")."""
    words, found = phrase.split(), span(phrase, spec)
    if found is None:
        return phrase, ""
    first, end = found
    return " ".join(words[:first] + words[end:]), " ".join(words[first:end]).strip(" :")


def argument(phrase, spec):
    """The words that are the command's argument in the phrase, as said: case, hyphens and apostrophes kept
    ("on-call", "don't"), things named as they were said; "" when there are none. The cut is made on the words as
    said, unless only the canonical form has an anchor word, where "to-do" reads "todo" and "what I copied" reads
    "the clipboard" (the argument is in that form then)."""
    as_said, canon = normalize(phrase, keep_case=True, canon=False), normalize(phrase, keep_case=True)
    anchors = [str(a).lower() for a in (spec or {}).get("anchors", [])]
    anchored = lambda text: any(w in anchors or w.rstrip(":") in anchors for w in text.lower().split())  # noqa: E731
    if anchored(canon) and not anchored(as_said):
        return split(canon, spec)[1]
    found = span(as_said, spec)
    return as_written(phrase, as_said, *found) if found else ""


def as_written(phrase, as_said, first, end):
    """Words first to end of normalize()'s phrase as the phrase itself writes them, punctuation inside them kept;
    a cut that runs to the last word runs to the phrase's end, so a wake word or filler there stays ("back up my
    computer"), less a closing "please"."""
    if first >= end:
        return ""
    blank = FILLERS.sub(lambda m: " " * len(m.group()), phrase)  # normalize()'s words, where they stand in the phrase
    tokens = list(re.finditer(r"[\w:]+", blank))
    if len(tokens) != len(as_said.split()):
        return " ".join(as_said.split()[first:end]).strip(" :")
    stop = len(phrase) if end == len(tokens) else tokens[end - 1].end()
    text = re.sub(r"(?:[\s,]+please)?[\s.,;:!?…]*$", "", phrase[tokens[first].start():stop], flags=re.I)
    return text.strip(" ,.;:!?…")


class Index:
    """The example vectors and the search over them: a NumPy matrix for now."""

    def __init__(self, vectors, rows):
        self.vectors = vectors  # one unit vector per example, in rows' order
        self.rows = rows  # (intent name, example text)
        self.groups = {}  # intent name -> indices of its rows
        for i, (name, _) in enumerate(rows):
            self.groups.setdefault(name, []).append(i)

    def best(self, name, vector):
        """(the intent's best score for the vector, that example)."""
        rows = self.groups.get(name, [])
        if not rows:
            return 0.0, ""
        scores = self.vectors[rows] @ vector
        i = int(scores.argmax())
        return float(scores[i]), self.rows[rows[i]][1]


class Intents:
    def __init__(self, path=INTENTS, local=None, cache=CACHE, extra=(), learned=True):
        """extra: more intents files, read after this one: your own commands' (s2t/local_tools.py). learned=False
        leaves out the phrases learned on this computer (intents.local.yaml), as the evaluations do."""
        self.path, self.cache = path, cache
        self.local = local or os.environ.get("S2T_INTENTS_LOCAL") or LOCAL  # the env var: tests keep out of the repo's
        with open(path, encoding="utf-8") as f:
            config = yaml.safe_load(f) or {}
        self.model_name = config.get("model", "sentence-transformers/all-MiniLM-L6-v2")
        self.intents = {i["intent"]: i for i in config.get("intents", [])}
        for more in extra or ():
            with open(more, encoding="utf-8") as f:
                self.intents.update({i["intent"]: i for i in (yaml.safe_load(f) or {}).get("intents", []) or []})
        self.unset = set()  # intents of tools not set up on this computer (s2t/commands.py): never named or offered
        self.learned = {}
        if learned and os.path.exists(self.local):
            with open(self.local, encoding="utf-8") as f:
                self.learned = {k: list(v) for k, v in (yaml.safe_load(f) or {}).items()}
        self.model = None
        self.index = None
        self.error = None  # why the model isn't available, if it isn't
        self._lock = threading.Lock()

    # --- the model ---

    @property
    def ready(self):
        return self.index is not None

    def start(self, note=None):
        """Load the model and build the index in a thread; note(text) gets the news."""
        threading.Thread(target=self._load, args=(note,), name="intents", daemon=True).start()

    def _load(self, note=None):
        try:
            self.load()
            if note:
                rows = sum(1 for name, _ in self.index.rows if name not in self.unset)  # those set up here
                note(f"commands by meaning ready: {rows} examples for {len(self.intents) - len(self.unset)} intents")
        except Exception as e:  # noqa: BLE001  no model: the regular expressions alone decide
            self.error = str(e)
            if note:
                note(f"commands by meaning unavailable ({e}); only actions.yaml's phrases work")

    def load(self):
        import numpy as np
        for name, value in (("HF_HUB_OFFLINE", "1"), ("TRANSFORMERS_OFFLINE", "1"), ("HF_HUB_DISABLE_TELEMETRY", "1"),
                            ("HF_HUB_DISABLE_PROGRESS_BARS", "1"), ("TRANSFORMERS_VERBOSITY", "error"),
                            ("TOKENIZERS_PARALLELISM", "false")):
            os.environ.setdefault(name, value)  # offline, quiet: no progress bars over the scribe's screen
        from sentence_transformers import SentenceTransformer
        try:
            import transformers
            transformers.utils.logging.disable_progress_bar()
        except Exception:  # noqa: BLE001
            pass
        with self._lock:
            if self.index is not None:
                return
            self.model = SentenceTransformer(self.model_name, device="cpu")
            rows = self._rows()
            key = hashlib.sha256((self.model_name + "\n" + "\n".join(f"{i}\t{e}" for i, e in rows)).encode()).hexdigest()
            vectors = None
            if os.path.exists(self.cache):
                try:
                    saved = np.load(self.cache, allow_pickle=False)
                    if str(saved["key"]) == key:
                        vectors = saved["vectors"]
                except (OSError, ValueError, KeyError):
                    vectors = None
            if vectors is None:
                vectors = self.embed([e for _, e in rows])
                os.makedirs(os.path.dirname(self.cache), exist_ok=True)
                np.savez(self.cache, key=np.array(key), vectors=vectors)
            self.index = Index(vectors, rows)

    def _rows(self):
        """(intent, example), each example with {text} once per filling (typical arguments listed in
        intents.yaml), so a whole phrase compares with whole phrases: "remind me to email the office" against
        "remind me to renew the licence"."""
        rows = []
        for name, intent in self.intents.items():
            fillings = [str(f) for f in intent.get("fillings", [])] or ["it"]
            for example in list(intent.get("examples", [])) + list(self.learned.get(name, [])):
                if "{text}" in example:
                    rows += [(name, normalize(example.replace("{text}", filling))) for filling in fillings]
                else:
                    rows.append((name, normalize(example)))
        return rows

    def embed(self, texts):
        return self.model.encode(list(texts), normalize_embeddings=True, convert_to_numpy=True, batch_size=64)

    # --- matching ---

    def nearest(self, phrase, k=3, every=False):
        """[(intent, score)] for the phrase, best first; [] until the model is ready. As examples_near()."""
        return [(name, score) for name, _, score in self.examples_near(phrase, k, every)]

    def examples_near(self, phrase, k=5, every=False):
        """[(intent, example, score)]: each intent's nearest example to the whole phrase, best first. Those set up on
        this computer, to be named or offered; every: those not set up too, for what the phrase is read as."""
        if not self.ready:
            return []
        vector = self.embed([normalize(phrase)])[0]
        found = [(name, *reversed(self.index.best(name, vector))) for name in self.intents
                 if every or name not in self.unset]
        return sorted(found, key=lambda item: -item[2])[:k]

    def match(self, phrase, bare=False):
        """(intent name, score, "run" | "ask") for what the phrase means, or None. bare: the phrase stands without
        the wake word (a recording's first line): only intents whose rule allows that, and only a near match, since
        an ordinary first sentence must stay speech. Read among every intent, as on the author's computer: the
        caller makes one not set up here no command (s2t/commands.py, Grammar.here)."""
        ranked = [(name, score) for name, score in self.nearest(phrase, k=len(self.intents), every=True)
                  if not bare or self.intents[name]["rule"].get("bare")]
        if not ranked:
            return None
        name, score = ranked[0]
        runner_up = ranked[1][1] if len(ranked) > 1 else 0.0
        if score >= (RUN_BARE if bare else RUN) and score - runner_up >= MARGIN:
            return name, score, "run"
        if score >= ASK and not bare:
            return name, score, "ask"
        return None

    def argument_of(self, phrase, name):
        return argument(phrase, self.intents[name].get("argument"))

    def label(self, name):
        return self.intents[name].get("label", name)

    def find_intent(self, said):
        """The intent whose label or examples the words name ("edit the clipboard"), for a spoken correction; None
        when they name none, or one not set up on this computer."""
        found = self.match(said)
        return found[0] if found and found[0] not in self.unset else None

    # --- learning ---

    def _example(self, phrase, name):
        """(the phrase as an example of the intent: its argument as {text}; whether it has an argument)."""
        head, text = split(normalize(phrase), self.intents[name].get("argument"))
        return (f"{head} {{text}}" if text else head), bool(text), head

    def knows(self, phrase, name):
        """Whether learn() would add nothing: the phrase is an example of the intent already, or no example at all
        (no words beyond its argument, or no such intent)."""
        if name not in self.intents:
            return True
        example, _, head = self._example(phrase, name)
        return not head or example in self.learned.get(name, []) or \
            normalize(example) in map(normalize, self.intents[name].get("examples", []))

    def learn(self, phrase, name):
        """Add the phrase as an example of the intent (its argument as {text}), in intents.local.yaml and in the
        index."""
        if self.knows(phrase, name):
            return False
        example, text, head = self._example(phrase, name)
        self.learned.setdefault(name, []).append(example)
        with open(self.local, "w", encoding="utf-8") as f:
            f.write("# Phrases learned from confirmed matches and spoken corrections (s2t/intents.py); edit freely.\n")
            yaml.safe_dump(self.learned, f, sort_keys=True, allow_unicode=True)
        if self.ready:
            import numpy as np
            with self._lock:
                fillings = [str(f) for f in self.intents[name].get("fillings", [])] or ["it"]
                new = [normalize(example.replace("{text}", f)) for f in fillings] if text else [head]
                vectors = self.embed(new)
                self.index = Index(np.vstack([self.index.vectors, vectors]), self.index.rows + [(name, e) for e in new])
        return True


# --- the command line ---

SETS = {"dev": (os.path.join(ROOT, "tests", "intents_eval.yaml"), "development set: the thresholds were tuned on it"),
        "heldout": (os.path.join(ROOT, "tests", "intents_heldout.yaml"), "held-out set: never used for tuning")}


@dataclasses.dataclass
class Result:
    """An evaluation set's outcome. right: positives that found their intent (to run, or to ask about); wrong_run:
    positives that would run another command; examples: positives that are word for word an example of intents.yaml,
    which say nothing of phrases it hasn't seen; ran / asked: negatives that would run a command, or ask about one."""
    right: int = 0
    positives: int = 0
    in_ask_band: int = 0
    wrong_run: int = 0
    wrong_text: int = 0
    examples: int = 0
    ran: int = 0
    asked: int = 0
    negatives: int = 0

    @property
    def met(self):
        return self.right >= TARGET * self.positives and self.ran == 0

    def __iter__(self):  # as evaluate() returned it before: (right, positives, ran, asked), for callers that unpack it
        return iter((self.right, self.positives, self.ran, self.asked))

    def __getitem__(self, i):
        return tuple(self)[i]


def examples_of(intents):
    """Every example of every intent as the index holds it (normalized, {text} filled in)."""
    found = set()
    for intent in intents.intents.values():
        fillings = [str(f) for f in intent.get("fillings", [])] or ["it"]
        for example in intent.get("examples", []):
            found.update(normalize(example.replace("{text}", f)) for f in fillings) if "{text}" in example \
                else found.add(normalize(example))
    return found


def evaluate(intents, path=SETS["dev"][0], out=None, title=None):
    """Run an evaluation set (the development one unless path names another); returns its Result."""
    out = out or sys.stdout
    with open(path, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    known = examples_of(intents)
    r, lines = Result(), []
    for case in data.get("positives", []):
        r.positives += 1
        found = intents.match(case["say"])
        got = found[0] if found else None
        ok = got == case["intent"]
        r.right += ok
        r.in_ask_band += bool(found and found[2] == "ask")
        r.wrong_run += bool(found and not ok and found[2] == "run")
        r.examples += normalize(case["say"]) in known
        text = normalize(intents.argument_of(case["say"], case["intent"])) if ok else ""
        mark = "ok " if ok else "XX "
        lines.append(f"  {mark} {case['say'][:60]:60} -> {got or '-'} {found[1]:.2f} {found[2]}" if found
                     else f"  {mark} {case['say'][:60]:60} -> - (nearest {intents.nearest(case['say'], 1)})")
        if ok and case.get("text") and normalize(case["text"]) != text:
            r.wrong_text += 1
            lines.append(f"        argument: wanted {case['text']!r}, got {text!r}")
    for sentence in data.get("negatives", []):
        r.negatives += 1
        found = intents.match(sentence)
        if found:
            if found[2] == "run":
                r.ran += 1
            else:
                r.asked += 1
            lines.append(f"  !! negative taken as {found[0]} {found[1]:.2f} {found[2]}: {sentence}")
    out.write("\n".join(lines) + "\n")
    if title:
        out.write(f"{title}\n")
    out.write(f"positives: {r.right}/{r.positives} right ({100 * r.right / max(r.positives, 1):.0f}%), "
              f"{r.in_ask_band} in the ask band, {r.wrong_run} would run another command, {r.wrong_text} with the "
              f"argument cut wrong; {r.examples} are examples of intents.yaml word for word\n")
    out.write(f"negatives: {r.ran}/{r.negatives} would run, {r.asked} would ask\n")
    return r


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="commands matched by meaning: test, eval, add")
    sub = ap.add_subparsers(dest="cmd", required=True)
    t = sub.add_parser("test", help="the nearest intents for a phrase")
    t.add_argument("phrase")
    e = sub.add_parser("eval", help="run an evaluation set: exit 1 if it misses its targets, 2 if the model can't load")
    e.add_argument("--set", choices=sorted(SETS), default="dev",
                   help="dev: tests/intents_eval.yaml, the thresholds' tuning set (the default); heldout: "
                        "tests/intents_heldout.yaml, never tuned on")
    a = sub.add_parser("add", help="teach a phrase as an example of an intent")
    a.add_argument("phrase")
    a.add_argument("intent")
    sub.add_parser("list", help="the intents and how many examples each has")
    args = ap.parse_args(argv)
    intents = Intents(learned=args.cmd != "eval")  # an evaluation reads the repo's examples only
    if args.cmd == "list":
        for name, intent in intents.intents.items():
            n = len(intent.get("examples", [])) + len(intents.learned.get(name, []))
            print(f"  {name:24} {n:3} examples  {intent.get('label', '')}")
        return
    try:
        intents.load()
    except Exception as e:  # noqa: BLE001  no model, no package: say so, rather than a traceback
        print(f"the matcher by meaning can't load {intents.model_name}: {e}", file=sys.stderr)
        return 2
    if args.cmd == "test":
        found = intents.match(args.phrase)
        print(f"normalized: {normalize(args.phrase)!r}")
        for name, example, score in intents.examples_near(args.phrase, k=5):
            print(f"  {score:.2f}  {name:24} ~ {example!r}")
        if found:
            print(f"-> {found[2]}: {found[0]} ({intents.label(found[0])}), argument {intents.argument_of(args.phrase, found[0])!r}")
        else:
            print("-> no command")
    elif args.cmd == "eval":
        path, title = SETS[args.set]
        result = evaluate(intents, path, title=f"{os.path.relpath(path, ROOT)}, the {title}")
        if not result.met:
            print(f"FAILED: the target is {TARGET:.0%} of the positives right and no negative run", file=sys.stderr)
            return 1
        return 0
    elif args.cmd == "add":
        print("learned" if intents.learn(args.phrase, args.intent) else "already known, or no such intent")


if __name__ == "__main__":
    sys.exit(main())
