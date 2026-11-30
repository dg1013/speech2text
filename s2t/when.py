"""Spoken days and times, as Whisper writes them, for the commands that take one: "by Friday", "next Monday",
"tomorrow at 2", "on October 30th at 10 am", "in two weeks", "the 3rd", "yesterday", "this morning". parse() finds
them in a phrase and says where they stand, so a command can leave them out of the words it passes on ("email the
office by Friday": the task "email the office", due that Friday).

A weekday is the next one, today included ("by Friday" on a Friday is today); "next Friday" the first after today;
"last Friday" the last before it. With past=True, for when a call happened, a bare weekday is the last one, today
included. A date without a year is the next one to come (or, with past=True, the last one gone). An hour without am
or pm is in working hours: 8 to 11 in the morning, 12 to 7 in the afternoon. A number is a time only with "at",
"around", "about", minutes, am or pm, "o'clock" or "in the morning", not "in 2 days" or "round 2".
"""
import calendar
import datetime
import re
from dataclasses import dataclass, field

WEEKDAYS = {name.lower(): i for i, name in enumerate(calendar.day_name)}
MONTHS = {name.lower(): i for i, name in enumerate(calendar.month_name) if name}
MONTHS.update({name.lower(): i for i, name in enumerate(calendar.month_abbr) if name})
MONTHS["sept"] = 9
NUMBERS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}
NUMBERS.update({"a": 1, "an": 1, "a couple of": 2, "couple of": 2, "a few": 3, "few": 3})
PARTS = {"morning": 9, "afternoon": 14, "evening": 18, "night": 20}  # an hour for a part of the day said alone
WORK_WEEK_END = 4  # Friday: "the end of the week"

_LEAD = r"(?:\b(?:on|by|for|before|until|till|due(?: on| by)?|since|from)\s+)?"
_WEEKDAY = "|".join(WEEKDAYS)
_MONTH = "|".join(sorted(MONTHS, key=len, reverse=True))
_COUNT = r"\d+|" + "|".join(sorted(NUMBERS, key=len, reverse=True))
_PART = r"(?:\s+(?:morning|afternoon|evening|night))?"
DAY = re.compile(
    _LEAD + r"(?:the\s+)?(?:"
    r"(?P<rel>today|tonight|this\s+(?:morning|afternoon|evening)|tomorrow" + _PART + r"|day\s+after\s+tomorrow"
    r"|yesterday" + _PART + r"|day\s+before\s+yesterday)"
    r"|(?P<wd>(?:(?P<wd_mod>this\s+coming|this|next|coming|last)\s+)?(?P<wd_name>" + _WEEKDAY + r")" + _PART + r")"
    r"|(?P<in>in\s+(?P<in_n>" + _COUNT + r")\s+(?P<in_unit>days?|weeks?|months?)(?:['’]?\s*time)?)"
    r"|(?P<from>(?P<from_n>" + _COUNT + r")\s+(?P<from_unit>days?|weeks?)\s+from\s+"
    r"(?P<from_base>today|now|tomorrow|" + _WEEKDAY + r"))"
    r"|(?P<week>(?:(?:the\s+)?end\s+of\s+(?:the\s+|this\s+)?(?P<end_of>week|month)|(?:the\s+)?end\s+of\s+next\s+"
    r"(?P<end_of_next>week|month)|next\s+(?P<next>week|month)|this\s+(?P<this>week|month)))"
    r"|(?P<md>(?P<md_month>" + _MONTH + r")\.?\s+(?P<md_day>\d{1,2})(?:st|nd|rd|th)?\b(?:,?\s+(?P<md_year>\d{4}))?)"
    r"|(?P<dm>(?P<dm_day>\d{1,2})(?:st|nd|rd|th)?\s+(?:of\s+)?(?P<dm_month>" + _MONTH + r")\b(?:,?\s+(?P<dm_year>\d{4}))?)"
    r"|(?P<nth>(?P<nth_day>\d{1,2})(?:st|nd|rd|th)\b)"
    r"|(?P<num>(?P<num_m>\d{1,2})/(?P<num_d>\d{1,2})(?:/(?P<num_y>\d{2,4}))?)"
    r")\b", re.I)
