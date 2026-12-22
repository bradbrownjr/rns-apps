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
