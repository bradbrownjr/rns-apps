#!/usr/bin/env python3
"""
STATS: gateway interfaces, neighbors and announces.

Reads stats.json, which tools/gateway_stats.py refreshes every 5 minutes, so
the page never waits on the gateway.

Version: 1.0
Author: Brad Brown Jr (KC1JMH)
"""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import bbs  # noqa: E402
import rnsapps as ra  # noqa: E402

VERSION = "1.0"
STALE = 900  # three missed collections


def interface_lines(i, stale):
    """Two short lines per interface (phone screens fit about 36 columns)."""
    if stale:
        state = ra.dim("unknown")
    else:
        state = ra.color("up", ra.C_OK) if i["up"] else ra.color("down", ra.C_WARN)
    info = []
    if i["group"] == "clients":
        info.append("{} connected".format(i["neighbors"]))
    elif i["group"] == "peers":
        info.append("{} neighbor{}".format(i["neighbors"], "" if i["neighbors"] == 1 else "s"))
    rate = i["announces_per_min"]
    # The gateway reports 0 until it has enough samples, so 0 is left out.
    if rate:
        info.append("{} announces/min".format("{:.0f}".format(rate) if rate >= 1 else "under 1"))
    lines = ["{}  {}".format(ra.esc(i["name"]), state)]
    if info and not stale:
        lines.append("  " + ra.dim(", ".join(info)))
    return lines


def nodes_heard(seconds):
    return bbs.connect().execute("SELECT COUNT(*) FROM node_seen WHERE last_seen >= ?",
                                 (bbs.now() - seconds,)).fetchone()[0]


def render():
    data = ra.load_json(ra.data_path("stats.json"), {})
    gateway, node = data.get("gateway"), data.get("node")
    stale = bool(gateway) and time.time() - gateway["updated"] > STALE
    out = [ra.heading("{} stats".format(ra.config()["node_name"]))]
    if gateway and not stale:
        out.append("{} {}".format(ra.dim("Neighbors:"), sum(i["neighbors"] for i in gateway["interfaces"])))
    if node:
        out.append("{} {:,}".format(ra.dim("Announces received:"), node["announces"]))
    out.append("{} {}".format(ra.dim("Nodes heard, 24h:"),
                              ra.link("{:,}".format(nodes_heard(86400)), "nodes", v="heard")))
    out.append("{} {}".format(ra.dim("Uptime:"), ra.node_uptime()))
    if gateway:
        out += ["", ra.heading("Interfaces", 2)]
        for i in gateway["interfaces"]:
            out += interface_lines(i, stale)
        out.append("")
        if stale:
            out.append(ra.color("The gateway last answered {}.".format(ra.age_text(gateway["updated"])), ra.C_WARN))
        else:
            out.append(ra.dim("Updated {}.".format(ra.age_text(gateway["updated"]))))
    notes = ["Announces are counted since this node started."]
    if gateway:
        notes.insert(0, "Neighbors are Reticulum systems connected directly to the gateway.")
    out += ["", ra.dim(" ".join(notes))]
    return "\n".join(out + [ra.nav(("About", "about"))])


if __name__ == "__main__":
    ra.run(render)
