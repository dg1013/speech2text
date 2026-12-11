"""The tracker's basic commands by voice (s2t/sinks/tracker.py; opening its pages is in s2t/dispatch.py): a task and
a message, each a `_job_...` method of JobCommands, which Dispatcher inherits, so they share its questions (ask,
choose), its status lines (note), the clipboard (windows) and the tracker (jobs). A day or time in the words is read
by s2t/when.py.

    "computer, tracker task: send Frostline the contract by Friday"   a task, due that Friday
    "computer, log the copied email from Frostline: they want slides"  a message, the clipboard's text as its body
    "computer, log a call with Jane at Frostline yesterday about the contract: ..."
                                                                       a contact, when, a subject, then the notes

A command names a company as the tracker spells it (find_company); with several applications there, the scribe
asks which. Each change is recorded so that it can be taken back (_undoable).

The author's computer has more of the tracker's commands, from a folder of local commands (s2t/local_tools.py): its
mix-in adds their handlers (_job_handlers) and its words (WORDY, CHANNEL_WORDS, NOBODY).
"""
import datetime
import re

from s2t import when
from s2t.slots import stands_in
from s2t.sinks.tracker import CHANNELS, by_name, find_company, kind_in

UNDO_KEPT = 5  # changes that can still be taken back, the latest first
APART = []  # (a field of an application, how a choice shows it) that tells two of one title apart, the first that does:
# your own commands' package may add some (s2t/local_tools.py)


def label(application):
    return f"{application['company']['name']}, {application['title']}"


def option(application, apps):
    """An application as a choice lists it: title and status, and what tells it apart from another of that title."""
    same = [a for a in apps if a["title"] == application["title"]]
    apart = ""
    if len(same) > 1:
        apart = next((", " + shown.format(application[k])
                      for k, shown in APART
                      if application.get(k) and sum(a.get(k) == application[k] for a in same) == 1), "")
    return f"{application['title']}{apart} ({application['status']})"


def capital(text):
    return text[:1].upper() + text[1:]


