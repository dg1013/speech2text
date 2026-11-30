import unittest

from s2t.canon import canonical, canonicalize, restore


class CanonTest(unittest.TestCase):
    def test_the_clipboard_by_its_other_names(self):
        for said in ("the most recently copied item", "the most recent... clipboard copy", "what I just copied",
                     "my latest clipboard entry", "the copied text", "the last copied item from the clipboard",
                     "the Flip board", "the clip-board", "the clipboard text", "whatever I have copied", "my last copy"):
            self.assertEqual(canonical(f"edit {said} in vim").lower(), "edit the clipboard in vim", said)

    def test_commands_about_copying_and_other_words_are_left_alone(self):
        for text in ("copy that", "copy the whole note", "vim: copy the last line", "trim the last line", "the lines"):
            self.assertEqual(canonical(text), text)

    def test_the_resume_by_its_other_names(self):
        for said in ("CV", "C.V.", "c.v", "curriculum vitae", "r\u00e9sum\u00e9", "Resum\u00e9"):
            self.assertEqual(canonical(f"does my {said} fit the Frostline job").lower(), "does my resume fit the frostline job",
                             said)
        for text in ("CVS pharmacy", "my CVs", "resume recording", "the posting", "close the link"):
            self.assertEqual(canonical(text), text)
        self.assertEqual(canonical("is my CV good enough."), "is my resume good enough.")  # the sentence's end stays
        original = "using the CV Jordan Example game dev"
        text, spans = canonicalize(original)
        self.assertEqual(restore(original, spans, text.index("resume"), len(text)), "CV Jordan Example game dev")

    def test_vimbot_and_to_do(self):
        self.assertEqual(canonical("Vimbit, them bot, vim bot and vimB: to-do"), "vimbot, vimbot, vimbot and vimbot: todo")

    def test_the_words_passed_on_come_back_as_said(self):
        original = "type what I just copied, please"
        text, spans = canonicalize(original)
        self.assertEqual(text, "type the clipboard, please")
        self.assertEqual(restore(original, spans, 5, 18), "what I just copied")
        self.assertEqual((restore(original, spans, 0, 4), restore(original, spans, 20, 26)), ("type", "please"))
        self.assertEqual(restore(original, spans, 0, 26), original)
        self.assertEqual(restore("no names here", [], 3, 8), "names")


if __name__ == "__main__":
    unittest.main()