TIME = re.compile(
    r"(?:\b(?P<at>at|around|about)\s+)?(?:(?P<named>noon|midday|midnight)"
    r"|\b(?P<h>\d{1,2})(?::(?P<m>\d{2}))?(?:\s*(?P<ampm>a\.?m\b\.?|p\.?m\b\.?)|(?P<oclock>\s*o['’]?\s?clock))?"
    r"(?:\s+in\s+the\s+(?P<part>morning|afternoon|evening|night))?)\b\.?", re.I)


@dataclass
class When:
    day: datetime.date | None = None
    time: datetime.time | None = None
    spans: list = field(default_factory=list)  # (start, end) in the text of the words that said them

    @property
    def found(self):
        return self.day is not None or self.time is not None


def parse(text, today=None, past=False):
    """The day and time the text names, if any, and where. today: the date (default: today's)."""
    today = today or datetime.date.today()
    when = When()
    for m in DAY.finditer(text):
        day = _day(m, today, past)
        if day is not None:
            when.day = day
            when.spans.append(m.span())
            break
    part = next((p for p in PARTS if when.spans and re.search(rf"\b{p}\b|\btonight\b" if p == "evening" else rf"\b{p}\b",
                                                                 text[when.spans[0][0]:when.spans[0][1]], re.I)), "")
    for m in TIME.finditer(text):
        if when.spans and any(s <= m.start() < e for s, e in when.spans):
            continue  # a day's number ("the 30th") is no time
        clock = _time(m, part)
        if clock is not None:
            when.time = clock
            when.spans.append(m.span())
            break
    return when


def moment(when, now=None, past=False, clock=None):
    """The day and time as one moment on this computer's clock (time zone included), or None without either. A
    time without a day is today's if still to come, else tomorrow's; with past=True, today's if gone, else
    yesterday's. A day without a time is at `clock`, 9 in the morning unless given."""
    if not when.found:
        return None
    now = now or datetime.datetime.now().astimezone()
    clock = when.time or clock or datetime.time(9, 0)
    day = when.day
    if day is None:
        day = now.date()
        at = datetime.datetime.combine(day, clock, now.tzinfo)
        if not past and at < now:
            day += datetime.timedelta(days=1)
        elif past and at > now:
            day -= datetime.timedelta(days=1)
    return datetime.datetime.combine(day, clock, now.tzinfo)


def without(text, when):
    """The text without the words that said the day and time, tidied."""
    for start, end in sorted(when.spans, reverse=True):
        text = text[:start] + " " + text[end:]
    text = re.sub(r"\s+([,.;:!?])", r"\1", " ".join(text.split()))
    return re.sub(r"^[\W_]+|[\s,;:]+$", "", text)


def _count(word):
    word = word.lower()
    return int(word) if word.isdigit() else NUMBERS.get(word, 1)


