"""Check that untrusted text, link labels, link variables and field values
survive the trip through Micron.

Pure stdlib. When NomadNet is importable (its pipx venv, or NOMADNET_SITE
pointing at a site-packages folder), the output is also fed to NomadNet's
own MicronParser; otherwise those tests are skipped.
"""
import glob
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "lib"))
import bbs  # noqa: E402
import rnsapps as ra  # noqa: E402

HOSTILE = [
    "#comment",
    "#!c=3600",
    "-",
    "-x",
    "<reset",
    ">>heading",
    "`t",
    "`{abc:/page/x.mu}",
    "`(alt`:/media/x.png)",
    "`=",
    "\\back",
    "x`:" + "a" * 32 + ":/page/evil.mu]",
    "a > b < c",
    "\u0301`t",
    "\u0301>>heading",
    "\u200d-",
    "\ufeff`{abc:/page/x.mu}",
    "\x01`(alt`:/media/x.png)",
    "\U0001f3fb\u0301#comment",
]


def visible(line):
    """Rough visible text of one micron line: drops formatting and link
    targets, keeps labels and escaped characters."""
    line = re.sub(r"`\[([^`\]]*)`[^\]]*\]", r"\1", line)
    line = re.sub(r"`[FB](T[0-9a-fA-F]{6}|[0-9a-fA-Fg]{3})", "", line)
    line = re.sub(r"`[!*_fbacl`]", "", line)
    line = re.sub(r"\\(.)", r"\1", line)
    return line.lstrip("<").lstrip(">")


# ------------------------------------------------------------- NomadNet ---

def _load_nomadnet():
    paths = [os.environ.get("NOMADNET_SITE", "")]
    paths += glob.glob(os.path.expanduser("~/.local/share/pipx/venvs/nomadnet/lib/python3*/site-packages"))
    for path in [p for p in paths if p and os.path.isdir(p)]:
        if path not in sys.path:
            sys.path.append(path)
    try:
        import urwid
        import nomadnet
        from nomadnet.ui.textui import MicronParser
        import nomadnet.ui.TextUI as TextUI
    except Exception:
        return None

    class Screen(urwid.BaseScreen):
        def draw_screen(self, size, canvas):
            pass

    class UI:
        colormode = 256
        screen = Screen()

    class App:
        config = {"textui": {"theme": TextUI.THEME_DARK}}
        ui = UI()

    nomadnet.NomadNetworkApp.get_shared_instance = staticmethod(lambda: App())
    return urwid, MicronParser


NN = _load_nomadnet()


class Delegate:
    pass


def nn_rows(markup, width=60):
    """Each display row NomadNet makes: text, links, fields, depth padding."""
    from nomadnet.util import strip_modifiers
    urwid, mp = NN
    rows = []
    # Browser.py deletes some characters before it parses, so do the same here.
    for attrmap in mp.markup_to_attrmaps(strip_modifiers(markup), url_delegate=Delegate()):
        widget = attrmap.original_widget
        row = {"links": [], "fields": [], "indent": 0, "kind": type(widget).__name__}

        def walk(w):
            if isinstance(w, urwid.AttrMap):
                return walk(w.original_widget)
            if isinstance(w, urwid.Padding):
                row["indent"] = w.left
                return walk(w.original_widget)
            if isinstance(w, urwid.Columns):
                for child in w.contents:
                    walk(child[0])
                return
            if hasattr(w, "field_name") and hasattr(w, "edit_text"):
                row["fields"].append((w.field_name, w.edit_text))
                return
            if isinstance(w, urwid.Text):
                text, attrs = w.get_text()
                pos = 0
                for spec, n in attrs:
                    if isinstance(spec, mp.LinkSpec):
                        row["links"].append((text[pos:pos + n], spec.link_target, spec.link_fields or []))
                    pos += n
        walk(widget)
        row["text"] = b"\n".join(widget.render((width,)).text).decode().rstrip()
        rows.append(row)
    return rows


def nn_vars(fields):
    """What NomadNet's Browser.handle_link sends as var_* (Browser.py ~403-407)."""
    out = {}
    for e in fields:
        if "=" in e:
            c = e.split("=")
            if len(c) == 2:
                out["var_" + c[0]] = c[1]
    return out


# ---------------------------------------------------------------- tests ---

class EnvTestCase(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)


