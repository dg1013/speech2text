"""The AI check's report: which parts of the checked text read as human-written, AI-assisted or
AI-generated, the way opentextdetector.com marks a paper's sentences. The detector's model (EditLens) scores a
passage, not a sentence: its own scan cuts a document into chunks of about 1000 tokens, too coarse to say which
part is which, so the text is cut here into passages of about 100 words, at paragraph, line or sentence ends, and
each one is scored on its own (s2t/sinks/detector.py). The PDF shows how much of the text each label covers, a
table of the passages, and the text with each passage marked.

This file imports only the standard library at the top: the PDF is drawn with reportlab, which the s2t
environment lacks and the detector's own environment has (its backend draws its reports with it), so the
detector's Python runs this file: `python -I ai_report.py report.pdf < report.json`.
"""
import datetime
import json
import os
import re
import sys

MINIMUM_WORDS = 50  # the detector's least for one scan
TARGET_WORDS = 100
MOST_PASSAGES = 90  # one batch takes 100 documents at most
LABELS = {"human": "Human-written", "ai_assisted": "AI-assisted", "ai": "AI-generated"}
ORDER = ("human", "ai_assisted", "ai")
COLORS = {"human": ("#2f7d4f", "#e3f2e8"), "ai_assisted": ("#9a5b00", "#fdf0d5"), "ai": ("#b3261e", "#fbe1df"),
          None: ("#666666", "#eeeeee")}  # label: (ink, tint)
SENTENCE_END = re.compile(r"[.!?…][\"'”’)\]]*$")
# A PDF's bullet may come out of its text as a control letter (DEL, Windows-1252's 0x95) or a private-use symbol
# (Word's Symbol and Wingdings bullets).
DOTS = r"\u2022\u25cf\u25aa\u25e6\u2023\u2219\x7f\x95\ue000-\uf8ff"
BULLET = re.compile(rf"^(?:[-*+·–—{DOTS}]|\(?\d{{1,2}}[.)]|\(?[a-z][.)])$|^[{DOTS}]")
FONTS = "/usr/share/fonts/truetype/dejavu"  # DejaVu Sans has the letters the PDF's own Helvetica lacks
# Measured for this model on public text only: 400 passages of human-written manual pages and software licenses,
# all older than AI writing tools.
MEASURED = {"DarrenJiaImbue/editlens-qwen3-4b-merged-v3": (
    "How sure a mark is: on human-written text from before AI writing tools (400 passages of manual pages and "
    "software licenses), 4.5 % of the passages scored 0.20 or more and 0.5 % scored 0.40 or "
    "more; none reached 0.50. Formal legal text was marked most often (the GPL: 21 % at 0.20). Two human paragraphs "
    "lightly reworded by an AI scored 0.32 and 0.55. So a passage just over 0.20 is weak evidence of AI help, and "
    "one over 0.50 strong evidence.")}


def _line(text, at):
    """The line from at to its end."""
    end = text.find("\n", at)
    return text[at:end if end >= 0 else len(text)]


def _heading(line):
    """A short line with no sentence in it: a heading, or a job title over its bullets."""
    words = line.split()
    return 0 < len(words) <= 6 and not re.search(r"[.!?,;:]$", line.strip())


def _strength(text, before, word):
    """How well the text breaks between two words: 3 at a paragraph (or a page), 2 at a line that ends a sentence
    or a list item or comes before a bullet or a heading, 1 at a sentence within a line, 0 at another line end (a
    wrapped line, in a PDF), -1 within a line."""
    gap = text[before[1]:word[0]]
    prev, nxt = text[before[0]:before[1]], text[word[0]:word[1]]
    if gap.count("\n") >= 2:
        return 3
    ended = SENTENCE_END.search(prev)
    if "\n" in gap:
        return 2 if ended or prev.endswith((":", ";")) or BULLET.search(nxt) or _heading(_line(text, word[0])) else 0
    if ended and (nxt[:1].isupper() or nxt[:1].isdigit() or nxt[:1] in "\"'“‘(["):
        return 1
    return -1


