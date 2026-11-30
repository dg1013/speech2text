import datetime
import unittest

from s2t.notes import paragraphs, render


def seg(start, end, text):
    return {"start": start, "end": end, "speaker": 1, "text": text}


class ParagraphsTest(unittest.TestCase):
    def test_segments_join_as_the_server_spelled_them(self):
        paras = paragraphs([seg(5.6, 7.9, ' "Sentence three ends here'), seg(10.2, 12.0, '." Sentence four.')])
        self.assertEqual(paras, [(5.6, '"Sentence three ends here." Sentence four.')])

    def test_a_long_pause_starts_a_paragraph_and_a_short_one_does_not(self):
        paras = paragraphs([seg(0.2, 4.0, " One."), seg(6.9, 9.0, " Two."), seg(12.5, 14.0, " Three.")], pause=3.0)
        self.assertEqual(paras, [(0.2, "One. Two."), (12.5, "Three.")])

    def test_new_paragraph_said_at_the_end_or_start_of_a_segment(self):
        paras = paragraphs([seg(0, 2, " First. New paragraph."), seg(3, 5, " Second."),
                            seg(6, 8, " New paragraph. Third.")])
        self.assertEqual(paras, [(0, "First."), (3, "Second."), (6, "Third.")])

    def test_new_paragraph_on_its_own(self):
        paras = paragraphs([seg(0, 2, " First."), seg(3, 4, " New paragraph."), seg(5, 6, " Second.")])
        self.assertEqual(paras, [(0, "First."), (5, "Second.")])

    def test_a_closing_mark_goes_back_to_the_paragraph_it_ends(self):
        paras = paragraphs([seg(0, 2, " It ends here"), seg(9, 11, '." Next one.')], pause=3.0)
        self.assertEqual(paras, [(0, 'It ends here."'), (9, "Next one.")])

    def test_stray_marks_after_a_sentence_end_go(self):
        self.assertEqual(paragraphs([seg(0, 2, " on Friday. .")]), [(0, "on Friday.")])

    def test_render_heads_paragraphs_with_their_time(self):
        note = render([seg(0.2, 4, " One."), seg(65, 70, " Two.")], datetime.datetime(2026, 10, 20, 14, 30))
        self.assertEqual(note, "# Note 2026-10-20 14:30\n\n**00:00:00** One.\n\n**00:01:05** Two.\n")


if __name__ == "__main__":
    unittest.main()
