import asyncio
import os
import tempfile
import unittest
from unittest import mock

from s2t.commands import EXAMPLE, load
from s2t.dispatch import Dispatcher
from s2t.sinks import vim, vim_folder
from s2t.sinks.vim_folder import VimFolder, check
from test_commands import FakeScribe, FakeWindows

CONFIG, GRAMMAR = load(local=EXAMPLE)


class CheckTest(unittest.TestCase):
    def test_edits_pass(self):
        for command in (":%s/foo/bar/g", ":%s/source/target/g", ":g/^$/d", ":g/TODO/normal! A done", ":sort u",
                        ":set tw=80 | normal! gggqG", ":%s/delete(/remove(/g", ":1,5d | w", ":%s/let/allow/g"):
            self.assertIsNone(check(command), command)

    def test_what_reaches_past_the_folder_is_refused(self):
        for command in (":redir > /tmp/x", ":g/x/redir >> /tmp/y", ":v/x/au!", ":normal! :call writefile([], 'f')",
                        ":%s/x/\\=writefile([], '/tmp/z')/", ":!ls", ":r !ls", ":.,$!sort", ":so /tmp/a.vim",
                        ":set backupdir=/tmp backup", ":exe 'w /tmp/x'", ":let &shell = '/bin/sh'", ":py3 import os"):
            self.assertIsNotNone(check(command), command)


