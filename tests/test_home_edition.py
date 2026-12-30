from datetime import datetime, timezone
import importlib.machinery
import importlib.util
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root / "lib"))
loader = importlib.machinery.SourceFileLoader("home", str(root / "pages/index.mu"))
home = importlib.util.module_from_spec(importlib.util.spec_from_loader("home", loader))
loader.exec_module(home)


class EditionTests(unittest.TestCase):
    def test_story(self):
        story = {"title": "Our first board", "date": "2026-12-22", "body": "a word " * 400 + "`F900"}
        with patch.dict(os.environ, {"var_offset": "0"}):
            page = home.bulletin({"history": story}, "history")
            self.assertIn("Continue", page)
            self.assertLess(len(page), 2100)
            self.assertIn("Main menu", page)
        with patch.dict(os.environ, {"var_offset": "1600"}):
            page = home.bulletin({"history": story}, "history")
            self.assertIn("Beginning", page)
            self.assertIn(r"\`F900", page)
        self.assertIn("unavailable", home.bulletin({}, "../../secret"))

    def test_holidays(self):
        book = {"timezone": "America/New_York", "calendar": {"2026-12-31": ["eve"], "2027-1-1": ["new"]},
                "days": {"eve": ["New Year's Eve", "See you in {next}."], "new": ["New `Year", "Welcome to {year}."]}}
        # 3 AM UTC on January 1 is still New Year's Eve in Maine.
        early = home.holidays({"holidays": book}, datetime(2027, 1, 1, 3, tzinfo=timezone.utc))
        self.assertEqual(early, ["`!New Year's Eve`!", "See you in 2027."])
        later = home.holidays({"holidays": book}, datetime(2027, 1, 1, 6, tzinfo=timezone.utc))
        self.assertEqual(later, ["`!New \\`Year`!", "Welcome to 2027."])
        self.assertEqual(home.holidays({"holidays": book}, datetime(2027, 1, 5, tzinfo=timezone.utc)), [])
        for broken in ({}, {"holidays": None}, {"holidays": {**book, "timezone": "Nowhere/Here"}}, {"holidays": {**book, "days": {}}}):
            self.assertEqual(home.holidays(broken, datetime(2027, 1, 1, 6, tzinfo=timezone.utc)), [])
