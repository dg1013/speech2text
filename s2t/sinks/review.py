"""A resume's fit for a job, reviewed by Claude Code ("computer, check suitability for <job> using the resume
<name>"): the scribe finds the resume by the name said (s2t/files.py), then opens
Claude Code in a terminal window beside its own (scripts/review_window.sh), asked to use the review skill named in
local.yaml (review: skill:) on the words as heard and that resume. On the author's computer the skill finds the job's
application in the tracker, asks you in its window when it is unsure, and records the review there. Claude Code runs
in the cloud: the resume and the job's posting are sent to it, the one exception to the scribe's local-only rule.
The program it starts is named in local.yaml too (review: command:).
"""
import os
import re
import time

from s2t.sinks.vim_folder import open_window, terminal

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LAUNCH = os.path.join(ROOT, "scripts", "review_window.sh")
REQUESTS = os.path.expanduser("~/.cache/s2t/reviews")  # each request as sent, to look at afterwards
TITLE = "s2t: resume review"
FILE = r"(?:r[eé]sum[eé]|cv|file|document)"
NAMED = re.compile(rf"(?:\b(?:using|use|with|from|on|against|at)\s+(?:the\s+|my\s+|this\s+)?{FILE}\b[\W_]*"
                   rf"(?:(?:called|named|titled)\b[\W_]*)?|\b{FILE}\s+(?:called|named|titled)\b[\W_]*)(?P<name>.+)", re.I)
REQUEST = re.compile(r"\b(?:suitab\w*|suit\W*ability|good\W+ability|fit\w*|match\w*|check\w*|review\w*|tailor\w*|role|"
                     r"roll|job|position)\b", re.I)  # words of the request, which end a resume's name
FOR_JOB = re.compile(r"[\W_]+(?:for|and|to|against)\b(?=.*\b(?:role|roll|job|position|suitab\w*|check\w*|fit\w*)\b)",
                     re.I)
SENTENCE = re.compile(r"(?<=[.!?…])\s+")


def resume_name(words):
    """The resume's name as said, with the folder it is in if that was said too, from the words of the request; ""
    when they name none. It follows "using the resume" (or file, CV) and ends where the words go back to the
    request: a sentence of its own ("... from the documents folder. Check suitability for ..."), or "for the ...
    role"."""
    m = NAMED.search(words)
    if not m:
        return ""
    kept = []
    for sentence in SENTENCE.split(m["name"]):
        if kept and REQUEST.search(sentence):
            break
        kept.append(sentence if kept else FOR_JOB.split(sentence, 1)[0])
    return " ".join(kept).strip(" \t.,;:!?")


def windows_path(path):
    """/mnt/d/work/a.docx -> D:\\work\\a.docx; None for a path only WSL has."""
    m = re.match(r"/mnt/([a-z])/(.*)", path)
    return f"{m[1].upper()}:\\" + m[2].replace("/", "\\") if m else None


def request(words, skill, resume=None, missing=None):
    """What Claude Code is asked: the words as heard, and the resume the scribe found (a Found), or, when a name was
    said but no file fits it, missing: (that name, the folders looked in)."""
    lines = [f"Use the {skill} skill. This request was spoken to my speech-to-text scribe, so a word may be misheard "
             '(a name a letter off, a word split in two, or one heard as another that sounds like it):', "", f'"{words}"',
             ""]
    if resume:
        shown = windows_path(resume.path)
        lines.append(f"The resume it names, which the scribe found: {resume.path}" + (f" ({shown})" if shown else ""))
    elif missing:
        lines.append(f'The scribe found no file called anything like "{missing[0]}" in {", ".join(missing[1])}: look '
                     "there to find the resume it means, and ask me if more than one could be it.")
    return "\n".join(lines) + "\n"


class Review:
    def __init__(self, conf):
        self.dir = os.path.expanduser(conf["dir"]) if conf.get("dir") else None  # local.yaml's review: dir:
        self.skill = conf.get("skill", "resume-review")
        self.command = os.path.expanduser(conf["command"]) if conf.get("command") else None  # review: command:

    async def open(self, text, spot, note):
        """The request into a file of its own, and Claude Code opened on it in a window of its own; the file's path."""
        if not self.command:
            raise RuntimeError("the program to review with isn't set: give it as review: command: in local.yaml")
        if not os.access(self.command, os.X_OK):
            raise RuntimeError(f"Claude Code isn't at {self.command} (review: command: in local.yaml)")
        if not self.dir:
            raise RuntimeError("the folder to start Claude Code in isn't set: give it as review: dir: in local.yaml")
        if not os.path.isdir(self.dir):
            raise RuntimeError(f"there is no folder {self.dir} to start Claude Code in (review: dir: in local.yaml)")
        os.makedirs(REQUESTS, exist_ok=True)
        path = os.path.join(REQUESTS, time.strftime("%Y-%m-%d_%H%M%S") + ".txt")
        with open(path, "w", encoding="utf-8") as f:
            f.write(text)
        await open_window(lambda at: terminal(LAUNCH, [self.command, self.dir, path], TITLE, at), spot, note,
                          "Claude Code")
        return path