class EscapeTests(EnvTestCase):
    def test_line_start_markup_is_escaped(self):
        self.assertEqual(ra.esc("#x"), "\\#x")
        self.assertEqual(ra.esc("-"), "\\-")
        self.assertEqual(ra.esc("<x"), "\\<x")
        self.assertEqual(ra.esc(">x"), "\\>x")
        self.assertEqual(ra.esc("`t"), "`!`!\\`t")
        self.assertEqual(ra.esc("a#b"), "a#b")

    def test_text_cannot_hold_a_link(self):
        self.assertEqual(ra.esc("see [https://example.com]"), "see \\[https://example.com]")
        self.assertEqual(ra.esc("[x`:/page/e.mu]"), "\\[x\\`:/page/e.mu]")
        self.assertEqual(ra.esc("\\[x]"), "\\\\\\[x]")
        for shown in (ra.dim("[x]"), ra.bold("[x]"), ra.color("[x]", "fff"), ra.heading("[x]")):
            self.assertIn("\\[x]", shown)

    def test_empty_text_is_left_alone(self):
        self.assertEqual(ra.esc(""), "")

    def test_paragraphs_and_body_lines_keep_every_line(self):
        text = "\n".join(HOSTILE)
        for lines in (ra.paragraphs(text), bbs.body_lines(text)):
            self.assertEqual(len(lines), len(HOSTILE))
            for line in lines:
                self.assertFalse(line[:1] in "#-<>", line)
                self.assertFalse(line.startswith("\\`"), line)
                self.assertNotEqual(line, "`=")

    def test_link_label_cannot_close_or_split_the_link(self):
        label = ra.link_label("x`:" + "a" * 32 + ":/page/evil.mu]y[z\nw\\v")
        self.assertNotIn("]", label)
        self.assertNotIn("`", label)
        self.assertNotIn("\n", label)
        self.assertIn("\\v", label)
        out = ra.link("t]i`tle", "msg", t=1)
        self.assertEqual(out.count("]"), 1)
        self.assertEqual(out.count("`"), 7)

    def test_link_variables_round_trip(self):
        value = "a]b|c=d`e f%41\\g>h*"
        out = ra.link("x", "mail", box=value, n=5)
        fields = re.search(r"`\[[^`]*`[^`]*`([^\]]*)\]", out).group(1).split("|")
        self.assertEqual(len(fields), 2)
        for name, raw in nn_vars(fields).items():
            os.environ[name] = raw
        self.assertEqual(ra.var("box"), value)
        self.assertEqual(ra.int_var("n"), 5)
        self.assertEqual(ra.var("missing", "in"), "in")

    def test_submit_variables_are_encoded(self):
        out = ra.submit("Go", "nodes", "addr|name", c="News & Weather|x=y")
        self.assertIn("`f_addr|f_name|c=News%20%26%20Weather%7Cx%3Dy]", out)

    def test_field_values_round_trip_without_doubling(self):
        value = "C:\\temp > out `x`"
        markup = ra.input_field("name", 30, value)
        data = re.search(r"`<30\|f_name`([^>]*)>", markup).group(1)
        self.assertNotIn(">", data)
        self.assertIn("C:\\temp", data)
        # Shown and saved again and again, the value stays the same.
        for _ in range(3):
            os.environ["field_name"] = data
            self.assertEqual(ra.field("name"), value)
            data = re.search(r"`<30\|f_name`([^>]*)>", ra.input_field("name", 30, ra.field("name"))).group(1)

    def test_page_color_headers_cannot_be_injected(self):
        for text in ("#!bg=f00", "x #!fg=000"):
            self.assertNotIn("#!", ra.esc(text))
            self.assertTrue(all("#!" not in line for line in ra.paragraphs(text)))

        for hidden in ("\u0301", "\u200d", "\x01", "\U0001f3fb", "\u0301\u202e"):
            self.assertNotIn("#!", ra.esc("x #" + hidden + "!bg=f00").replace(hidden, ""))

    def test_accents_inside_text_are_kept(self):
        for text in ("m\u00e9m\u00e8re", "e\u0301t\u00e9", "\u0939\u093f\u0928\u094d\u0926\u0940", "\U0001f44d\U0001f3fd"):
            self.assertEqual(ra.esc(text), text)
        self.assertEqual(ra.esc("\u0301\u200d"), "")

    def test_nav_resets_section_depth(self):
        self.assertTrue(ra.nav().startswith("<\n"))


