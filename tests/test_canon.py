import unittest
from unittest import mock

from s2t import canon
from s2t.canon import canonical, canonicalize, restore


class CanonTest(unittest.TestCase):
    def test_the_clipboard_by_its_other_names(self):
        for said in ("the most recently copied item", "my latest... clipboard copy", "what I just copied",
                     "my latest clipboard entry", "the copied text", "my previous copied snippet from the clipboard",
                     "the Flip board", "the clip-board", "the clipboard text", "whatever I have copied", "my last copy"):
            self.assertEqual(canonical(f"edit {said} in vim").lower(), "edit the clipboard in vim", said)

    def test_commands_about_copying_and_other_words_are_left_alone(self):
        for text in ("copy that", "copy the whole note", "vim: copy the last line", "trim the last line", "the lines"):
            self.assertEqual(canonical(text), text)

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

    def test_names_a_folder_of_your_own_commands_adds(self):
        with mock.patch.multiple(canon, NAMES=list(canon.NAMES), PATTERN=canon.PATTERN, SPELLING=canon.SPELLING):
            canon.add([("grocery", r"\b(?:grocery|groceries)[\W_]+list\b", "shopping list"), ("board", "never", "used")])
            self.assertEqual(canonical("add eggs to the Grocery list"), "add eggs to the shopping list")
            self.assertEqual(canonical("open the flip board"), "open the clipboard")  # a name there already stays as it is
            text, spans = canonicalize("type my grocery list, please")
            self.assertEqual(restore("type my grocery list, please", spans, 8, len(text)), "grocery list, please")
        self.assertEqual(canonical("add eggs to the Grocery list"), "add eggs to the Grocery list")  # and nothing stays behind


if __name__ == "__main__":
    unittest.main()
