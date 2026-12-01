"""NWS issuance line parsing (NWSI 10-1701 section 4.2.5)."""
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import nwstext


def utc(*a):
    return datetime(*a, tzinfo=timezone.utc).timestamp()


class ParseIssuedTests(unittest.TestCase):
    def test_local_est(self):
        text = "AWUS81 KGYX 011149\nRWSGYX\nWeather Summary\nNational Weather Service Gray ME\n649 AM EST Tue Dec 1 2026\n\nbody"
        ts, line = nwstext.parse_issued(text)
        self.assertEqual(ts, utc(2026, 12, 1, 11, 49))
        self.assertEqual(line, "649 AM EST Tue Dec 1 2026")

    def test_uppercase_and_zero_padded_date(self):
        ts, _ = nwstext.parse_issued("x\n600 AM EST TUE DEC 01 2026\n")
        self.assertEqual(ts, utc(2026, 12, 1, 11, 0))

    def test_edt_pm(self):
        ts, _ = nwstext.parse_issued("831 PM EDT Tue May 5 2026\n")
        self.assertEqual(ts, utc(2026, 5, 6, 0, 31))  # matches the WMO header 060031

    def test_noon_and_midnight(self):
        self.assertEqual(nwstext.parse_issued("1200 PM EST Tue Dec 1 2026")[0], utc(2026, 12, 1, 17, 0))
        self.assertEqual(nwstext.parse_issued("1200 AM EST Tue Dec 1 2026")[0], utc(2026, 12, 1, 5, 0))

    def test_utc_form(self):
        ts, _ = nwstext.parse_issued("0900 UTC Tue Dec 1 2026")
        self.assertEqual(ts, utc(2026, 12, 1, 9, 0))

    def test_old_2016_forecast(self):
        text = "FPUS61 KGYX 190900\nSFTGYX\n\nTABULAR STATE FORECAST\nNATIONAL WEATHER SERVICE GRAY ME\n500 AM EDT TUE JUL 19 2016\n"
        ts, _ = nwstext.parse_issued(text)
        self.assertEqual(ts, utc(2016, 7, 19, 9, 0))

    def test_not_found_and_unknown_zone(self):
        self.assertEqual(nwstext.parse_issued("no date here\n"), (None, None))
        ts, line = nwstext.parse_issued("500 AM XYZ Tue Dec 1 2026")
        self.assertIsNone(ts)
        self.assertEqual(line, "500 AM XYZ Tue Dec 1 2026")


if __name__ == "__main__":
    unittest.main()
