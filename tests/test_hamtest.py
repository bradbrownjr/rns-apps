"""Ham Test: scores are saved at most once per RECORD_INTERVAL per identity."""
import importlib.machinery
import importlib.util
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import rnsapps as ra


def load_page(name):
    loader = importlib.machinery.SourceFileLoader(name, str(ROOT / "pages" / (name + ".mu")))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


hamtest = load_page("hamtest")


class RecordRateLimitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = ra.DATA_DIR
        ra.DATA_DIR = self.tmp.name

    def tearDown(self):
        ra.DATA_DIR = self.old
        self.tmp.cleanup()

    def scores(self):
        return ra.load_json(ra.data_path(hamtest.SCORES), {})

    def test_second_score_inside_interval_is_refused(self):
        self.assertTrue(hamtest.record("id1", "t", 1, 20))
        self.assertFalse(hamtest.record("id1", "t", 2, 30))
        self.assertFalse(hamtest.record("id1", "g", 3, 30))  # limit is per identity
        rec = self.scores()["id1"]["Technician"]
        self.assertEqual((rec["best"], rec["attempts"]), (20, 1))
        self.assertNotIn("General", self.scores()["id1"])

    def test_other_identity_is_not_limited(self):
        self.assertTrue(hamtest.record("id1", "t", 1, 20))
        self.assertTrue(hamtest.record("id2", "t", 1, 22))

    def test_reload_of_saved_exam_is_not_an_error(self):
        self.assertTrue(hamtest.record("id1", "t", 1, 20))
        self.assertTrue(hamtest.record("id1", "t", 1, 20))
        self.assertEqual(self.scores()["id1"]["Technician"]["attempts"], 1)

    def test_allowed_again_after_interval(self):
        self.assertTrue(hamtest.record("id1", "t", 1, 20))
        data = self.scores()
        data["id1"]["_last_at"] = time.time() - hamtest.RECORD_INTERVAL - 1
        ra.save_json(ra.data_path(hamtest.SCORES), data)
        self.assertTrue(hamtest.record("id1", "t", 2, 30))
        rec = self.scores()["id1"]["Technician"]
        self.assertEqual((rec["best"], rec["attempts"]), (30, 2))


if __name__ == "__main__":
    unittest.main()