class PhoneWidthTests(unittest.TestCase):
    def run_page(self, page, data_dir):
        env = {"PATH": os.environ.get("PATH", ""), "RNS_APPS_DATA": data_dir}
        result = subprocess.run([sys.executable, str(ROOT / "pages" / page)], env=env,
                                capture_output=True, text=True, timeout=30, check=True)
        return result.stdout.splitlines()

    def test_hamqsl_rows_fit_a_phone(self):
        data = {f: "QUIET" for f in ["updated", "solarflux", "sunspots", "aindex", "kindex", "kindexnt",
                                      "xray", "heliumline", "protonflux", "aurora", "normalization",
                                      "solarwind", "magneticfield", "latdegree", "geomagfield",
                                      "signalnoise", "muf", "muffactor", "fof2", "electronflux"]}
        for band in ["80m-40m", "30m-20m", "17m-15m", "12m-10m"]:
            data[band + "_day"] = data[band + "_night"] = "Good"
        for loc in ["europe_6m", "europe_4m", "europe", "north_america"]:
            data["eskip_" + loc] = "Band Closed"
        data["vhf_aurora"] = "Band Closed"
        with tempfile.TemporaryDirectory() as tmp:
            os.makedirs(os.path.join(tmp, "cache"))
            import hashlib
            name = "hamqsl-{}.json".format(hashlib.sha1(b"hamqsl").hexdigest())
            with open(os.path.join(tmp, "cache", name), "w") as f:
                json.dump({"ts": time.time(), "data": data}, f)
            lines = self.run_page("hamqsl.mu", tmp)
        # Label rows and the band table; headings and the freshness note wrap at spaces.
        body = [visible(l) for l in lines]
        body = [l for l in body if re.match(r"^[\w() -]{2,13}: +\S", l) or re.match(r"^(Band |\d+m-\d+m)", l)]
        self.assertEqual(len(body), 29)  # 23 data rows, source report, band header, 4 bands
        for line in body:
            self.assertLessEqual(len(line), 34, line)

    def test_about_urls_fit_a_phone(self):
        with tempfile.TemporaryDirectory() as tmp:
            lines = self.run_page("about.mu", tmp)
        urls = [l for l in lines if "github.com" in l]
        self.assertEqual(len(urls), 2)
        for line in urls:
            self.assertLessEqual(len(line), 32, line)


@unittest.skipUnless(NN, "NomadNet is not importable")
class NomadNetParserTests(EnvTestCase):
    def test_hostile_lines_render_as_text(self):
        markup = "\n".join(ra.paragraphs("\n".join(HOSTILE)) + ["END"])
        rows = nn_rows(markup)
        from nomadnet.util import strip_modifiers
        self.assertEqual([r["text"] for r in rows], [strip_modifiers(t) for t in HOSTILE] + ["END"])
        self.assertTrue(all(not r["links"] for r in rows))

    def test_body_lines_render_as_text(self):
        rows = nn_rows("\n".join(bbs.body_lines("#tag\n-\n<b>\n> quoted\n`t\nlast")))
        self.assertEqual([r["text"] for r in rows], ["#tag", "-", "<b>", "> quoted", "`t", "last"])

    def test_hostile_link_label_makes_one_link_to_the_real_target(self):
        evil = "x`:" + "a" * 32 + ":/page/evil.mu]"
        for label in (evil, "back`tick", "C:\\path"):
            rows = nn_rows(ra.link(label, "msg", t=7))
            links = [l for r in rows for l in r["links"]]
            self.assertEqual(len(links), 1, label)
            text, target, fields = links[0]
            self.assertEqual(target, ":/page/msg.mu")
            self.assertEqual(fields, ["t=7"])
            self.assertEqual(text, ra.link_label(label))
            self.assertEqual(rows[0]["text"], ra.link_label(label))

    def test_link_variables_survive_the_parser(self):
        value = "x]y|z=w`v u"
        rows = nn_rows(ra.link("Go", "nodes", b=value, v="cat"))
        (_, target, fields), = [l for r in rows for l in r["links"]]
        for name, raw in nn_vars(fields).items():
            os.environ[name] = raw
        self.assertEqual(ra.var("b"), value)
        self.assertEqual(ra.var("v"), "cat")

    def test_field_value_survives_the_parser(self):
        value = "C:\\temp > out `x` & <y>"
        rows = nn_rows(ra.input_field("loc", 40, value))
        (name, edit_text), = rows[0]["fields"]
        self.assertEqual(name, "f_loc")
        os.environ["field_loc"] = edit_text
        self.assertEqual(ra.field("loc"), value)

    def test_nav_is_not_indented_after_a_subsection(self):
        rows = nn_rows("\n".join([ra.heading("Top"), ra.heading("Sub", 2), "inside", ra.nav()]))
        inside = [r for r in rows if r["text"].strip() == "inside"][0]
        footer = [r for r in rows if "Main menu" in r["text"]][0]
        self.assertEqual(inside["indent"], 2)
        self.assertEqual(footer["indent"], 0)
        self.assertEqual(rows[-2]["kind"], "Divider")


if __name__ == "__main__":
    unittest.main()
