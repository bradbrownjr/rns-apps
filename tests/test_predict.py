"""Propagation model: local time, best-hours wrap, MUF continuity, geometry."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "lib"))
import geo
import ionosphere as ion


class LocalTimeTests(unittest.TestCase):
    def test_local_solar_hour_uses_longitude(self):
        self.assertAlmostEqual(ion.local_solar_hour(12, 0), 12)
        self.assertAlmostEqual(ion.local_solar_hour(12, -75), 7)
        self.assertAlmostEqual(ion.local_solar_hour(12, 150), 22)
        self.assertAlmostEqual(ion.local_solar_hour(2, -75), 21)

    def test_muf_differs_by_longitude_at_same_latitude(self):
        # 03 UTC: local afternoon at -45 deg is not local night at +120 deg.
        west = ion.estimate_muf(100, 2000, 40, 3, 6, lon_mid=-45)
        east = ion.estimate_muf(100, 2000, 40, 3, 6, lon_mid=120)
        self.assertNotAlmostEqual(west, east, places=1)

    def test_muf_peaks_in_local_afternoon(self):
        # Local 14:00 is hour 14 - lon/15 UTC.
        at_lon = -75  # local 14:00 = 19 UTC
        peak = ion.estimate_muf(100, 2000, 40, 19, 6, lon_mid=at_lon)
        night = ion.estimate_muf(100, 2000, 40, 7, 6, lon_mid=at_lon)
        self.assertGreater(peak, night)


class BestHoursTests(unittest.TestCase):
    def test_wrap_block_is_not_collapsed_to_min_max(self):
        # Find a frequency whose usable set wraps; the old min..max code
        # reported such windows as "00-23".
        found = False
        for tenth in range(30, 300):
            f = tenth / 10.0
            blocks = ion.estimate_hour_blocks(f, 100, 40, 6, 3000, lon_mid=-75)
            for start, end in blocks:
                if end < start:
                    text = ion.format_hour_blocks(blocks)
                    self.assertIn("{:02d}-{:02d}".format(start, end), text)
                    self.assertNotIn("00-23", text)
                    found = True
        self.assertTrue(found, "no wrapping window found in sweep")

    def test_blocks_cover_exactly_the_usable_hours(self):
        f, ssn, lat, lon, dist = 10.1, 100, 40, -75, 3000
        blocks = ion.estimate_hour_blocks(f, ssn, lat, 6, dist, lon)
        covered = set()
        for start, end in ([] if blocks == [(0, 24)] else blocks):
            h = start
            while True:
                covered.add(h)
                if h == end:
                    break
                h = (h + 1) % 24
        expect = set(h for h in range(24)
                     if f <= ion.estimate_muf(ssn, dist, lat, h, 6, lon) * 0.95)
        if blocks == [(0, 24)]:
            covered = set(range(24))
        self.assertEqual(covered, expect)

    def test_distance_changes_result(self):
        short = ion.estimate_hour_blocks(14.2, 100, 40, 6, 300, lon_mid=-75)
        long_ = ion.estimate_hour_blocks(14.2, 100, 40, 6, 2400, lon_mid=-75)
        self.assertNotEqual(short, long_)

    def test_closed_and_all_day(self):
        self.assertEqual(ion.estimate_hour_blocks(60.0, 100, 40, 6), [])
        self.assertIsNone(ion.estimate_best_hours(60.0, 100, 40, 6))
        self.assertEqual(ion.format_hour_blocks([]), "Closed")
        self.assertEqual(ion.estimate_best_hours(3.5, 150, 40, 6, 2000), (0, 24))
        self.assertEqual(ion.format_hour_blocks([(0, 24)]), "All day")

    def test_predict_bands_uses_longitude(self):
        a = ion.predict_bands(3000, 40, 100, 3, 3, 6, lon_mid=-45)
        b = ion.predict_bands(3000, 40, 100, 3, 3, 6, lon_mid=120)
        self.assertNotEqual([(p["muf_pct"], p["best_hours"]) for p in a],
                            [(p["muf_pct"], p["best_hours"]) for p in b])


class MufContinuityTests(unittest.TestCase):
    def test_no_step_at_2500_km(self):
        lo = ion.estimate_muf(100, 2499, 40, 18, 6, lon_mid=-75)
        hi = ion.estimate_muf(100, 2500, 40, 18, 6, lon_mid=-75)
        self.assertLess(abs(hi - lo) / lo, 0.01)

    def test_no_step_at_any_hop_boundary(self):
        for d in (500, 2500, 5000, 7500):
            lo = ion.estimate_muf(100, d - 1, 40, 18, 6, lon_mid=-75)
            hi = ion.estimate_muf(100, d + 1, 40, 18, 6, lon_mid=-75)
            self.assertLess(abs(hi - lo) / lo, 0.01, d)

    def test_muf_never_decreases_with_distance(self):
        prev = 0
        for d in range(0, 12000, 50):
            m = ion.estimate_muf(100, d, 40, 18, 6, lon_mid=-75)
            self.assertGreaterEqual(m, prev - 1e-9, d)
            prev = m


class GeoTests(unittest.TestCase):
    def test_antipodal_points_do_not_raise(self):
        half = 3.14159265358979 * geo.EARTH_RADIUS_KM
        for args in ((0, 0, 0, 180), (10, 20, -10, -160), (90, 0, -90, 0),
                     (45.5, -70.25, -45.5, 109.75), (33.3, 12.1, -33.3, -167.9)):
            d = geo.great_circle_distance(*args)
            self.assertAlmostEqual(d, half, delta=1.0)

    def test_known_distance(self):
        # Equator, 1 degree of longitude is about 111.2 km.
        self.assertAlmostEqual(geo.great_circle_distance(0, 0, 0, 1), 111.19, delta=0.1)


if __name__ == "__main__":
    unittest.main()
