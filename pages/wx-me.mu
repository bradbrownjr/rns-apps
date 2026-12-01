#!/usr/bin/env python3
"""
Maine / New Hampshire text products from the NWS (port of bpq-apps
wx-me.py).

Each product shows the issue time printed in the product itself, and a
warning when it is older than the product's normal update interval (the
"Updated" line only says when this node fetched it).

Version: 1.1
Author: Brad Brown Jr (KC1JMH)
"""

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import nwstext  # noqa: E402
import rnsapps as ra  # noqa: E402

VERSION = "1.1"
TTL = 30 * 60
BASE = "https://tgftp.nws.noaa.gov/data/"

# (key, title, path, hours after which the product counts as old)
PRODUCTS = [
    ("summary", "Maine/New Hampshire Weather Summary", "raw/aw/awus81.kgyx.rws.gyx.txt", 36),
    ("roundup", "Maine/New Hampshire Weather Roundup", "raw/as/asus41.kgyx.rwr.gyx.txt", 12),
    ("west", "Western Maine/New Hampshire Forecast", "raw/fp/fpus61.kgyx.sft.gyx.txt", 24),
    ("north", "Northern and Eastern Maine Forecast", "raw/fp/fpus61.kcar.sft.car.txt", 24),
    ("portland", "Portland ME Daily Climate Summary", "raw/cd/cdus41.kgyx.cli.pwm.txt", 36),
    ("concord", "Concord NH Daily Climate Summary", "raw/cd/cdus41.kgyx.cli.con.txt", 36),
]


def menu():
    out = [ra.heading("WX-ME - Maine/NH Weather"),
           "Text products from the National Weather Service in Gray and Caribou, ME.", ""]
    for key, name, _, _ in PRODUCTS:
        out.append(ra.link(name, "wx-me", r=key))
    return "\n".join(out + ["", ra.dim("Source: tgftp.nws.noaa.gov"), ra.nav()])


def issue_lines(data, max_hours):
    """Lines showing the product's own issue time and an age warning."""
    issued, line = nwstext.parse_issued(data)
    if issued is None:
        return [ra.color("Issue time not found in this product; it may be old.", ra.C_WARN)]
    out = [ra.dim("Issued by NWS: {} ({})".format(ra.esc(line), ra.age_text(issued)))]
    if time.time() - issued > max_hours * 3600:
        out.append(ra.color("OLD: this product was issued {} and is normally updated more often "
                            "than every {} h.".format(ra.age_text(issued), max_hours), ra.C_WARN))
    return out


def render():
    product = next((p for p in PRODUCTS if p[0] == ra.var("r")), None)
    if not product:
        return menu()
    key, name, path, max_hours = product
    data, ts, stale = ra.cached("wxme_" + key, TTL,
                                lambda: ra.http_get(BASE + path).decode("utf-8", "replace"))
    out = [ra.heading(name)]
    if data is not None:
        out += issue_lines(data, max_hours)
    out += [ra.freshness(ts, stale), ""]
    if data is not None:
        out.append(ra.literal(data))
    return "\n".join(out + [ra.nav(("WX-ME menu", "wx-me"))])


if __name__ == "__main__":
    ra.run(render)
