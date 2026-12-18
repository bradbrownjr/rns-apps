"""STATS: what the collector keeps from gateway status, and page states."""
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
import gateway_stats  # noqa: E402

LISTENER = "BackboneInterface[Example Gateway/0.0.0.0:4242]"


def iface(name, kind, **extra):
    return dict({"name": name, "short_name": name, "type": kind, "status": True, "clients": None,
                 "peers": None, "incoming_announce_frequency": 0, "arxc": 0}, **extra)


# Shape of get_interface_stats() on RNS 1.3.7; addresses are documentation ranges.
STATUS = {"transport_id": b"\x01" * 16, "interfaces": [
    iface("Shared Instance[rns/default]", "LocalServerInterface", clients=1, arxc=7),
    iface(LISTENER, "BackboneInterface", short_name="Example Gateway", clients=3, incoming_announce_frequency=2.0),
    iface("BackboneInterface[Client on Example Gateway/192.0.2.5:1000]", "BackboneClientInterface",
          parent_interface_name=LISTENER, arxc=50),
    iface("BackboneInterface[Client on Example Gateway/198.51.100.9:1001]", "BackboneClientInterface",
          parent_interface_name=LISTENER),
    iface("AutoInterface[Default Interface]", "AutoInterface", short_name="Default Interface", peers=1),
    iface("TCPInterface[Private Net/private.example:4242]", "TCPClientInterface", short_name="Private Net",
          arxc=100, ifac_netname="secretnet", ifac_signature=b"\x02" * 64),
    iface("TCPInterface[Down/down.example:4242]", "TCPClientInterface", short_name="Down", status=False),
]}


class SummarizeTest(unittest.TestCase):
    def test_counts(self):
        got = {i["name"]: i for i in gateway_stats.summarize(STATUS, "192.0.2.5")}
        self.assertEqual(list(got), ["Example Gateway", "Local network", "Private Net", "Down"])
        self.assertEqual(got["Example Gateway"]["neighbors"], 2)  # own link left out
        self.assertEqual(got["Example Gateway"]["announces_per_min"], 120.0)
        self.assertEqual([got[n]["neighbors"] for n in ("Local network", "Private Net", "Down")], [1, 1, 0])
        self.assertFalse(got["Down"]["up"])

    def test_own_address_needs_a_full_match(self):
        self.assertEqual(gateway_stats.summarize(STATUS, "192.0.2.50")[0]["neighbors"], 3)
        self.assertEqual(gateway_stats.summarize(STATUS, None)[0]["neighbors"], 3)

    def test_nothing_private_survives(self):
        text = json.dumps(gateway_stats.summarize(STATUS, "192.0.2.5"))
        for secret in ("192.0.2", "198.51.100", "0.0.0.0", "private.example", "4242", "secretnet", "ifac"):
            self.assertNotIn(secret, text)

    def test_announces_skip_local_and_child_interfaces(self):
        self.assertEqual(gateway_stats.announces_received(STATUS), 100)


class CollectorTest(unittest.TestCase):
    def test_retries_sooner_after_a_failure(self):
        for effect, wait in ((ConnectionRefusedError(), gateway_stats.RETRY),
                             ([({}, "no path")], gateway_stats.RETRY),
                             ([({}, None)], gateway_stats.INTERVAL)):
            with mock.patch.object(gateway_stats, "collect", side_effect=effect):
                c = gateway_stats.Collector(None, lambda msg: None)
                c.tick()
                c.thread.join()
            self.assertAlmostEqual(c.started + gateway_stats.INTERVAL - time.time(), wait, delta=2)


class PageTest(unittest.TestCase):
    def page(self, name, stats=None):
        with tempfile.TemporaryDirectory() as tmp:
            if stats is not None:
                Path(tmp, "stats.json").write_text(json.dumps(stats))
            out = subprocess.run([sys.executable, str(ROOT / "pages" / name)], capture_output=True, text=True,
                                 env={"PATH": os.environ["PATH"], "RNS_APPS_DATA": tmp}).stdout
            self.assertFalse(Path(tmp, "errors.log").exists(), out)
            return out

    def stats(self, age):
        ts = int(time.time()) - age
        return {"node": {"updated": ts, "announces": 12345},
                "gateway": {"updated": ts, "interfaces": gateway_stats.summarize(STATUS, "192.0.2.5")}}

    def test_fresh(self):
        out = self.page("stats.mu", self.stats(60))
        self.assertRegex(out, r"Neighbors:\S* 4")
        for text in ("12,345", "2 connected, 120 announces/min", "Private Net", "down", "Updated 1 min ago"):
            self.assertIn(text, out)
        self.assertIn("4 neighbors, more stats", self.page("about.mu", self.stats(60)))

    def test_stale_does_not_claim_up(self):
        out = self.page("stats.mu", self.stats(7200))
        self.assertIn("The gateway last answered 2 h ago.", out)
        self.assertIn("unknown", out)
        self.assertNotIn("Neighbors:", out)
        self.assertNotIn("connected,", out)
        self.assertIn("Interfaces and stats", self.page("about.mu", self.stats(7200)))

    def test_no_data_yet(self):
        self.assertNotIn("Interfaces", self.page("stats.mu"))
        self.assertIn("Interfaces and stats", self.page("about.mu"))


if __name__ == "__main__":
    unittest.main()
