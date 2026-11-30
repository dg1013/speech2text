import datetime
import unittest

from s2t import when

TODAY = datetime.date(2026, 10, 27)  # a Tuesday
NOW = datetime.datetime(2026, 10, 27, 15, 30).astimezone()


def day(text, past=False):
    found = when.parse(text, TODAY, past)
    return found.day and found.day.isoformat()


def clock(text):
    found = when.parse(text, TODAY)
    return found.time and found.time.strftime("%H:%M")


class DayTest(unittest.TestCase):
    def test_relative_days(self):
        for text, expected in [("today", "2026-10-27"), ("tonight", "2026-10-27"), ("tomorrow", "2026-10-28"),
                               ("tomorrow morning", "2026-10-28"), ("the day after tomorrow", "2026-10-29"),
                               ("yesterday", "2026-10-26"), ("this morning", "2026-10-27"),
                               ("in two days", "2026-10-29"), ("in 2 days", "2026-10-29"), ("in a week", "2026-11-03"),
                               ("in a couple of weeks", "2026-11-10"), ("in a month", "2026-11-27"),
                               ("a week from Friday", "2026-11-06"), ("three days from now", "2026-10-30")]:
            self.assertEqual(day(text), expected, text)

    def test_a_weekday_is_the_next_one_today_included_and_next_or_last_the_one_after_or_before(self):
        self.assertEqual(day("by Friday"), "2026-10-30")
        self.assertEqual(day("on Tuesday"), "2026-10-27")  # today
        self.assertEqual(day("next Tuesday"), "2026-11-03")
        self.assertEqual(day("next Friday"), "2026-10-30")
        self.assertEqual(day("last Friday"), "2026-10-23")
        self.assertEqual(day("on Monday"), "2026-11-02")
        self.assertEqual(day("on Monday", past=True), "2026-10-26")  # when a call happened: the last one
        self.assertEqual(day("on Tuesday", past=True), "2026-10-27")

    def test_weeks_and_months(self):
        for text, expected in [("next week", "2026-11-02"), ("end of the week", "2026-10-30"),
                               ("by the end of this week", "2026-10-30"), ("end of next week", "2026-11-06"),
                               ("end of the month", "2026-10-31"), ("next month", "2026-11-01")]:
            self.assertEqual(day(text), expected, text)
        self.assertEqual(when.parse("end of the week", datetime.date(2026, 10, 31)).day.isoformat(), "2026-11-06")  # a Saturday

    def test_dates_without_a_year_are_the_next_to_come_or_with_past_the_last_gone(self):
        for text, expected in [("on October 30th", "2026-10-30"), ("October 30", "2026-10-30"), ("Oct. 30", "2026-10-30"),
                               ("the 30th", "2026-10-30"), ("on the 3rd", "2026-11-03"), ("3 November", "2026-11-03"),
                               ("3rd of November", "2026-11-03"), ("November 3, 2027", "2027-11-03"),
                               ("11/3", "2026-11-03"), ("September 5th", "2027-09-05"), ("the 5th", "2026-11-05")]:
            self.assertEqual(day(text), expected, text)
        self.assertEqual(day("September 5th", past=True), "2026-09-05")
        self.assertEqual(day("the 5th", past=True), "2026-10-05")
        self.assertIsNone(day("February 30th"))

    def test_words_that_are_no_day(self):
        for text in ("update my resume", "round 2 went well", "the 3 of us", "in two", "sat with them", "may be later"):
            self.assertIsNone(day(text), text)


class TimeTest(unittest.TestCase):
    def test_hours_with_and_without_am_or_pm(self):
        for text, expected in [("at 2", "14:00"), ("at 2 pm", "14:00"), ("at 2 p.m.", "14:00"), ("at 2:30", "14:30"),
                               ("at 10 a.m.", "10:00"), ("at 10", "10:00"), ("at 8", "08:00"), ("at 7", "19:00"),
                               ("at 12", "12:00"), ("at 12 am", "00:00"), ("around 9", "09:00"), ("2 o'clock", "14:00"),
                               ("10 in the morning", "10:00"), ("at noon", "12:00"), ("midnight", "00:00"),
                               ("at 14:00", "14:00"), ("tonight at 8", "20:00"), ("tomorrow morning at 10", "10:00"),
                               ("Friday evening at 7", "19:00")]:
            self.assertEqual(clock(text), expected, text)

    def test_a_bare_number_is_no_time(self):
        for text in ("in 2 days", "round 2", "2 people", "the 30th", "version 3"):
            self.assertIsNone(clock(text), text)
        self.assertIsNone(when.parse("at 25", TODAY).time)


class MomentTest(unittest.TestCase):
    def test_a_time_alone_is_today_if_to_come_else_tomorrow_and_with_past_the_other_way(self):
        at_two = when.parse("at 2", TODAY)
        self.assertEqual(when.moment(at_two, NOW).isoformat()[:16], "2026-10-28T14:00")
        self.assertEqual(when.moment(at_two, NOW, past=True).isoformat()[:16], "2026-10-27T14:00")
        at_five = when.parse("at 5", TODAY)
        self.assertEqual(when.moment(at_five, NOW).isoformat()[:16], "2026-10-27T17:00")

    def test_a_day_alone_is_at_nine_or_the_clock_given(self):
        friday = when.parse("on Friday", TODAY)
        self.assertEqual(when.moment(friday, NOW).isoformat()[:16], "2026-10-30T09:00")
        self.assertEqual(when.moment(friday, NOW, clock=datetime.time(15, 30)).isoformat()[:16], "2026-10-30T15:30")
        self.assertIsNone(when.moment(when.parse("nothing", TODAY), NOW))
        self.assertIsNotNone(when.moment(friday, NOW).tzinfo)


class WithoutTest(unittest.TestCase):
    def test_the_words_come_out_tidily(self):
        for text, rest, said in [("email the office by Friday", "email the office", "Fri 2026-10-30"),
                                 ("call them back in two days", "call them back", "Thu 2026-10-29"),
                                 ("a phone screen with Frostline Tuesday at 2", "a phone screen with Frostline", "Tue 2026-10-27 14:00"),
                                 ("at 10 a.m. on Wednesday, the slides", "the slides", "Wed 2026-10-28 10:00"),
                                 ("Frostline next Monday", "Frostline", "Mon 2026-11-02"),
                                 ("prepare for the onsite on October 30th", "prepare for the onsite", "Fri 2026-10-30"),
                                 ("update my resume", "update my resume", "")]:
            found = when.parse(text, TODAY)
            self.assertEqual((when.without(text, found), when.said(found)), (rest, said), text)



class PeriodAfterFromTest(unittest.TestCase):
    """"From this week" is that week, not the day "this week" names (its Friday, next week's on a Saturday)."""

    def test_from_or_since_a_period(self):
        monday = datetime.date(2026, 10, 26)
        week = datetime.timedelta(days=7)
        self.assertEqual(when.span("find my applications from this week", TODAY), ("from this week", monday, monday + week))
        self.assertEqual(when.span("applications from last week", TODAY), ("from last week", monday - week, monday))
        self.assertEqual(when.span("since last week", TODAY), ("since last week", monday - week, None))
        self.assertEqual(when.span("since Monday", TODAY), ("since Monday", monday, None))  # a day, as before


if __name__ == "__main__":
    unittest.main()
