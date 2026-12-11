"""What you say, spelled as the rules (actions.yaml) and the examples (intents.yaml) spell it: canonicalize() turns
the ways of naming one thing into one name before any rule, or the matcher by meaning, reads the phrase.

    "edit my newest copied line in vim"             ->  "edit the clipboard in vim"
    "put what I just copied into vim"               ->  "put the clipboard into vim"
    "Vimbit, open the flip board"                   ->  "vimbot, open the clipboard"
    "put a to-do in the tracker"                    ->  "put a todo in the tracker"

The names take Whisper's spellings ("flipboard", "clip board", "Vimbit", "them bot") and the other ways of saying
the clipboard's text; Whisper puts commas and stops where the speaker breathed, so punctuation may fall between the
words of a name. A new way of saying a thing goes here once, and both layers get it. The words a command passes on
(the text to type, a note's words) are restored as they were said (restore()), so "type what I copied" types those
words, not "the clipboard".
"""
import re

BOARD = r"(?:clip|flip)[\W_]*board"
ARTICLE = r"(?:(?:the|my)[\W_]+)?"
RECENT = r"(?:most[\W_]+)?(?:recent(?:ly)?|last|latest|newest|previous(?:ly)?)"
THING = r"(?:item|text|thing|entry|content|contents|stuff|bit|one|line|lines|snippet)"
FROM_BOARD = r"(?:[\W_]+(?:from|of|on|in)[\W_]+(?:the[\W_]+)?" + BOARD + r")?"  # "my newest copied line from the clipboard"
NAMES = [  # (name, pattern, its one spelling); where two could start at the same word, the earlier wins. Your own commands'
    # package may add its own (add())
    ("recent_copy", rf"\b{ARTICLE}{RECENT}[\W_]+(?:{BOARD}[\W_]+)?(?:copied|copy)(?:[\W_]+{THING})?{FROM_BOARD}\b", "the clipboard"),
    ("what_i_copied", rf"\b(?:what(?:ever)?|the[\W_]+(?:thing|text|stuff))[\W_]+(?:i|i've|i[\W_]+have|i[\W_]+had)[\W_]+"
                      rf"(?:just[\W_]+|last[\W_]+|recently[\W_]+|most[\W_]+recently[\W_]+)?copied{FROM_BOARD}\b", "the clipboard"),
    ("board_entry", rf"\b(?:the|my)[\W_]+{RECENT}[\W_]+{BOARD}[\W_]+{THING}\b", "the clipboard"),
    ("board_text", rf"\bthe[\W_]+{BOARD}[\W_]+(?:text|contents?|copy|item|entry)\b", "the clipboard"),
    ("copied_text", rf"\b(?:the[\W_]+)?copied[\W_]+{THING}{FROM_BOARD}\b", "the clipboard"),
    ("board", rf"\b{BOARD}\b", "clipboard"),
    ("vimbot", r"\bvim[\W_]*(?:bot|bit|ba|b)\b", "vimbot"),
    ("thembot", r"\bthem[\W_]*bot\b", "vimbot"),
    ("todo", r"\bto[\W_]*do\b", "todo"),  # "to-do", which loses its hyphen in intents.py's normalize()
]


def add(names):
    """More names after NAMES, as your own commands' package adds its own (s2t/local_tools.py): a phrase read from then
    on has them too. A name that is there already stays as it is."""
    global PATTERN, SPELLING
    NAMES.extend(entry for entry in names if entry[0] not in {name for name, *_ in NAMES})
    PATTERN = re.compile("|".join(f"(?P<{name}>{pattern})" for name, pattern, _ in NAMES), re.I)
    SPELLING = {name: spelling for name, _, spelling in NAMES}


add([])


def canonicalize(text):
    """(the text with each name in its one spelling, the spans replaced: (start, end) in the result, (start, end)
    in the text)."""
    out, spans, last, length = [], [], 0, 0
    for m in PATTERN.finditer(text):
        spelling = SPELLING[m.lastgroup]
        out.append(text[last:m.start()])
        length += m.start() - last
        spans.append((length, length + len(spelling), m.start(), m.end()))
        out.append(spelling)
        length += len(spelling)
        last = m.end()
    out.append(text[last:])
    return "".join(out), spans


def canonical(text):
    return canonicalize(text)[0]


def restore(text, spans, start, end):
    """The words of the text, as said, that stand where [start, end) of its canonical form is; a replaced name
    comes back whole."""
    return text[_back(spans, start, False):_back(spans, end, True)]


def _back(spans, at, is_end):
    shift = 0
    for c_start, c_end, o_start, o_end in spans:
        if at <= c_start:
            return at + (o_start - c_start)
        if at < c_end:  # inside a replaced name
            return o_end if is_end else o_start
        shift = o_end - c_end
    return at + shift