def _day(m, today, past):
    g = m.groupdict()
    if g["rel"]:
        rel = re.sub(r"\s+", " ", g["rel"].lower())
        if rel.startswith(("today", "tonight", "this ")):
            return today
        if rel.startswith("day after"):
            return today + datetime.timedelta(days=2)
        if rel.startswith("tomorrow"):
            return today + datetime.timedelta(days=1)
        if rel.startswith("day before"):
            return today - datetime.timedelta(days=2)
        return today - datetime.timedelta(days=1)
    if g["wd"]:
        return _weekday(WEEKDAYS[g["wd_name"].lower()], (g["wd_mod"] or "").lower(), today, past)
    if g["in"]:
        n, unit = _count(g["in_n"]), g["in_unit"].lower()
        return _months_on(today, n) if unit.startswith("month") else \
            today + datetime.timedelta(days=n * (7 if unit.startswith("week") else 1))
    if g["from"]:
        base = g["from_base"].lower()
        start = today if base in ("today", "now") else today + datetime.timedelta(days=1) if base == "tomorrow" \
            else _weekday(WEEKDAYS[base], "", today, past)
        return start + datetime.timedelta(days=_count(g["from_n"]) * (7 if g["from_unit"].lower().startswith("week") else 1))
    if g["week"]:
        return _week(g, today)
    if g["md"] or g["dm"]:
        month = MONTHS[(g["md_month"] or g["dm_month"]).lower()]
        day, year = int(g["md_day"] or g["dm_day"]), g["md_year"] or g["dm_year"]
        return _date(year and int(year), month, day, today, past)
    if g["nth"]:
        return _date(None, None, int(g["nth_day"]), today, past)
    if g["num"]:
        year = g["num_y"] and int(g["num_y"])
        return _date(year + 2000 if year and year < 100 else year, int(g["num_m"]), int(g["num_d"]), today, past)
    return None


def _weekday(wd, mod, today, past):
    ahead = (wd - today.weekday()) % 7  # days until the next one, today included
    behind = (today.weekday() - wd) % 7  # days since the last one, today included
    if mod == "last":
        return today - datetime.timedelta(days=behind or 7)
    if mod == "next":
        return today + datetime.timedelta(days=ahead or 7)
    if past and not mod:
        return today - datetime.timedelta(days=behind)
    return today + datetime.timedelta(days=ahead)


def _week(g, today):
    monday = today - datetime.timedelta(days=today.weekday())
    if g["end_of"] == "week" or g["this"] == "week":
        friday = monday + datetime.timedelta(days=WORK_WEEK_END)
        return friday if friday >= today else friday + datetime.timedelta(days=7)
    if g["end_of_next"] == "week":
        return monday + datetime.timedelta(days=7 + WORK_WEEK_END)
    if g["next"] == "week":
        return monday + datetime.timedelta(days=7)
    if g["end_of"] == "month" or g["this"] == "month":
        return today.replace(day=calendar.monthrange(today.year, today.month)[1])
    first_next = _months_on(today.replace(day=1), 1)
    if g["end_of_next"] == "month":
        return first_next.replace(day=calendar.monthrange(first_next.year, first_next.month)[1])
    return first_next  # next month


def _months_on(day, n):
    month = day.month - 1 + n
    year, month = day.year + month // 12, month % 12 + 1
    return day.replace(year=year, month=month, day=min(day.day, calendar.monthrange(year, month)[1]))


def _date(year, month, day, today, past):
    """A date said without its year (or month): the next to come, today included, or with past=True the last gone."""
    if year:
        return _valid(year, month, day)
    if month is None:  # "the 30th": this month's, else the next month that has it
        found = _valid(today.year, today.month, day)
        if found and (found < today if not past else found > today):
            found = _valid(*_months_on(today.replace(day=1), -1 if past else 1).timetuple()[:2], day)
        return found
    found = _valid(today.year, month, day)
    if found and not past and found < today:
        found = _valid(today.year + 1, month, day)
    elif found and past and found > today:
        found = _valid(today.year - 1, month, day)
    return found


def _valid(year, month, day):
    try:
        return datetime.date(year, month, day)
    except ValueError:
        return None


def _time(m, day_part=""):
    """day_part: the part of the day the day's words gave ("tonight at 8", "tomorrow morning at 10")."""
    g = m.groupdict()
    if g["named"]:
        named = g["named"].lower()
        return datetime.time(0, 0) if named == "midnight" else datetime.time(12, 0)
    if not (g["at"] or g["m"] or g["ampm"] or g["oclock"] or g["part"]):
        return None  # a bare number isn't a time
    hour, minute = int(g["h"]), int(g["m"] or 0)
    if hour > 23 or minute > 59:
        return None
    ampm = (g["ampm"] or "").lower().replace(".", "")
    part = (g["part"] or day_part).lower()
    if ampm == "am" or part == "morning":
        hour = 0 if hour == 12 else hour
    elif ampm == "pm" or part in ("afternoon", "evening", "night"):
        hour = hour + 12 if hour < 12 else hour
    elif 1 <= hour <= 7:  # working hours: 8 to 11 in the morning, 12 to 7 in the afternoon
        hour += 12
    return datetime.time(hour, minute)


