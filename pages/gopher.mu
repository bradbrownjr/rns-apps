#!/usr/bin/env python3
"""
Gopher browser (port of bpq-apps gopher.py).

Browse gopherspace from Reticulum: menus become links, text files are paged,
search items get a query box. Only public hosts are reachable (private,
loopback and link-local addresses are refused so the node can't be used to
probe its own network), only on gopher ports (70 and 7070 unless the sysop
adds more), and selectors can't hold line breaks, so the page can't be used
to send arbitrary lines to other services. Responses are cached for 30
minutes and capped at 100 KB.

Optional config.json keys: "gopher_home" (default gopher.floodgap.com),
"gopher_bookmarks" ([{"name": ..., "url": ...}]) and "gopher_ports" (extra
ports to allow, e.g. [7071]).

An optional /data/apps/gopher.json provides a sysop-published read-only
mirror. Keys in items are item type plus selector. No request value is
used as a filename or passed to a socket for the mirrored host on port 70.

Version: 1.2
Author: Brad Brown Jr (KC1JMH)
"""

import os
import re
import sys
import time
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import rnsapps as ra  # noqa: E402

VERSION = "1.2"
TTL = 1800
MAX_BYTES = 100 * 1024
TIMEOUT = 12
ITEMS_PER_PAGE = 25
CHUNK = 2200
DEFAULT_HOME = "gopher.floodgap.com"
DEFAULT_BOOKMARKS = [
    {"name": "Floodgap", "url": "gopher://gopher.floodgap.com"},
    {"name": "SDF", "url": "gopher://sdf.org"},
    {"name": "Bitreich", "url": "gopher://bitreich.org"},
]
HOST_RE = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
# Gopher is "send one line, read until close", which is also enough to talk
# to SMTP, Redis and other line-based services. Port 70 is gopher's assigned
# port (RFC 1436 section 2); 7070 is a common alternate. Anything else must be
# listed by the sysop in "gopher_ports".
PORTS = frozenset({70, 7070})
BAD_CHARS = re.compile(r"[\r\n\t\x00]")


def allowed_ports():
    extra = ra.config().get("gopher_ports", [])
    return PORTS | {p for p in extra if isinstance(p, int) and 0 < p < 65536}


def check_selector(selector):
    """RFC 1436 selectors are one line with no tab. CR, LF, tab or NUL would
    let a visitor append their own lines to the request."""
    if BAD_CHARS.search(selector):
        raise ValueError("That gopher selector has characters that aren't allowed.")
    return selector


def parse_url(text):
    """gopher://host[:port][/type[selector]] or host[:port] -> (host, port, type, selector)."""
    text = text.strip()
    text = re.sub(r"^gopher://", "", text, flags=re.I)
    hostport, _, rest = text.partition("/")
    host, _, port = hostport.partition(":")
    if not HOST_RE.match(host) or (port and not (port.isdigit() and len(port) <= 5)):
        raise ValueError("That doesn't look like a gopher address (try gopher.floodgap.com).")
    gtype = rest[:1] or "1"
    if BAD_CHARS.search(gtype):
        raise ValueError("That doesn't look like a gopher address (try gopher.floodgap.com).")
    selector = check_selector(urllib.parse.unquote(rest[1:]) if rest else "")
    port = int(port or 70)
    if port not in allowed_ports():
        raise ValueError("Gopher port {} isn't allowed here.".format(port))
    return host.lower(), port, gtype, selector


def clean_query(query):
    """Search words go after a tab on the request line: no tab or line breaks."""
    if query is None:
        return None
    return " ".join(BAD_CHARS.sub(" ", query).split()) or None


def fetch(host, port, selector, query=None):
    if port not in allowed_ports():
        raise PermissionError("Gopher port {} isn't allowed here.".format(port))
    check_selector(selector)
    addresses = ra.resolve_public(host, port)
    query = clean_query(query)
    request = selector + ("\t" + query if query is not None else "") + "\r\n"
    deadline = time.time() + TIMEOUT * 2
    sock = ra.connect_pinned(addresses, port, TIMEOUT)
    try:
        sock.sendall(request.encode("utf-8", "replace"))
        chunks, size = [], 0
        while size < MAX_BYTES and time.time() < deadline:
            data = sock.recv(8192)
            if not data:
                break
            chunks.append(data)
            size += len(data)
    finally:
        sock.close()
    return b"".join(chunks)[:MAX_BYTES].decode("utf-8", "replace")


def parse_menu(text):
    items = []
    for line in text.replace("\r", "").split("\n"):
        if line == "." or not line:
            continue
        gtype, rest = line[0], line[1:]
        parts = rest.split("\t")
        label = parts[0]
        selector = parts[1] if len(parts) > 1 else ""
        host = parts[2].strip() if len(parts) > 2 else ""
        try:
            port = int(parts[3].strip()) if len(parts) > 3 else 70
        except ValueError:
            port = 70
        items.append({"t": gtype, "label": label, "sel": selector, "host": host, "port": port})
    return items


def addr(host, port, gtype="1", selector=""):
    return "gopher://{}{}/{}{}".format(host, "" if port == 70 else ":{}".format(port), gtype, urllib.parse.quote(selector, safe="/"))


def clean(value):
    return value.replace("|", " ").replace("`", " ").replace("=", " ").strip()


def go(label, host, port, gtype, selector, **extra):
    """Link to a gopher item through this page."""
    return ra.link(label[:70], "gopher", g=urllib.parse.quote(addr(host, port, gtype, selector), safe="/:"), **extra)