class JobCommands:
    """The dispatcher's tracker commands (see the module's docstring). Each `_job_...` returns None once done, else
    why not."""

    WORDY = {"task", "message"}  # the words of one that fails go to the clipboard
    CHANNEL_WORDS = ("phone call", "text message", "voicemail", "email", "call", "text", "message", "dm")
    NOBODY = re.compile(r"^(?:the |a |an |my |their |our )?(?:manager|team|someone|somebody|people|folks|them|they"
                        r"|he|she|it|him|her|us|me|i|we|you)$", re.I)  # words before a company that name no contact

    def _job_handlers(self):
        """The handler of each action: your own commands' mix-ins add theirs (s2t/local_tools.py)."""
        return {"task": self._job_task, "message": self._job_message}

    async def _job_command(self, c, text):
        """A tracker command, by its action. The words of one that fails aren't in the note, so they go where
        you can get them back: the clipboard."""
        action = c.rule.get("action")
        handlers = self._job_handlers()
        if action not in handlers:
            self.note(f'"{c.phrase}": actions.yaml says action: {action}, which the tracker doesn\'t know')
            return
        try:
            why = await handlers[action](c, text)
        except Exception as e:  # noqa: BLE001  the tracker's answer, or words it couldn't take: said, not raised
            self._did("failed", e)
            why = f"the tracker failed ({e})"
        if why and action == "message" and text and (c.args.get("copied") or c.args.get("copy") or re.search(
                r"\b(?:clipboard|copied|pasted)\b", c.phrase, re.I)):  # "log the copied email ...": it is still there
            self._did("fallback")
            self.note(f'{why}. Not in the tracker; what you copied is still on the clipboard, and you said: "{text}"')
        elif why and action in self.WORDY and text:
            self._did("fallback")
            self.note(f'{why}. Not in the tracker, so on the clipboard instead: "{text}"')
            await self.windows.copy(text)
        elif why:
            self._did("not done")
            self.note(why)

    def _undoable(self, what, undo):
        """What a command made, and the coroutine function that takes it back."""
        self._undo.append((what, undo))
        del self._undo[:-UNDO_KEPT]

    async def _named(self, words, at_start=False):
        """(the application the words name, the words without the company's name, None), or (None, words, why): a
        company with several applications asks which."""
        if why := await self._jobs_down():
            return None, words, why
        company, start, end = find_company(words, await self.jobs.companies(), at_start)
        if not company:
            company, start, end = await self._which_company(words), 0, 0
        if not company:
            return None, words, (f'no company in the tracker is called "{words.strip()[:40]}"'
                                 if re.search(r"\w", words) else "no company named")
        application, why = await self._application(company)
        rest = re.sub(r"^['’]s\b", "", (words[:start] + " " + words[end:]).strip()).strip(" ,.;:")
        return application, rest, why

    async def _which_company(self, words):
        """The company you pick when a command needs one and its words name none in the tracker ("log a call
        with them", or a name misheard): those with open applications, the most recently active first (a
        missing slot is asked for); None if you pick none."""
        companies = (await self.jobs.active_companies())[:9]  # numbers go up to nine
        if not companies:
            return None
        said = " ".join(words.split())[:40]
        heard = f'No company in the tracker is called "{said}".' if re.search(r"\w", said) and \
            not stands_in(said.strip(" ,.;:")) else "No company named."
        picked = await self.choose(f"{heard} Which company?", [co["name"] for co in companies])
        return None if picked is None else companies[picked]

    async def _job_task(self, c, text):
        """None once the task is added, else why not. A day in the words is its due date."""
        if why := await self._jobs_down():
            return why
        due = when.parse(text)
        if due.day:
            text = when.without(text, due)
        company, start, end = find_company(text, await self.jobs.companies())
        application = None
        if company:
            text = text[:start] + company["name"] + text[end:]  # as the tracker spells it, not as Whisper heard it
            apps = await self.jobs.applications(company["id"])
            if not apps:
                self.note(f"{company['name']} has no open application, so the task stands on its own")
            else:
                application = await self._pick(company, apps)
                if application is None:
                    return "no application picked"
        if not text.strip():
            return "no words for the task"
        title = capital(text)
        made = await self.jobs.add_task(title, application["id"] if application else None, due_on=due.day)
        self._made("task", made, application=application["id"] if application else None)
        self._undoable(f"the task {title!r}", lambda: self.jobs.delete_task(made["id"]))
        self.note(f"task added{' to ' + label(application) if application else ''}: {title}"
                  + (f", due {due.day:%a %Y-%m-%d}" if due.day else ""))

    async def _job_message(self, c, text):
        """None once the message is logged, else why not. Before the company's name, a contact's ("log a call with
        Jane at Frostline"); after it, when it happened ("yesterday", "on Monday at 10") and its subject ("about the
        new slides"), up to the colon; then the notes. "Log the copied email ..." takes the clipboard's text as
        the message itself."""
        if why := await self._jobs_down():
            return why
        company, start, end = find_company(text, await self.jobs.companies())
        if not company:
            company, start, end = await self._which_company(text), 0, 0
        if not company:
            return f'no company in the tracker is called "{text[:40]}"'
        application, why = await self._application(company)
        if why:
            return why
        args, phrase = c.args, c.phrase.lower()
        head = phrase[:len(phrase) - len(text)] if phrase.endswith(text.lower()) else phrase  # the command's own words
        channel = args.get("channel") or next((w for w in self.CHANNEL_WORDS if re.search(rf"\b{w}\b", head)), "message")
        channel = " ".join(channel.lower().split())
        direction = args.get("direction") or ("to" if re.search(r"\bto\b|\bi (?:emailed|called|texted|messaged|sent|wrote|pinged)\b", head)
                                              else "from")
        inbound = direction.lower() != "to"
        kind = kind_in(args.get("kind") or head)[0] or "other"
        body, contact = None, None
        if args.get("copied") or args.get("copy") or re.search(r"\b(?:clipboard|copied|pasted)\b", head):
            body = await self.windows.clipboard()
            if not body.strip():
                self.note("the clipboard has no text, so the message is logged without its text")
                body = None
        who = re.sub(r"[\W_]+(?:at|from|of|with|for)[\W_]*$", "", text[:start]).strip(" ,'’")
        who = "" if self.NOBODY.match(who) else who
        if who:
            found = by_name(who, await self.jobs.contacts(company["id"]))
            if found:
                contact = found[0]
            else:
                self.note(f'{company["name"]} has no contact called "{who}", so the name goes into the notes')
        rest = re.sub(r"^['’]s\b", "", text[end:]).strip(" \t,.-–—")
        m = re.match(r"(?P<lead>[^:;]*?)\s*(?:[:;]\s*(?P<tail>.*))?$", rest, re.S)  # up to the colon, then the notes
        lead, tail = m["lead"].strip(" ,."), (m["tail"] or "").strip(" ,.")
        at = when.parse(lead, past=True)
        if at.found and m["tail"] is None and not (at.spans[0][0] <= 1 or at.spans[0][1] >= len(lead) - 1):
            at = when.When()  # a day inside the notes, not at either end, is what was said, not when
        if at.found:
            lead = when.without(lead, at)
        subject = None
        if (sm := re.match(r"^(?:about|regarding|re|on the subject of)\b[\W_]*(?P<subject>.+)$", lead, re.I)):
            subject, lead = sm["subject"].strip(" ,."), ""
        if who and not contact:  # the words that named nobody the tracker knows stay in the notes
            lead = f"{who} {lead}".strip()
        notes = capital(" ".join(f"{lead}: {tail}".split()) if lead and tail else lead or tail)
        occurred = when.moment(at, past=True, clock=datetime.datetime.now().time()) if at.found else None
        made = await self.jobs.log_message(application["id"], "inbound" if inbound else "outbound",
                                           CHANNELS.get(channel, "other"), notes, kind=kind,
                                           subject=subject and capital(subject), body=body, occurred_at=occurred,
                                           contact_id=contact and contact["id"])
        self._made("message", made, application=application["id"])
        said = f"{'an' if channel[0] in 'aeiou' else 'a'} {channel} {'from' if inbound else 'to'} {label(application)}"
        self._undoable(f"the {channel} logged {'from' if inbound else 'to'} {label(application)}",
                       lambda: self.jobs.delete_message(made["id"]))
        extras = ([f"with {contact['name']}"] if contact else []) + ([when.said(at)] if at.found else []) \
            + ([f"about {subject}"] if subject else []) + ([f"{len(body.split())} words from the clipboard"] if body else []) \
            + ([kind.replace("_", " ")] if kind != "other" else [])
        self.note(f"logged {said}" + (f" ({', '.join(extras)})" if extras else "") + (f": {notes}" if notes else ""))
