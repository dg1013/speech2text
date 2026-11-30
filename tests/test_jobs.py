"""The tracker's task and message (s2t/jobs.py), against a fake tracker that answers as the real one does."""
import asyncio
import datetime
import unittest

from test_commands import FakeWindows
from test_tracker import APPS, FakeJobs, JobFlow


class BasicJobs(FakeJobs):
    """The fake tracker with what the task and the message use beyond FakeJobs: an id for what each call made, kept
    as the real one answers, the company's contacts, and what was taken back."""

    start_command, dir = "make serve", "/tmp/tracker"

    def __init__(self, running=True):
        super().__init__(running)
        self.more, self.deleted = [], []
        self.people = {1: [{"id": 7, "name": "Jane Park", "role": "other", "title": "Account manager"}]}

    async def applications(self, company_id, archived=False):
        return [] if archived else APPS[company_id]

    async def add_task(self, title, application_id=None, due_on=None):
        await super().add_task(title, application_id)
        self.more.append(("task", title, due_on))
        return {"id": 100 + len(self.tasks), "title": title}

    async def log_message(self, application_id, direction, channel, notes, **more):
        await super().log_message(application_id, direction, channel, notes)
        self.more.append(("message", more))
        return {"id": 200 + len(self.messages)}

    async def contacts(self, company_id):
        return self.people.get(company_id, [])

    async def delete_task(self, task_id):
        self.deleted.append(("task", task_id))

    async def delete_message(self, message_id):
        self.deleted.append(("message", message_id))


class Clipboard(FakeWindows):
    def __init__(self, text=""):
        super().__init__()
        self.text = text

    async def clipboard(self):
        return self.text


class Flow(JobFlow):
    def setUp(self):
        super().setUp()
        self.d.jobs = self.jobs = BasicJobs()

    def noted(self, part):
        return any(part in n for n in self.scribe.notes)

    def take_back(self):
        """The last change taken back, as an undo command would take it (s2t/jobs.py _undoable): what it was."""
        what, undo = self.d._undo.pop()
        asyncio.run(undo())
        return what


class TaskTest(Flow):
    def test_a_due_date_is_read_from_the_words(self):
        self.run_with_worker([lambda: self.say(5, " Computer, tracker task: send Frostline the contract by Friday.")])
        friday = datetime.date.today() + datetime.timedelta(days=(4 - datetime.date.today().weekday()) % 7)
        self.assertEqual(self.jobs.tasks, [("Send Frostline the contract", 9)])
        self.assertEqual(self.jobs.more, [("task", "Send Frostline the contract", friday)])
        self.assertTrue(self.noted(f"due {friday:%a %Y-%m-%d}"))

    def test_a_task_added_can_be_taken_back(self):
        self.run_with_worker([lambda: self.say(5, " Computer, tracker task: renew the licence.")])
        self.assertEqual(self.take_back(), "the task 'Renew the licence'")
        self.assertEqual(self.jobs.deleted, [("task", 101)])


class MessageTest(Flow):
    def test_a_contact_when_and_a_subject_before_the_colon(self):
        self.run_with_worker([lambda: self.say(5, " Computer, log a call with Jane at Frostline yesterday about the"
                                                  " slides: they liked them.")])
        self.assertEqual(self.jobs.messages, [(9, "inbound", "phone", "They liked them")])
        more = self.jobs.more[0][1]
        self.assertEqual((more["contact_id"], more["subject"], more["kind"]), (7, "The slides", "other"))
        self.assertEqual(more["occurred_at"].date(), datetime.date.today() - datetime.timedelta(days=1))
        self.assertTrue(self.noted("with Jane Park"))

    def test_the_copied_email_is_the_message_itself_and_its_kind_is_read(self):
        self.d.windows = self.windows = Clipboard("Hi,\n\nCould you send the slides?\n\nJane")
        self.run_with_worker([lambda: self.say(5, " Computer, log the copied email from Frostline: they want the slides."),
                              lambda: self.say(9, " Computer, log a thank-you email to Frostline.")])
        self.assertEqual(self.jobs.messages[0], (9, "inbound", "email", "They want the slides"))
        self.assertEqual(self.jobs.more[0][1]["body"], "Hi,\n\nCould you send the slides?\n\nJane")
        self.assertEqual((self.jobs.messages[1][1], self.jobs.more[1][1]["kind"]), ("outbound", "thank_you"))
        self.assertEqual(self.take_back(), "the email logged to Frostline, AI Engineer")
        self.assertEqual(self.jobs.deleted, [("message", 202)])

    def test_someone_the_tracker_lacks_stays_in_the_notes(self):
        self.run_with_worker([lambda: self.say(5, " Computer, log an email from Bob at Frostline: he sent the contract.")])
        self.assertEqual(self.jobs.messages, [(9, "inbound", "email", "Bob: he sent the contract")])
        self.assertTrue(self.noted('no contact called "Bob"'))


class FallbackTest(Flow):
    """Where the words go when the tracker can't take them."""

    def test_a_copied_email_stays_on_the_clipboard_when_logging_fails(self):
        async def choose(question, options, timeout=60):
            return None  # no company picked for "Frostlime"
        self.d.choose = choose
        self.d.windows = self.windows = Clipboard("Dear Jordan, thanks for your time today ...")
        self.run_with_worker([lambda: self.say(5, " Computer, log the copied email from Frostlime: they want slides.")])
        self.assertEqual(self.windows.copied, [])
        self.assertTrue(self.noted("what you copied is still on the clipboard"))

    def test_a_tracker_that_is_down_asks_first_and_the_words_go_to_the_clipboard(self):
        self.jobs.running = False

        async def no(question, timeout=60):
            return False
        self.d.ask = no
        self.run_with_worker([lambda: self.say(5, " Computer, tracker task: book a meeting room for Friday."),
                              lambda: self.say(9, " Computer, log a call with Acme: they moved the meeting.")])
        self.assertEqual((self.jobs.tasks, self.jobs.messages), ([], []))
        self.assertEqual(self.windows.copied, ["book a meeting room for Friday", "Acme: they moved the meeting"])
        self.assertEqual(sum("tracker isn't running" in n for n in self.scribe.notes), 2)


if __name__ == "__main__":
    unittest.main()
