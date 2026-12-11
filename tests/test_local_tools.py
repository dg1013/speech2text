"""A folder of your own commands (s2t/local_tools.py): where its rules go among this repo's."""
import os
import tempfile
import unittest

import yaml

from s2t import local_tools

HERE = [{"say": "a note", "do": "notebook"}, {"say": "a file", "do": "files"}, {"say": "another note", "do": "notebook"},
        {"say": "stop", "do": "stop"}]


class PlacedTest(unittest.TestCase):
    def placed(self, *own):
        with tempfile.TemporaryDirectory() as folder:
            with open(os.path.join(folder, "actions.yaml"), "w", encoding="utf-8") as f:
                yaml.safe_dump({"commands": list(own)}, f)
            return [rule["say"] for rule in local_tools.placed({"local_tools": folder}, HERE)]

    def test_after_the_last_rule_of_the_same_kind_and_a_new_kind_first(self):
        self.assertEqual(self.placed({"say": "my note", "do": "notebook"}, {"say": "lights on", "do": "lights"}),
                         ["lights on", "a note", "a file", "another note", "my note", "stop"])

    def test_a_new_kind_that_names_the_rules_it_must_come_after(self):
        self.assertEqual(self.placed({"say": "anything", "do": "lights", "after": "notebook"}, {"say": "my note", "do": "notebook"},
                                     {"say": "lights on", "do": "lights"}, {"say": "or else", "do": "lights", "after": "notebook"}),
                         ["lights on", "a note", "a file", "another note", "my note", "anything", "or else", "stop"])
        self.assertEqual(self.placed({"say": "anything", "do": "lights", "after": "doors"}),  # no such rules here: first
                         ["anything", "a note", "a file", "another note", "stop"])

    def test_without_a_folder_nothing_changes(self):
        for settings in (None, {}, {"local_tools": "/nowhere/at/all"}):
            self.assertEqual(local_tools.placed(settings, HERE), HERE)
            self.assertIsNone(local_tools.intents_file(settings))
            self.assertEqual(local_tools.mixins(settings), ())


if __name__ == "__main__":
    unittest.main()
