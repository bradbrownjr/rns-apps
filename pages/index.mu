#!/usr/bin/env python3
"""
rns-apps home page: categorized app menu (port of bpq-apps apps.py).

Version: 1.13
Author: Brad Brown Jr (KC1JMH)
"""

import os
import sys
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import bbs  # noqa: E402
import rnsapps as ra  # noqa: E402

VERSION = "1.13"

# Left-aligned and pre-indented: centering (`c) would center every line of the
# block on its own and shear the art.
LOGO = r"""
               ##  ####
             ###########
           #############
           #############
          ##############
          ##############
        ##################
      ####################
      ######################
      #######################
      #####################
      #################
      ###########
      #########
      #####
       ##
        #

          MaineLAN Gateway
"""


def welcome(ident):
    """Short lines: phone screens only fit about 36 columns."""
    now = ra.dim("{} UTC".format(ra.utc_now().strftime("%H:%M")))
    handle = ra.handle_for(ident)
    if handle:
        line = "Welcome {}  {}".format(ra.link(handle, "register"), now)
        try:
            conn = bbs.connect()
            mail, new, files = bbs.mail_unread(conn, ident), bbs.unread_total(conn, ident), bbs.new_files(conn, ident)
        except Exception:
            ra.log_error("index counts")
            mail = new = files = 0
        notes = []
        if mail:
            notes.append(ra.link("{} new mail".format(mail), "mail"))
        if new:
            notes.append(ra.link("{} new thread{}".format(new, "" if new == 1 else "s"), "msg"))
        if files:
            notes.append(ra.link("{} new file{}".format(files, "" if files == 1 else "s"), "files"))
        return line + ("\n" + "  ".join(notes) if notes else "")
    if ident:
        return "Welcome! {}\n{} to pick a handle".format(now, ra.link("Register", "register"))
    return "Welcome, guest. {}\n{} {}".format(now, ra.dim("Identify to post and register."), ra.link("How?", "register"))


def local_edition():
    """Optional artwork and public bulletins supplied by the local publisher."""
    mirror = ra.load_json(ra.data_path("gopher.json"), {})
    edition = mirror.get("gateway") if isinstance(mirror, dict) else None
    return edition if isinstance(edition, dict) else {}


def holidays(edition, now=None):
    """Today's holidays from the local edition: a name and one line about it each."""
    try:
        book = edition["holidays"]
        now = (now or ra.utc_now()).astimezone(ZoneInfo(book["timezone"]))
        today = book["calendar"].get("{0.year}-{0.month}-{0.day}".format(now), [])
        out = []
        for name in today[:4]:
            title, about = book["days"][name]
            about = about.replace("{year}", str(now.year)).replace("{next}", str(now.year + 1))
            out += ["`!{}`!".format(ra.esc(title[:60])), ra.esc(about[:100])]
        return out
    except (KeyError, TypeError, ValueError, AttributeError, OSError):  # No holidays here, or no time zones
        return []


def bulletin(articles, slug):
    """Read only in-memory public content, with short pages for slow links."""
    story = articles.get(slug)
    if not isinstance(story, dict):
        return "Bulletin unavailable.\n" + ra.nav()
    text = str(story.get("body", ""))
    start = max(0, min(len(text), ra.int_var("offset", 0)))
    end = start + 1600
    if end < len(text):
        split = text.rfind(" ", start + 800, end)
        if split >= 0:
            end = split + 1
    out = [ra.heading("Community bulletin"), ra.esc(story["title"]), ra.esc(story["date"]), ""]
    out.extend(ra.paragraphs(text[start:end]))
    links = []
    if start:
        links.append(ra.link("Beginning", "index", story=slug))
    if end < len(text):
        links.append(ra.link("Continue", "index", story=slug, offset=end))
    out.append(ra.nav(*links))
    return "\n".join(out)


def render():
    ident = ra.identity()
    edition = local_edition()
    stories = edition.get("articles", {})
    if not isinstance(stories, dict):
        stories = {}
    if ra.var("story"):
        return bulletin(stories, ra.var("story"))
    logo = LOGO.strip("\n")
    art = edition.get("art")
    if isinstance(art, str) and 1 <= len(art.splitlines()) <= 10 and all(
            len(line) <= 32 and line.isascii() and line.isprintable() for line in art.split("\n")):
        logo = art + "\n\n   MaineLAN Gateway"
    out = [
        "`a`F{}".format(ra.C_HEAD),
        ra.literal(logo),
        "`f",
        "`a",
        "",
        welcome(ident),
        *holidays(edition),
        ra.divider(),
    ]

    greeting = edition.get("welcome")
    if isinstance(greeting, str) and greeting:
        out.insert(4, ra.esc(greeting[:60]))

    if stories:
        out.append(ra.heading("Community bulletin", 2))
        for slug, story in list(stories.items())[:3]:
            out.append(ra.link(story["title"][:60], "index", story=slug))

    for category, apps in ra.load_apps().get("categories", {}).items():
        out.append("")
        out.append(ra.heading(category, 2))
        for app in apps:
            name, description = app["name"], app["description"]
            if app.get("page") == "register" and ra.handle_for(ident):
                name, description = "PROFILE", "Your profile"
            pad = " " * max(1, 9 - len(name))
            if app.get("page"):
                out.append("{}{}{}".format(ra.link(name, app["page"], **app.get("vars", {})), pad, ra.esc(description)))
            else:
                out.append(ra.dim("{}{}{}".format(name, pad, description)))

    if ra.is_sysop(ident):
        out += ["", "<", ra.divider(), ra.link("Sysop tools", "sysop")]
    return "\n".join(out)


if __name__ == "__main__":
    ra.run(render)
