#!/usr/bin/env python3
"""
Text web browser (port of bpq-apps www.py): fetch a page, strip it to text,
and make its links followable. Type a URL, or words to search FrogFind (a
text-friendly search engine).

Only public http(s) hosts are fetched, through ra.safe_get: private,
loopback and link-local addresses are refused at every redirect, and the
connection goes to the address that was checked. Responses are capped at
500 KB and cached for 30 minutes. gopher:// links open in the GOPHER page.

Optional config.json key "www_bookmarks": [{"name": ..., "url": ...}].

Version: 1.1
Author: Brad Brown Jr (KC1JMH)
"""

import codecs
import os
import re
import sys
import urllib.parse

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import htmltext  # noqa: E402
import rnsapps as ra  # noqa: E402

VERSION = "1.1"
TTL = 1800
MAX_BYTES = 500 * 1024
TIMEOUT = 12
LINES_PER_PAGE = 40
BOOKMARKS = [
    {"name": "FrogFind search", "url": "https://frogfind.com/"},
    {"name": "NPR text news", "url": "https://text.npr.org/"},
    {"name": "CNN lite", "url": "https://lite.cnn.com/"},
    {"name": "Wikipedia (see also WIKI)", "url": "https://en.m.wikipedia.org/"},
    {"name": "ARRL", "url": "https://www.arrl.org/"},
]


def check_url(url):
    """Fail fast with a visitor-friendly ra.FetchError before fetching: bad
    scheme or port, or a host that isn't public. safe_get repeats these
    checks for every hop and connects to the address it checked."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        raise ra.BlockedAddress("Only http and https addresses work here.")
    try:
        port = parts.port or (443 if parts.scheme.lower() == "https" else 80)
    except ValueError:
        raise ra.BlockedAddress("That address has a bad port number.") from None
    if port not in ra.SAFE_PORTS:
        raise ra.BlockedAddress("That port isn't allowed.")
    ra.resolve_public(parts.hostname, port)


def decode(raw, ctype):
    charset = re.search(r"charset=\"?([\w.:-]+)", ctype)
    name = charset.group(1) if charset else "utf-8"
    try:
        codecs.lookup(name)
    except LookupError:
        name = "utf-8"
    return raw.decode(name, "replace")


def fetch(url):
    resp = ra.safe_get(url, timeout=TIMEOUT, max_bytes=MAX_BYTES, truncate=True,
                       headers={"Accept": "text/html,text/plain;q=0.9"})
    ctype = resp.headers.get("Content-Type", "")
    if "html" not in ctype and "text" not in ctype and ctype:
        return {"url": resp.url, "kind": "other", "type": ctype, "body": ""}
    body = decode(resp.body, ctype)
    return {"url": resp.url, "kind": "text" if "html" not in ctype else "html", "type": ctype, "body": body}


def enc(url):
    return urllib.parse.quote(url, safe="/:")


def clean(value):
    """Tidy a typed address. '=' must survive (query strings); links carry
    the URL percent-encoded by enc(), so it can't break a link variable."""
    return value.replace("|", " ").replace("`", " ").strip()


def link_fn(label, url):
    m = re.match(r"^https?://duckduckgo\.com/l/\?(?:.*&)?uddg=([^&]+)", url)
    if m:
        url = urllib.parse.unquote(m.group(1))
    if url.startswith("gopher://"):
        return ra.link(label[:60], "gopher", g=enc(url))
    if url.startswith(("http://", "https://")):
        return ra.link(label[:60], "www", u=enc(url))
    return ra.esc(label)


def normalize(text):
    text = text.strip()
    if re.match(r"^https?://", text, re.I):
        return text
    if " " not in text and "." in text and not text.endswith("."):
        return "https://" + text
    return "https://frogfind.com/?q=" + urllib.parse.quote_plus(text)


def render():
    cfg = ra.config()
    target = urllib.parse.unquote(ra.var("u")) or (normalize(clean(ra.field("url"))) if clean(ra.field("url")) else "")
    out = [ra.heading("Web"), "URL or search words:", ra.input_field("url", 30, ""), ra.submit("Go", "www", "url"), ""]
    if not target:
        out.append(ra.heading("Bookmarks", 2))
        out += [ra.link(b["name"][:40], "www", u=enc(b["url"])) for b in cfg.get("www_bookmarks", BOOKMARKS)]
        out += ["", ra.dim("Text-only browsing: no images, scripts or forms.")]
        return "\n".join(out + [ra.nav()])

    try:
        check_url(target)
    except ra.BlockedAddress as e:
        return "\n".join(out + [ra.color(str(e), ra.C_WARN), ra.nav(("Web home", "www"))])
    except ra.FetchError:
        pass  # can't resolve now (offline?): a cached copy may still be served below

    res = ra.cached("www_" + target, TTL, lambda: fetch(target))
    if res.data is None and target.startswith("https://frogfind.com/?q="):
        # FrogFind is often down; DuckDuckGo's lite page is also plain text.
        target = "https://lite.duckduckgo.com/lite/?q=" + target.split("?q=", 1)[1]
        res = ra.cached("www_" + target, TTL, lambda: fetch(target))
    page, ts, stale = res
    if page is None:
        why = " ({})".format(str(res.error).rstrip(".")) if isinstance(res.error, ra.FetchError) else ""
        return "\n".join(out + [ra.color("Couldn't load that page{} and nothing is cached.".format(why), ra.C_WARN),
                                ra.dim(urllib.parse.urlsplit(target).netloc), ra.nav(("Web home", "www"))])
    host = urllib.parse.urlsplit(page["url"]).netloc
    out += [ra.bold(host), ra.freshness(ts, stale), ""]
    if page["kind"] == "other":
        out += [ra.esc("That address is a {} file, which can't be shown here.".format(page["type"][:60] or "binary")),
                ra.dim(page["url"][:120])]
        return "\n".join(out + [ra.nav(("Web home", "www"))])
    if page["kind"] == "text":
        lines = ra.paragraphs(page["body"])
    else:
        lines = htmltext.to_micron(page["body"], page["url"], link_fn, ra.esc)
    pages = max((len(lines) + LINES_PER_PAGE - 1) // LINES_PER_PAGE, 1)
    p = min(max(ra.int_var("p", 1), 1), pages)
    out += lines[(p - 1) * LINES_PER_PAGE:p * LINES_PER_PAGE] or ["(This page has no readable text.)"]
    out += ["", ra.dim("Page {} of {}".format(p, pages))]
    here = enc(page["url"])
    pager = []
    if p > 1:
        pager.append(ra.link("< Prev", "www", u=here, p=p - 1))
    if p < pages:
        pager.append(ra.link("Next >", "www", u=here, p=p + 1))
    pager.append(ra.link("Web home", "www"))
    return "\n".join(out + [ra.nav(*pager)])


if __name__ == "__main__":
    ra.run(render)
