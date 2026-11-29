#!/usr/bin/env python3
"""
rns-apps home page: categorized app menu (port of bpq-apps apps.py).

Version: 1.10
Author: Brad Brown Jr (KC1JMH)
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import bbs  # noqa: E402
import rnsapps as ra  # noqa: E402

VERSION = "1.10"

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


def render():
    ident = ra.identity()
    out = [
        "`a`F{}".format(ra.C_HEAD),
        ra.literal(LOGO.strip("\n")),
        "`f",
        "`a",
        "",
        welcome(ident),
        ra.divider(),
    ]

    for category, apps in ra.load_apps().get("categories", {}).items():
        out.append("")
        out.append(ra.heading(category, 2))
        for app in apps:
            name, description = app["name"], app["description"]
            if app.get("page") == "register" and ra.handle_for(ident):
                name, description = "PROFILE", "Your profile"
            pad = " " * max(1, 9 - len(name))
            if app.get("page"):
                out.append("{}{}{}".format(ra.link(name, app["page"]), pad, ra.esc(description)))
            else:
                out.append(ra.dim("{}{}{}".format(name, pad, description)))

    if ra.is_sysop(ident):
        out += ["", "<", ra.divider(), ra.link("Sysop tools", "sysop")]
    return "\n".join(out)


if __name__ == "__main__":
    ra.run(render)
