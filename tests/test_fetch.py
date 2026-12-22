"""Network fetch safety, size caps, cache keys and failure signalling."""
import importlib.machinery
import importlib.util
import io
import os
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import htmltext  # noqa: E402
import rnsapps as ra  # noqa: E402


def load_page(name):
    path = str(ROOT / "pages" / (name + ".mu"))
    loader = importlib.machinery.SourceFileLoader("page_" + name, path)
    spec = importlib.util.spec_from_loader(loader.name, loader)
    module = importlib.util.module_from_spec(spec)
    loader.exec_module(module)
    return module


class TempData(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.patches = [mock.patch.object(ra, "DATA_DIR", self.tmp.name),
                        mock.patch.object(ra, "CACHE_DIR", os.path.join(self.tmp.name, "cache"))]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.tmp.cleanup()


class AddressTests(unittest.TestCase):
    def test_private_and_special_addresses_refused(self):
        for addr in ["10.0.0.1", "172.16.0.1", "192.168.1.1", "127.0.0.1", "169.254.169.254",
                     "100.64.0.1", "0.0.0.0", "255.255.255.255", "240.0.0.1",
                     "224.0.0.1", "239.255.255.250", "::1", "fe80::1", "fc00::1", "fec0::1",
                     "ff0e::1", "ff02::1", "::ffff:127.0.0.1", "::ffff:10.0.0.1",
                     "::ffff:169.254.169.254", "2002:7f00:1::", "2002:c0a8:101::",
                     "64:ff9b::7f00:1", "64:ff9b::a00:1", "2001:db8::1", "not an ip"]:
            self.assertFalse(ra.is_public_ip(addr), addr)

    def test_public_addresses_allowed(self):
        for addr in ["8.8.8.8", "1.1.1.1", "2606:4700:4700::1111", "::ffff:8.8.8.8"]:
            self.assertTrue(ra.is_public_ip(addr), addr)

    def test_numeric_host_forms_resolve_to_loopback_and_are_refused(self):
        # getaddrinfo (inet_aton rules) reads these as 127.0.0.1.
        for host in ["2130706433", "0177.0.0.1", "0x7f.1", "127.1", "localhost", "[::1]", "::1"]:
            with self.assertRaises(ra.FetchError, msg=host):
                ra.resolve_public(host.strip("[]"), 80)

    def test_mixed_answers_refused(self):
        infos = [(2, 1, 6, "", ("93.184.216.34", 80)), (2, 1, 6, "", ("10.0.0.5", 80))]
        with mock.patch.object(ra.socket, "getaddrinfo", return_value=infos):
            with self.assertRaises(ra.BlockedAddress):
                ra.resolve_public("mixed.example", 80)

    def test_scheme_and_port_rules(self):
        for url in ["ftp://example.com/", "file:///etc/passwd", "gopher://example.com/",
                    "http://example.com:22/", "http://example.com:abc/", "http://example.com:99999/"]:
            with self.assertRaises(ra.BlockedAddress, msg=url):
                ra.safe_get(url)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        port = self.server.server_address[1]
        if self.path == "/ok":
            body = ("host=" + self.headers.get("Host", "") + " tok=" + self.headers.get("X-Tok", "")).encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/redir-same":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.end_headers()
        elif self.path == "/redir-private":
            self.send_response(302)
            self.send_header("Location", "http://127.0.0.2:{}/ok".format(port))
            self.end_headers()
        elif self.path == "/loop":
            self.send_response(302)
            self.send_header("Location", "/loop")
            self.end_headers()
        elif self.path == "/big":
            body = b"x" * 100_000
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()


class LocalServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def url(self, path, host="127.0.0.1"):
        return "http://{}:{}{}".format(host, self.port, path)

    def get(self, path, **kw):
        kw.setdefault("ports", {self.port})
        kw.setdefault("timeout", 5)
        return ra.safe_get(self.url(path), **kw)

    def only_first_loopback_public(self):
        """Pretend 127.0.0.1 is public so the local server can stand in for
        the internet; every other address keeps the real rule."""
        real = ra.is_public_ip
        return mock.patch.object(ra, "is_public_ip", side_effect=lambda a: a == "127.0.0.1" or real(a))

    def test_loopback_refused(self):
        with self.assertRaises(ra.BlockedAddress):
            self.get("/ok")

    def test_success_and_same_host_redirect(self):
        with self.only_first_loopback_public():
            resp = self.get("/redir-same", headers={"X-Tok": "t"})
        self.assertEqual(resp.status, 200)
        self.assertTrue(resp.url.endswith("/ok"))
        self.assertIn(b"tok=t", resp.body)

    def test_redirect_to_private_refused(self):
        with self.only_first_loopback_public():
            with self.assertRaises(ra.BlockedAddress):
                self.get("/redir-private")

    def test_redirect_limit_and_no_redirects(self):
        with self.only_first_loopback_public():
            with self.assertRaises(ra.FetchError):
                self.get("/loop")
            with self.assertRaises(ra.FetchError):
                self.get("/redir-same", max_redirects=0)

    def test_http_errors_raise(self):
        with self.only_first_loopback_public():
            with self.assertRaises(ra.HTTPStatusError) as cm:
                self.get("/missing")
        self.assertEqual(cm.exception.status, 404)

    def test_connects_to_validated_address_without_second_lookup(self):
        infos = [(2, 1, 6, "", ("127.0.0.1", self.port))]
        with self.only_first_loopback_public(), \
                mock.patch.object(ra.socket, "getaddrinfo", return_value=infos) as gai:
            resp = ra.safe_get(self.url("/ok", host="pinned.example"), ports={self.port}, timeout=5)
        self.assertEqual(gai.call_count, 1)
        self.assertIn("host=pinned.example:{}".format(self.port).encode(), resp.body)

    def test_byte_cap(self):
        with self.only_first_loopback_public():
            with self.assertRaises(ra.TooLarge):
                self.get("/big", max_bytes=1000)
            resp = self.get("/big", max_bytes=1000, truncate=True)
        self.assertEqual(len(resp.body), 1000)
        self.assertTrue(resp.truncated)
        with self.assertRaises(ra.TooLarge):
            ra.http_get(self.url("/big"), max_bytes=1000)
        self.assertEqual(len(ra.http_get(self.url("/big"), max_bytes=100_000)), 100_000)
        self.assertEqual(len(ra.http_get(self.url("/big"), max_bytes=10, truncate=True)), 10)


class CacheTests(TempData):
    def test_keys_do_not_collide(self):
        pairs = [("dict_a b", "dict_a.b"), ("wiki_wp_Mercury", "wiki_wp_mercury"),
                 ("www_https://x.org/?a=1&b=2", "www_https://x.org/?a_1_b_2")]
        for a, b in pairs:
            self.assertNotEqual(ra.cache_path(a), ra.cache_path(b))

    def test_long_key(self):
        key = "www_https://example.org/" + "a" * 3000
        self.assertLess(len(os.path.basename(ra.cache_path(key))), 255)
        calls = []
        ra.cached(key, 60, lambda: calls.append(1) or "page")
        data, ts, stale = ra.cached(key, 60, lambda: calls.append(1) or "page")
        self.assertEqual((data, stale, len(calls)), ("page", False, 1))

    def test_failure_is_signalled(self):
        def boom():
            raise OSError("down")
        res = ra.cached("k", 60, boom)
        data, ts, stale = res
        self.assertIsNone(data)
        self.assertTrue(res.failed)
        self.assertIsInstance(res.error, OSError)
        ra.cached("k2", 60, lambda: None)
        ok = ra.cached("k2", 60, boom)
        self.assertFalse(ok.failed)          # found nothing, but didn't fail
        ra.cache_put("k3", "old")
        res = ra.cached("k3", 0, boom)
        self.assertEqual((res.data, res.stale, res.failed), ("old", True, True))

    def test_failure_not_cached(self):
        ra.cached("k", 60, lambda: (_ for _ in ()).throw(OSError()))
        self.assertEqual(ra.cache_peek("k"), (None, None))


class GopherTests(TempData):
    @classmethod
    def setUpClass(cls):
        cls.g = load_page("gopher")

    def test_local_edition(self):
        ra.save_json(ra.data_path("gopher.json"), {
            "host": "example.org", "name": "Local guides",
            "items": {"1": "0Read me\t/read.txt\texample.org\t70", "0/read.txt": "Hello there"}})
        with mock.patch.object(ra, "resolve_public", side_effect=AssertionError):
            for target, expected in [("", "Local guides"), ("example.org/1/", "Read me"),
                                     ("example.org/0/read.txt", "Hello there"),
                                     ("example.org/0/../config.json", "unavailable"),
                                     ("example.org/1/read.txt", "unavailable")]:
                with mock.patch.dict(os.environ, {"var_g": target}):
                    self.assertIn(expected, self.g.render())
        with mock.patch.object(ra, "resolve_public", side_effect=ra.BlockedAddress("blocked")):
            with mock.patch.dict(os.environ, {"var_g": "other.example.org"}):
                self.assertIn("blocked", self.g.render())

    def test_selector_line_breaks_refused(self):
        for url in ["gopher://example.org/0foo%0d%0aQUIT", "gopher://example.org/0a%0ab",
                    "gopher://example.org/1x%09y", "gopher://example.org/1x%00"]:
            with self.assertRaises(ValueError, msg=url):
                self.g.parse_url(url)

    def test_ports(self):
        self.assertEqual(self.g.parse_url("gopher://example.org/1/x")[1], 70)
        self.assertEqual(self.g.parse_url("example.org:7070")[1], 7070)
        for port in (25, 6379, 80, 0, 123456):
            with self.assertRaises(ValueError):
                self.g.parse_url("gopher://example.org:{}/".format(port))
        with self.assertRaises(PermissionError):
            self.g.fetch("example.org", 25, "")
        with self.assertRaises(ValueError):
            self.g.fetch("example.org", 70, "a\r\nb")

    def test_query_cleaned(self):
        self.assertEqual(self.g.clean_query("ham\r\nQUIT\tx"), "ham QUIT x")
        self.assertIsNone(self.g.clean_query(" \t "))


class NewsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.n = load_page("news")

    def test_chunks_cover_text_exactly(self):
        text = " ".join("word{}".format(i) for i in range(3000)) + "\n\npara two " * 50
        o, pieces = 0, []
        while o < len(text):
            piece, end = self.n.chunk(text, o)
            self.assertLessEqual(len(piece), self.n.CHUNK)
            self.assertGreater(end, o)
            pieces.append(piece)
            o = end
        self.assertEqual("".join(pieces), text)
        self.assertTrue(all(p.endswith((" ", "\n")) for p in pieces[:-1]))

    def test_truncated_feed_keeps_finished_items(self):
        raw = (b"<?xml version='1.0'?><rss><channel>"
               + b"".join(b"<item><title>T%d</title><link>https://x/%d</link></item>" % (i, i) for i in range(5))
               + b"<item><title>cut off")
        items = self.n.parse_feed(raw)
        self.assertEqual([i["title"] for i in items], ["T0", "T1", "T2", "T3", "T4"])

    def test_garbage_feed_raises(self):
        with self.assertRaises(Exception):
            self.n.parse_feed(b"<html><body>not a feed</body></html>")


class DictTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = load_page("dict")

    def test_status_codes(self):
        for line in ["420 Server temporarily unavailable", "421 shutting down",
                     "530 Access denied", "550 Invalid database", ""]:
            with self.assertRaises(self.d.DictError, msg=line):
                self.d._expect(io.StringIO(line + "\r\n" if line else ""), "220", "150", "552")
        self.assertTrue(self.d._expect(io.StringIO("552 no match\r\n"), "150", "552").startswith("552"))


class PreTests(unittest.TestCase):
    def test_pre_keeps_lines(self):
        out = htmltext.to_micron("<p>a</p><pre>line 1\n  line `2`\n\tx</pre><p>b</p>",
                                 "https://example.org/", lambda l, u: l, ra.esc)
        self.assertIn("line 1", out)
        self.assertIn("  line \\`2\\`", out)
        self.assertIn("        x", out)


class RepeaterTests(unittest.TestCase):
    def test_user_agent_contact(self):
        r = load_page("repeater")
        self.assertNotIn(";", r.user_agent({}))
        ua = r.user_agent({"contact": "sysop@example.org\r\nX-Evil: 1"})
        self.assertIn("; sysop@example.org X-Evil: 1)", ua)
        self.assertNotIn("\n", ua)


if __name__ == "__main__":
    unittest.main()
