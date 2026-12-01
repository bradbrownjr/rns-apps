"""iCal reader: VALARM, bad DTSTART, UNTIL, BYSETPOS (RFC 5545)."""
import sys
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import ical

TZ = ZoneInfo("America/New_York")
NOW = datetime(2026, 1, 1, 0, 0, tzinfo=TZ)


def cal(*events):
    return "BEGIN:VCALENDAR\r\n" + "".join(
        "BEGIN:VEVENT\r\n" + "\r\n".join(e) + "\r\nEND:VEVENT\r\n" for e in events) + "END:VCALENDAR\r\n"


def run(text, days=400, **kw):
    return ical.upcoming(text, "America/New_York", days_ahead=days, now=NOW, **kw)


class IcalTests(unittest.TestCase):
    def test_valarm_does_not_overwrite_description(self):
        text = cal(["UID:a", "SUMMARY:Net", "DTSTART:20260105T190000", "DESCRIPTION:Real text",
                    "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Reminder", "SUMMARY:Alarm",
                    "TRIGGER:-PT15M", "END:VALARM"])
        evs = run(text)
        self.assertEqual(len(evs), 1)
        self.assertEqual(evs[0]["description"], "Real text")
        self.assertEqual(evs[0]["summary"], "Net")

    def test_valarm_before_event_props_still_ignored(self):
        text = cal(["UID:a", "BEGIN:VALARM", "DESCRIPTION:Reminder", "END:VALARM",
                    "SUMMARY:Net", "DTSTART:20260105T190000", "DESCRIPTION:Real text"])
        self.assertEqual(run(text)[0]["description"], "Real text")

    def test_bad_dtstart_is_skipped_not_fatal(self):
        text = cal(["UID:bad", "SUMMARY:Bad", "DTSTART:20261301T250000"],
                   ["UID:junk", "SUMMARY:Junk", "DTSTART:tomorrow"],
                   ["UID:ok", "SUMMARY:Good", "DTSTART:20260105T190000"])
        self.assertEqual([e["summary"] for e in run(text)], ["Good"])

    def test_bad_rrule_skips_only_that_event(self):
        skipped = []
        text = cal(["UID:b", "SUMMARY:BadCount", "DTSTART:20260105T190000", "RRULE:FREQ=DAILY;COUNT=x"],
                   ["UID:ok", "SUMMARY:Good", "DTSTART:20260105T190000"])
        self.assertEqual([e["summary"] for e in run(text, skipped=skipped)], ["Good"])
        self.assertEqual(skipped, ["BadCount"])

    def test_until_date_is_inclusive(self):
        # Mondays 7 PM, UNTIL the 19th (a Monday): Jan 5, 12 and 19.
        text = cal(["UID:u", "SUMMARY:Net", "DTSTART;TZID=America/New_York:20260105T190000",
                    "RRULE:FREQ=WEEKLY;UNTIL=20260119"])
        self.assertEqual([e["start"].day for e in run(text)], [5, 12, 19])

    def test_until_datetime_bound_unchanged(self):
        text = cal(["UID:u", "SUMMARY:Net", "DTSTART;TZID=America/New_York:20260105T190000",
                    "RRULE:FREQ=WEEKLY;UNTIL=20260120T000000Z"])
        self.assertEqual([e["start"].day for e in run(text)], [5, 12, 19])
        text = cal(["UID:u", "SUMMARY:Net", "DTSTART;TZID=America/New_York:20260105T190000",
                    "RRULE:FREQ=WEEKLY;UNTIL=20260119T235900Z"])
        self.assertEqual([e["start"].day for e in run(text)], [5, 12])

    def test_bysetpos_last_weekday_of_month(self):
        text = cal(["UID:w", "SUMMARY:Last", "DTSTART:20260130T120000",
                    "RRULE:FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1;COUNT=4"])
        got = [(e["start"].month, e["start"].day) for e in run(text)]
        # Jan 30 (Fri), Feb 27 (Fri), Mar 31 (Tue), Apr 30 (Thu)
        self.assertEqual(got, [(1, 30), (2, 27), (3, 31), (4, 30)])

    def test_bysetpos_second_and_last(self):
        text = cal(["UID:w", "SUMMARY:X", "DTSTART:20260101T120000",
                    "RRULE:FREQ=MONTHLY;BYDAY=TH;BYSETPOS=2,-1;COUNT=4"])
        got = [(e["start"].month, e["start"].day) for e in run(text)]
        self.assertEqual(got, [(1, 8), (1, 29), (2, 12), (2, 26)])

    def test_bysetpos_weekly(self):
        # Of Mon/Wed/Fri in each week, take the last (Friday).
        text = cal(["UID:w", "SUMMARY:X", "DTSTART:20260105T120000",
                    "RRULE:FREQ=WEEKLY;BYDAY=MO,WE,FR;BYSETPOS=-1;COUNT=2"])
        self.assertEqual([e["start"].day for e in run(text)], [9, 16])

    def test_bysetpos_unsupported_freq_skipped_with_note(self):
        skipped = []
        text = cal(["UID:y", "SUMMARY:Yearly", "DTSTART:20260105T120000",
                    "RRULE:FREQ=YEARLY;BYDAY=MO;BYSETPOS=1"],
                   ["UID:ok", "SUMMARY:Good", "DTSTART:20260105T190000"])
        self.assertEqual([e["summary"] for e in run(text, skipped=skipped)], ["Good"])
        self.assertEqual(skipped, ["Yearly"])


if __name__ == "__main__":
    unittest.main()