def passages(text, target=TARGET_WORDS, low=MINIMUM_WORDS):
    """(start, end) of each passage, in characters: the text's words cut into passages of about target words and
    never fewer than low, where the text breaks best (a paragraph a little away from the target beats a sentence
    on it). A text under twice low is one passage; a long one gets longer passages, MOST_PASSAGES at most."""
    words = [m.span() for m in re.finditer(r"\S+", text)]
    n = len(words)
    if n < 2 * low:
        return [(words[0][0], words[-1][1])] if words else []
    target = max(target, low, -(-n // MOST_PASSAGES))
    strength = [0] + [_strength(text, words[i - 1], words[i]) for i in range(1, n)]
    while len(cuts := _cut(strength, target, low)) > MOST_PASSAGES + 1:  # breaks short of the target: longer ones
        target = target * 5 // 4
    return [(words[s][0], words[e - 1][1]) for s, e in zip(cuts, cuts[1:])]


def _cut(strength, target, low):
    """The word indexes where passages start, and the number of words at the end."""
    n, cuts, a = len(strength), [0], 0
    while n - a > target * 3 // 2:
        lo, hi = a + low, min(a + 2 * target, n - low)
        a = max(range(lo, hi + 1), key=lambda i: strength[i] - abs(i - a - target) / (0.4 * target))
        cuts.append(a)
    return cuts + [n]


def shares(parts):
    """{label: (passages, words, share of the scored words)} over the passages that have a score."""
    scored = [p for p in parts if p.get("label") in LABELS]
    total = sum(p["words"] for p in scored) or 1
    return {label: (sum(1 for p in scored if p["label"] == label),
                    sum(p["words"] for p in scored if p["label"] == label),
                    sum(p["words"] for p in scored if p["label"] == label) / total) for label in ORDER}


def percent(share):
    return f"{share * 100:.0f} %" if share == 0 or share >= 0.01 else "<1 %"


# --- the PDF (reportlab: the detector's Python runs this part) ---

def _fonts():
    """(regular, bold): DejaVu Sans if it is installed, else the PDF's own Helvetica."""
    from reportlab.lib.fonts import addMapping
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    regular, bold = os.path.join(FONTS, "DejaVuSans.ttf"), os.path.join(FONTS, "DejaVuSans-Bold.ttf")
    if not (os.path.isfile(regular) and os.path.isfile(bold)):
        return "Helvetica", "Helvetica-Bold"
    pdfmetrics.registerFont(TTFont("Body", regular))
    pdfmetrics.registerFont(TTFont("Body-Bold", bold))
    for italic in (0, 1):  # <b> in a paragraph finds the bold face through this mapping; there is no italic
        addMapping("Body", 0, italic, "Body")
        addMapping("Body", 1, italic, "Body-Bold")
    return "Body", "Body-Bold"


def _when(stamp):
    """"24 Oct 2026, 15:34" in this computer's time, from the detector's UTC timestamp."""
    try:
        return datetime.datetime.fromisoformat(stamp).astimezone().strftime("%d %b %Y, %H:%M").lstrip("0")
    except (TypeError, ValueError):
        return str(stamp or "")


def _shown(text):
    """The text with a PDF's odd letters made readable: bullets that came out as DEL or a private-use symbol, and
    Windows-1252 letters read as control codes (0x95 a bullet, 0x96 a dash, 0x93 a quote); other control codes go."""
    out = []
    for ch in text:
        code = ord(ch)
        if ch == "\x7f" or 0xE000 <= code <= 0xF8FF:
            out.append("•")
        elif 0x80 <= code <= 0x9F:
            out.append(bytes([code]).decode("cp1252", errors="ignore"))
        elif code >= 32 or ch in "\n\t":
            out.append(ch)
    return "".join(out)


def _marked(text):
    """Text for a reportlab paragraph: readable, escaped, its line breaks kept, runs of blank lines made one."""
    from xml.sax.saxutils import escape
    text = re.sub(r"\n[ \t]*\n(?:[ \t]*\n)+", "\n\n", _shown(text).strip())
    return escape(text).replace("\n", "<br/>")


def render(report, path):
    """Write the report (the dict main() reads) to path as a PDF."""
    from reportlab.graphics.shapes import Drawing, Rect
    from reportlab.lib import colors
    from reportlab.lib.pagesizes import letter
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import KeepTogether, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle
    regular, bold = _fonts()
    ink = {k: colors.HexColor(v[0]) for k, v in COLORS.items()}
    tint = {k: colors.HexColor(v[1]) for k, v in COLORS.items()}
    body = ParagraphStyle("body", fontName=regular, fontSize=9.5, leading=13.5)
    small = ParagraphStyle("small", body, fontSize=8, leading=10.5, spaceAfter=4,
                           textColor=colors.HexColor("#444444"))
    title = ParagraphStyle("title", body, fontName=bold, fontSize=20, leading=24)
    heading = ParagraphStyle("heading", body, fontName=bold, fontSize=12.5, leading=16, spaceBefore=12, spaceAfter=5,
                             keepWithNext=1)
    name = ParagraphStyle("name", body, fontName=bold, fontSize=12, leading=15)
    cell = ParagraphStyle("cell", body, fontSize=8.5, leading=11)

    text, th = report["text"], report["thresholds"]
    parts = report.get("passages") or []
    whole = not parts
    if whole:  # no passage scores: the whole text is the one passage
        parts = [{"start": 0, "end": len(text), "words": report.get("words") or len(text.split()),
                  "score": report.get("score"), "label": report.get("label")}]
    counts = shares(parts)
    width = letter[0] - 1.5 * inch

    story = [Paragraph("AI-text check", title), Spacer(1, 4), Paragraph(_marked(report["name"]), name),
             Paragraph(_marked(" · ".join(filter(None, [
                 f"Checked {_when(report.get('checked'))}", f"{report.get('model', 'the detector')} on this computer",
                 f"{report.get('words') or 0:,} words",
                 f"{len(parts)} passage{'s' if len(parts) != 1 else ''}" if not whole else ""]))), small),
             Paragraph("How much of it reads as AI-written", heading)]

    big = ParagraphStyle("big", body, fontName=bold, fontSize=17, leading=21)
    stats = Table([[[Paragraph(f'<font color="{COLORS[k][0]}"><b>{LABELS[k]}</b></font>', cell),
                     Paragraph(percent(counts[k][2]), big),
                     Paragraph(f'of the words · {counts[k][0]} passage{"s" if counts[k][0] != 1 else ""}', cell)]
                    for k in ORDER]], colWidths=[width / 3] * 3)
    stats.setStyle(TableStyle([("BACKGROUND", (i, 0), (i, 0), tint[k]) for i, k in enumerate(ORDER)]
                              + [("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 6),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 8), ("LEFTPADDING", (0, 0), (-1, -1), 8)]))
    bar, x = Drawing(width, 12), 0.0
    for k in ORDER:
        if counts[k][2] > 0:
            bar.add(Rect(x, 0, width * counts[k][2], 12, fillColor=ink[k], strokeColor=None))
            x += width * counts[k][2]
    story += [stats, Spacer(1, 6), bar, Spacer(1, 8)]

    score, label = report.get("score"), report.get("label")
    if score is not None:
        story.append(Paragraph(
            f"The whole text, scored at once: <b>{score:.2f}</b>, "
            f'<font color="{COLORS.get(label, COLORS[None])[0]}"><b>{LABELS.get(label, label)}</b></font> '
            f"(human-written below {th['human_below']:.2f}, AI-generated at or above {th['ai_at_or_above']:.2f})."
            + ("" if whole else " Each passage was scored on its own as well, so the passages' marks need not "
                                "agree with the whole text's."), body))
    if whole:
        story.append(Paragraph("The passages couldn't be scored one by one, so the whole text is marked as one.",
                               body))

    rows = [[Paragraph(f"<b>{h}</b>", cell) for h in ("#", "Marked", "Score", "Words", "Begins")]]
    for i, p in enumerate(parts, 1):
        first = " ".join(text[p["start"]:p["end"]].split()[:14])
        rows.append([Paragraph(str(i), cell),
                     Paragraph(f'<font color="{COLORS.get(p.get("label"), COLORS[None])[0]}"><b>'
                               f'{LABELS.get(p.get("label"), "no score")}</b></font>', cell),
                     Paragraph("" if p.get("score") is None else f"{p['score']:.2f}", cell),
                     Paragraph(str(p["words"]), cell), Paragraph(_marked(first) + " …", cell)])
    table = Table(rows, colWidths=[0.35 * inch, 1.2 * inch, 0.6 * inch, 0.6 * inch, width - 2.75 * inch],
                  repeatRows=1)
    table.setStyle(TableStyle([("BACKGROUND", (0, i), (-1, i), tint.get(p.get("label"), tint[None]))
                               for i, p in enumerate(parts, 1)]
                              + [("LINEBELOW", (0, 0), (-1, 0), 0.6, colors.HexColor("#999999")),
                                 ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 2),
                                 ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    story += [Paragraph("Passages", heading), table, Paragraph("How to read this", heading)]
    notes = [
        "The score is the detector model's estimate of how much of a passage an AI wrote or rewrote, from 0 "
        "(untouched human writing) to 1 (entirely AI-written). It is not a probability, and no score proves who "
        f"wrote a text. Marks: below {th['human_below']:.2f} human-written; {th['human_below']:.2f} to "
        f"{th['ai_at_or_above']:.2f} AI-assisted; {th['ai_at_or_above']:.2f} or more AI-generated (this "
        "workspace's thresholds).",
        f"The text was cut into passages of about {TARGET_WORDS} words, at paragraph, line or sentence ends, and "
        "each passage was scored on its own. A short or list-like passage, such as a resume's bullets, gives the "
        "model little to go on.",
        MEASURED.get(report.get("model_id"), ""),
        "opentextdetector.com marks single sentences, with a larger model (a Qwen3.6 35B adapter) and cut-offs set "
        "for 1 false mark in 100 on human writing. This check runs the detector's EditLens model on this computer, "
        "which scores passages rather than sentences.",
    ]
    story += [Paragraph(_marked(n), small) for n in notes if n]

    section = [Paragraph("The text, passage by passage", heading)]  # kept with the first passage, on its page
    for i, p in enumerate(parts, 1):
        lab = p.get("label")
        head = Paragraph(f'<font color="{COLORS.get(lab, COLORS[None])[0]}"><b>{i} · '
                         f'{LABELS.get(lab, "no score")}</b></font>'
                         + ("" if p.get("score") is None else f" · {p['score']:.2f}") + f" · {p['words']} "
                         "words", cell)
        para = Paragraph(_marked(text[p["start"]:p["end"]]),
                         ParagraphStyle(f"p{i}", body, backColor=tint.get(lab, tint[None]), borderPadding=(5, 6),
                                        leftIndent=6, rightIndent=6, spaceAfter=12))
        if p["words"] < 250:
            story.append(KeepTogether(section + [head, Spacer(1, 6), para]))
        else:  # too long to keep on one page with its heading: let it run over
            story += [KeepTogether(section + [head]), Spacer(1, 6), para]
        section = []

    def footer(canvas, doc):
        canvas.saveState()
        canvas.setFont(regular, 7.5)
        canvas.setFillColor(colors.HexColor("#777777"))
        canvas.drawString(0.75 * inch, 0.5 * inch, f"AI-text check · {report['name'][:80]}")
        canvas.drawRightString(letter[0] - 0.75 * inch, 0.5 * inch, f"page {doc.page}")
        canvas.restoreState()

    SimpleDocTemplate(path, pagesize=letter, leftMargin=0.75 * inch, rightMargin=0.75 * inch, topMargin=0.7 * inch,
                      bottomMargin=0.8 * inch, title=f"AI-text check: {report['name']}",
                      author="s2t").build(story, onFirstPage=footer, onLaterPages=footer)


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: python -I ai_report.py REPORT.pdf < report.json")
    render(json.load(sys.stdin), sys.argv[1])


if __name__ == "__main__":
    main()
