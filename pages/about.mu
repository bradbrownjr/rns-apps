#!/usr/bin/env python3
"""
About this node.

Version: 1.9
Author: Brad Brown Jr (KC1JMH)
"""

import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import rnsapps as ra  # noqa: E402

VERSION = "1.9"

# 21 columns, so it fits a phone. Above the text, since NomadNet wraps to the window.
LAKEHOUSE = r"""
     /\
    /  \
   /____\  _
    /  \__|_|__
   /___/       \
  /___/_________\
    || |[] _ []|
    || |__|_|__|
  ~~~~   ~~~~~   ~~~~
     ~~~~~   ~~~~~
"""


def network_summary():
    """Label for the STATS link, with the neighbor count while it is fresh."""
    gateway = ra.load_json(ra.data_path("stats.json"), {}).get("gateway")
    if not gateway or time.time() - gateway["updated"] > 900:
        return "Interfaces and stats"
    count = sum(i["neighbors"] for i in gateway["interfaces"])
    return "{} neighbor{}, more stats".format(count, "" if count == 1 else "s")


def render():
    cfg = ra.config()
    ident = ra.identity()
    out = [
        ra.heading("About {}".format(cfg["node_name"])),
        ra.literal(LAKEHOUSE.strip("\n")),
        "",
        "MaineLAN Gateway connects people to Reticulum and to information from other networks and services.",
        "",
        "We run a Reticulum gateway and a propagation node for the community. The gateway connects Reticulum users, and the propagation node stores messages for later delivery.",
        "",
        "Our apps provide message boards, mail, weather, radio tools, and access to services including the web, Gopher, and Wikipedia.",
        "",
        "To share our connections, add a TCP client interface to your Reticulum setup with host gateway.mainelan.net and port 4242.",
        "",
        ra.heading("Features", 2),
        "* Some information is cached and remains available when the internet is down.",
        "* Identify to this node and pick a handle. Your name, callsign, and location are optional.",
        "* Pages are kept small for LoRa, packet, and other low-bandwidth links.",
        "",
        ra.heading("Node", 2),
        "{} {}".format(ra.dim("Version:"), ra.VERSION),
        "{} {}".format(ra.dim("Uptime:"), ra.node_uptime()),
        "{} {}".format(ra.dim("Registered users:"), len(ra.users())),
        "{} {}".format(ra.dim("You:"), ra.display_name(ident)),
        "{} {}".format(ra.dim("Network:"), ra.link(network_summary(), "stats")),
        "",
        ra.heading("Source", 2),
        # No scheme: the full https:// URL is 39 columns and breaks mid-word
        # inside a section on a phone. This is 31.
        "github.com/bradbrownjr/rns-apps",
        "github.com/bradbrownjr/bpq-apps",
        "",
        ra.heading("Operator", 2),
        "Brad Brown Jr, KC1JMH",
        "Wireless Society of Southern Maine",
        "Emergency Communications Team",
    ]
    # 32 hex digits, on its own line so it is easy to copy.
    address = str(cfg.get("sysop_lxmf", ""))
    if re.fullmatch("[0-9a-f]{32}", address):
        out += ["", "Message me over LXMF at", address]
    return "\n".join(out + [ra.nav()])


if __name__ == "__main__":
    ra.run(render)