SPAN = re.compile(
    r"\b(?:(?P<rel>today|tomorrow|yesterday)"
    r"|(?P<mod>this|next|last|the coming|the past|the last|the next)\s+(?P<unit>week|month|year)"
    r"|(?:in\s+)?(?:the\s+)?(?P<dir>next|coming|last|past)\s+(?P<n>" + _COUNT + r")\s+(?P<nunit>days?|weeks?|months?)"
    r"|(?P<by>by|before|until|till|up to|through|since|from|after)\s+(?P<when>.+?))(?=[,.;:!?]|\s+(?:and|or)\b|$)", re.I)


def span(text, today=None):
    """A stretch of days the text names: (its words, the first day, the day after the last), either day None
    when open ("since Monday"); None when it names none. "This week" is Monday to Sunday; "the next 7 days" start
    today; "by Friday" ends that Friday; "last week" is the week before this one."""
    today = today or datetime.date.today()
    m = SPAN.search(text)
    if not m:
        return None
    g = m.groupdict()
    one = datetime.timedelta(days=1)
    monday = today - datetime.timedelta(days=today.weekday())
    if g["rel"]:
        day = today + one * {"today": 0, "tomorrow": 1, "yesterday": -1}[g["rel"].lower()]
        return m.group(), day, day + one
    if g["unit"]:
        mod, unit = g["mod"].lower().replace("the ", ""), g["unit"].lower()
        shift = {"this": 0, "next": 1, "coming": 1, "last": -1, "past": -1}[mod]
        if unit == "week":
            start = monday + datetime.timedelta(days=7 * shift)
            return m.group(), start, start + datetime.timedelta(days=7)
        if unit == "month":
            start = _months_on(today.replace(day=1), shift)
            return m.group(), start, _months_on(start, 1)
        start = datetime.date(today.year + shift, 1, 1)
        return m.group(), start, datetime.date(start.year + 1, 1, 1)
    if g["nunit"]:
        n = _count(g["n"]) * (7 if g["nunit"].lower().startswith("week") else 1)
        if g["nunit"].lower().startswith("month"):
            start, end = (today, _months_on(today, _count(g["n"]))) if g["dir"].lower() in ("next", "coming") \
                else (_months_on(today, -_count(g["n"])), today + one)
            return m.group(), start, end
        if g["dir"].lower() in ("next", "coming"):
            return m.group(), today, today + datetime.timedelta(days=n + 1)
        return m.group(), today - datetime.timedelta(days=n), today + one
    by = g["by"].lower()
    inner = span(g["when"], today)  # "from this week": that week, not the day "this week" names (its Friday)
    if inner and inner[1] and inner[2] and g["when"].lower().startswith(inner[0].lower()):
        words = text[m.start():m.start("when") + len(inner[0])]
        if by == "from":
            return words, inner[1], inner[2]
        if by in ("since", "after"):
            return words, inner[1] if by == "since" else inner[2], None
        return words, None, inner[2]
    found = parse(g["when"], today, past=by in ("since", "from", "after"))
    if not found.day:
        return None
    words = text[m.start():m.start("when") + found.spans[0][1]]
    if g["by"].lower() in ("since", "from", "after"):
        return words, found.day + (one if g["by"].lower() == "after" else datetime.timedelta()), None
    return words, None, found.day + one


def said(when):
    """The day and time as the status line says them: "Fri 2026-10-30", "Tue 2026-11-03 14:00"."""
    if not when.found:
        return ""
    day = when.day.strftime("%a %Y-%m-%d") if when.day else ""
    clock = when.time.strftime("%H:%M") if when.time else ""
    return " ".join(p for p in (day, clock) if p)