def render():
    cfg = ra.config()
    mirror = ra.load_json(ra.data_path("gopher.json"), {})
    if not (isinstance(mirror, dict) and isinstance(mirror.get("host"), str)
            and HOST_RE.fullmatch(mirror["host"]) and isinstance(mirror.get("items"), dict)):
        mirror = {}
    home = cfg.get("gopher_home", DEFAULT_HOME)
    marks = cfg.get("gopher_bookmarks", DEFAULT_BOOKMARKS)
    if mirror:
        marks = [{"name": mirror.get("name") or mirror["host"], "url": "gopher://" + mirror["host"]}] + marks
    target = urllib.parse.unquote(ra.var("g")) or clean(ra.field("url"))
    out = [ra.heading("Gopher"),
           "Address: {}".format(ra.input_field("url", 28, "")),
           ra.submit("Go", "gopher", "url"), ""]
    if not target:
        out.append(ra.heading("Bookmarks", 2))
        out += [ra.link(m["name"][:40], "gopher", g=urllib.parse.quote(m["url"], safe="/:")) for m in marks]
        out += ["", ra.link("Home ({})".format(home), "gopher", g=urllib.parse.quote("gopher://" + home, safe="/:")),
                "", ra.dim("Pre-web text internet. Try Floodgap's menus.")]
        return "\n".join(out + [ra.nav()])

    try:
        host, port, gtype, selector = parse_url(target)
    except ValueError as e:
        return "\n".join(out + [ra.color(str(e), ra.C_WARN), ra.nav()])

    # The query arrives as a form field on the first search, then as a link
    # variable on later pages of the results.
    query = clean_query(ra.field("q") or ra.unquote(ra.var("q")) or None)
    qvar = {"q": ra.quote(query)} if query else {}
    if gtype == "7" and query is None:
        out += [ra.bold(host), "Search: {}".format(ra.input_field("q", 24, "")),
                ra.submit("Search", "gopher", "q", g=urllib.parse.quote(addr(host, port, "7", selector), safe="/:"))]
        return "\n".join(out + [ra.nav(("Gopher home", "gopher"))])
    if gtype not in ("0", "1", "7"):
        out += [ra.esc("This item is a type '{}' file (binary, image or web page) which can't be shown here.".format(gtype)),
                ra.dim(addr(host, port, gtype, selector))]
        return "\n".join(out + [ra.nav(("Gopher home", "gopher"))])

    if host == mirror.get("host") and port == 70:
        # Exact in-memory lookup only. Unknown selectors must not fall through to DNS.
        key = "1" if gtype == "1" and selector == "/" else gtype + selector
        body = mirror["items"].get(key)
        if query or gtype not in ("0", "1") or not isinstance(body, str) or len(body) > MAX_BYTES:
            return "\n".join(out + ["Item unavailable in the local edition.", ra.nav(("Gopher home", "gopher"))])
        out += [ra.bold(host), ra.dim("Local edition"), ""]
    else:
        key = "gopher_{}_{}_{}_{}".format(host, port, selector, query or "")
        try:
            ra.resolve_public(host, port)
        except ra.BlockedAddress as e:
            return "\n".join(out + [ra.color(str(e), ra.C_WARN), ra.nav(("Gopher home", "gopher"))])
        except ra.FetchError:
            pass  # can't resolve now (offline?): a cached copy may still be served below
        body, ts, stale = ra.cached(key, TTL, lambda: fetch(host, port, selector, query))
        if body is None:
            return "\n".join(out + [ra.color("Couldn't reach {} (and nothing is cached).".format(host), ra.C_WARN),
                                    ra.nav(("Gopher home", "gopher"))])

        out += [ra.bold(host), ra.freshness(ts, stale), ""]
    here = urllib.parse.quote(addr(host, port, gtype, selector), safe="/:")

    if gtype == "0":
        o = ra.int_var("o", 0)
        piece = body[o:o + CHUNK]
        if o + CHUNK < len(body):
            piece = piece.rsplit("\n", 1)[0] if "\n" in piece[len(piece) // 2:] else piece.rsplit(" ", 1)[0]
        out += ra.paragraphs(piece)
        end = o + len(piece)
        pager = []
        if o > 0:
            pager.append(ra.link("< Back", "gopher", g=here, o=max(o - CHUNK, 0), **qvar))
        if end < len(body):
            pager.append(ra.link("More >", "gopher", g=here, o=end, **qvar))
        if pager:
            out += ["", "  ".join(pager)]
        return "\n".join(out + [ra.nav(("Gopher home", "gopher"))])

    items = parse_menu(body)
    page = max(ra.int_var("p", 1), 1)
    pages = max((len(items) + ITEMS_PER_PAGE - 1) // ITEMS_PER_PAGE, 1)
    page = min(page, pages)
    for it in items[(page - 1) * ITEMS_PER_PAGE:page * ITEMS_PER_PAGE]:
        t = it["t"]
        if t == "i" or t == "3":
            out.append(ra.esc(it["label"]) if it["label"].strip() else "")
        elif t in ("0", "1", "7") and it["host"]:
            mark = {"0": "", "1": "/", "7": " ?"}[t]
            out.append(go(it["label"] + mark, it["host"], it["port"], t, it["sel"]))
        elif t == "h" and it["sel"].upper().startswith("URL:"):
            out.append(ra.dim("[web] {}".format(it["label"][:50])))
            out.append(ra.dim(it["sel"][4:][:120]))
        else:
            out.append(ra.dim("[{}] {}".format(t, it["label"][:60])))
    out += ["", ra.dim("Page {} of {}".format(page, pages))]
    pager = []
    if page > 1:
        pager.append(ra.link("< Prev", "gopher", g=here, p=page - 1, **qvar))
    if page < pages:
        pager.append(ra.link("Next >", "gopher", g=here, p=page + 1, **qvar))
    pager.append(ra.link("Gopher home", "gopher"))
    return "\n".join(out + [ra.nav(*pager)])


if __name__ == "__main__":
    ra.run(render)
