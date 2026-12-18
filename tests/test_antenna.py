"""Antenna page: J-pole lengths and band plan access columns."""
import importlib.machinery
import importlib.util
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))


def load_page(name):
    loader = importlib.machinery.SourceFileLoader(name.replace("-", "_"), str(ROOT / "pages" / (name + ".mu")))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


antenna = load_page("antenna")


class JPoleTests(unittest.TestCase):
    def jpole(self, mhz):
        os.environ["var_x"] = "3"
        try:
            return antenna.result_lines("vertical", mhz)[1]
        finally:
            os.environ.pop("var_x", None)

    def test_wire_total_is_long_element_plus_stub(self):
        import re
        lines = self.jpole(146.0)
        vals = {}
        for line in lines:
            line = re.sub(r"`(F[0-9a-fA-F]{3}|[a-zA-Z!_=<>])", "", line)  # strip micron codes
            m = re.search(r"(Long elem|Stub|Wire total)\S*\s+([0-9.]+) ft", line)
            if m:
                vals[m.group(1)] = float(m.group(2))
        self.assertEqual(set(vals), {"Long elem", "Stub", "Wire total"})
        self.assertAlmostEqual(vals["Long elem"], 702.0 / 146.0, delta=0.06)
        self.assertAlmostEqual(vals["Stub"], 234.0 / 146.0, delta=0.06)
        self.assertAlmostEqual(vals["Wire total"], 936.0 / 146.0, delta=0.06)
        self.assertAlmostEqual(vals["Long elem"] + vals["Stub"], vals["Wire total"], delta=0.11)


class BandPlanTests(unittest.TestCase):
    def band(self, name):
        return next(b for b in antenna.US_PLAN if b["band"] == name)

    def test_40m_advanced_has_7125_7175(self):
        seg = dict((s[0], s[2]) for s in self.band("40m")["segments"])
        self.assertEqual(seg["7.125-7.175"], "YY...")  # 47 CFR 97.301(c): Advanced 7.025-7.300

    def test_ft4_frequency_typo(self):
        freqs = [f for f, _ in self.band("40m")["key_freqs"]]
        self.assertIn("7.0475", freqs)
        self.assertNotIn("7.047.5", freqs)

    def test_60m_matches_current_rules(self):
        b = self.band("60m")
        self.assertEqual([c[1] for c in b["channels"]], ["5332.0", "5348.0", "5373.0", "5405.0"])
        self.assertEqual(b["segment"], "5351.5-5366.5 kHz")

    def test_6m_has_no_gap(self):
        starts = [s[0].split("-") for s in self.band("6m")["segments"]]
        for (_, end), (start, _) in zip(starts, starts[1:]):
            self.assertEqual(float(end), float(start))
        self.assertEqual(float(starts[0][0]), 50.0)
        self.assertEqual(float(starts[-1][1]), 54.0)


if __name__ == "__main__":
    unittest.main()