class FolderTest(unittest.TestCase):
    def setUp(self):
        top = tempfile.TemporaryDirectory()
        self.addCleanup(top.cleanup)
        self.top = top.name
        self.running, self.saved, self.closed, self.notes = set(), [], [], []

        async def saved(edit, text):
            self.saved.append(edit.as_copied(text))

        async def closed(edit):
            self.closed.append(edit.saves)

        self.folder = VimFolder({"folder": os.path.join(self.top, "edits")}, self.notes.append, saved, closed)

        async def opened(edit):  # stands in for the terminal window: its vim server answers at once
            self.running.add(edit.server)

        async def servers():
            return set(self.running)

        for patch in (mock.patch.object(self.folder, "_open", opened), mock.patch.object(vim_folder, "servers", servers),
                      mock.patch.object(vim_folder, "POLL", 0.02)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_inside_the_folder_only(self):
        os.makedirs(self.folder.folder)
        os.symlink(self.top, os.path.join(self.folder.folder, "out"))
        self.assertTrue(self.folder.inside(os.path.join(self.folder.folder, "a.txt")))
        self.assertFalse(self.folder.inside(os.path.join(self.folder.folder, "..", "a.txt")))
        self.assertFalse(self.folder.inside(os.path.join(self.folder.folder, "out", "a.txt")))  # a symlink out

    def test_a_new_file_each_time_a_copy_each_save_and_the_text_back_as_it_came(self):
        async def go():
            first = await self.folder.start("one\r\ntwo")  # Windows line ends, no line end at the end
            second = await self.folder.start("other")
            self.assertNotEqual(first.path, second.path)
            self.assertEqual(self.folder.current(), second)
            with open(first.path, "w") as f:  # what vim's :w writes
                f.write("one\ntwo\nthree\n")
            await asyncio.sleep(0.1)
            self.running.discard(first.server)  # its window closes
            await asyncio.sleep(0.1)
            return first

        first = asyncio.run(go())
        with open(first.stem + ".0.txt") as original, open(first.stem + ".1.txt") as saved:
            self.assertEqual((original.read(), saved.read()), ("one\ntwo", "one\ntwo\nthree\n"))
        self.assertEqual(self.saved, ["one\r\ntwo\r\nthree"])
        self.assertEqual(self.closed, [1])
        self.assertEqual([e.server for e in self.folder.edits], [self.folder.current().server])


class DispatchTest(unittest.TestCase):
    def setUp(self):
        self.d = Dispatcher(CONFIG, GRAMMAR, FakeScribe())
        self.d.windows = self.windows = FakeWindows()
        self.placed = []

        async def to_command_line(command):
            self.placed.append(command)
            return True
        self.d.vim.to_command_line = to_command_line
        edit = vim_folder.Edit("/x/2026-10-21_120000.txt", "S2T20261021120000", "text")
        self.d.folder.edits.append(edit)
        self.d._aim_vim()

    def test_a_command_for_a_clipboard_edit_is_checked_first(self):
        asyncio.run(self.d._vim_result({"type": "command", "command": ":redir > /tmp/x"}))
        asyncio.run(self.d._vim_result({"type": "command", "command": ":%s/a/b/g"}))
        self.assertEqual((self.placed, self.windows.copied), ([":%s/a/b/g"], [":%s/a/b/g"]))
        self.assertEqual(self.d.folder.edits[0].commands, 1)
        self.assertEqual(self.d.vim.target, "S2T20261021120000")


class InstructionTest(unittest.TestCase):
    def test_a_trailing_using_vim_is_left_out(self):
        from s2t.sinks.vim import instruction
        self.assertEqual(instruction("lowercase using vim"), "lowercase")
        self.assertEqual(instruction("sort the lines, with vimBot."), "sort the lines")
        self.assertEqual(instruction("make it lowercase"), "make it lowercase")


class ModelServerTest(unittest.TestCase):
    def test_its_script_is_told_where_vimbot_is(self):
        told = {}

        async def program(*argv, **kwargs):
            told.update(kwargs["env"])
            raise FileNotFoundError(argv[0])
        with tempfile.TemporaryDirectory() as logs, mock.patch.object(vim, "LOGS", logs), \
                mock.patch.object(vim, "MODEL_LOG", os.path.join(logs, "model.log")), \
                mock.patch.object(asyncio, "create_subprocess_exec", program):
            with self.assertRaises(FileNotFoundError):
                asyncio.run(vim.VimBot({"dir": "/srv/vimbot"}).start_model(lambda text: None))
        self.assertEqual(told["VIMBOT_DIR"], "/srv/vimbot")


class BesideTest(unittest.TestCase):
    WORK = (0, 0, 1920, 1040)  # the screen's work area

    def test_to_the_right_of_the_scribe_window_when_there_is_room(self):
        # a 1200 x 800 window at (100, 100) showing 120 columns and 40 rows: cells of 10 x 20 pixels
        self.assertEqual(vim_folder.beside((100, 100, 1300, 900), self.WORK, 120, 40), (1308, 100, 61, 40))

    def test_below_it_when_the_right_is_full(self):
        self.assertEqual(vim_folder.beside((0, 0, 1920, 700), self.WORK, 192, 35), (0, 708, 192, 16))

    def test_nowhere_when_the_window_fills_the_screen(self):
        self.assertIsNone(vim_folder.beside((0, 0, 1920, 1040), self.WORK, 192, 52))

    def test_the_terminal_command_places_the_window(self):
        with mock.patch.object(vim_folder.shutil, "which", lambda name: "C:/wt.exe"):
            command = vim_folder.launch_command("/f", "/f/a.txt", "S2T1", "vimBot: a.txt", (1308, 100, 120, 40))
            plain = vim_folder.launch_command("/f", "/f/a.txt", "S2T1", "vimBot: a.txt")
        self.assertEqual(command[:10], ["C:/wt.exe", "-w", "new", "--pos", "1308,100", "--size", "120,40", "new-tab",
                                        "--title", "vimBot: a.txt"])
        self.assertEqual(command[-3:], ["/f", "/f/a.txt", "S2T1"])
        self.assertEqual(plain[:4], ["C:/wt.exe", "-w", "new", "new-tab"])
        with mock.patch.object(vim_folder.shutil, "which", lambda name: None):
            self.assertEqual(vim_folder.launch_command("/f", "/f/a.txt", "S2T1", "t")[:4], ["cmd.exe", "/c", "start", "t"])


if __name__ == "__main__":
    unittest.main()
