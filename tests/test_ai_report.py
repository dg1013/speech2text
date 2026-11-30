import re
import unittest

from s2t.sinks.ai_report import MINIMUM_WORDS, MOST_PASSAGES, passages, percent, shares


def words(text):
    return len(text.split())


def sentence(n, tag):
    return " ".join(f"{tag}{i}" for i in range(n - 1)) + " end."


class PassagesTest(unittest.TestCase):
    def check(self, text, spans):
        """Every word in exactly one passage, in order, each passage at least the detector's minimum."""
        self.assertEqual(" ".join(text[s:e] for s, e in spans).split(), text.split())
        self.assertTrue(all(a[1] <= b[0] for a, b in zip(spans, spans[1:])))
        if len(spans) > 1:
            self.assertTrue(all(words(text[s:e]) >= MINIMUM_WORDS for s, e in spans), [words(text[s:e]) for s, e in spans])

    def test_a_short_text_is_one_passage(self):
        text = "  \n" + sentence(70, "a") + "\n"
        spans = passages(text)
        self.assertEqual(spans, [(3, len(text) - 1)])
        self.assertEqual(passages("  \n "), [])

    def test_paragraphs_are_the_passages_when_about_the_right_size(self):
        paras = [sentence(n, f"p{k}x") for k, n in enumerate((90, 120, 70, 110))]
        text = "\n\n".join(paras)
        spans = passages(text)
        self.check(text, spans)
        self.assertEqual([text[s:e] for s, e in spans], paras)

    def test_a_long_paragraph_is_cut_at_a_sentence(self):
        text = " ".join(sentence(20, f"s{k}x") for k in range(15))  # one paragraph, 300 words, a sentence every 20
        spans = passages(text)
        self.check(text, spans)
        self.assertTrue(all(text[s:e].endswith("end.") for s, e in spans))
        self.assertTrue(all(80 <= words(text[s:e]) <= 140 for s, e in spans), [words(text[s:e]) for s, e in spans])

    def test_a_pdfs_wrapped_lines_are_cut_where_a_sentence_or_a_bullet_ends(self):
        """pypdf gives one line per printed line: wrapped sentences, and bullets that start with a dot, or with a
        control letter (DEL, which some converters leave) or Word's private-use Symbol bullet."""
        for dot in (chr(0x2022) + " ", " " + chr(0x7f) + " ", chr(0xf0b7) + " "):
            bullets = [dot + sentence(24, f"b{k}x") for k in range(12)]
            text = "EXPERIENCE\n" + "\n".join(re.sub(r"((?:\S+ ){9}\S+) ", r"\1\n", b) for b in bullets)  # 10 a line
            spans = passages(text)
            self.check(text, spans)
            for s, e in spans[1:]:
                self.assertTrue(text[s:e].startswith(dot.strip()), (dot, text[s:s + 20]))  # never within a bullet
            self.assertTrue(text[spans[0][0]:].startswith("EXPERIENCE"))

    def test_a_long_text_gets_longer_passages(self):
        text = "\n\n".join(sentence(50, f"p{k}x") for k in range(400))  # 20,000 words
        spans = passages(text)
        self.check(text, spans)
        self.assertLessEqual(len(spans), MOST_PASSAGES)

    def test_shares_of_the_words(self):
        parts = [{"words": 100, "label": "human"}, {"words": 50, "label": "ai_assisted"}, {"words": 50, "label": "ai"},
                 {"words": 80, "label": None}]  # not scored: left out of the shares
        self.assertEqual(shares(parts), {"human": (1, 100, 0.5), "ai_assisted": (1, 50, 0.25), "ai": (1, 50, 0.25)})
        self.assertEqual([percent(s) for s in (0, 0.004, 0.25, 1)], ["0 %", "<1 %", "25 %", "100 %"])


if __name__ == "__main__":
    unittest.main()
