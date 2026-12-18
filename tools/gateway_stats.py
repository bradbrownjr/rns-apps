#!/usr/bin/env python3
"""
Collect the numbers shown on the STATS page into /data/apps/stats.json.

Two sources:
  - This node's shared Reticulum instance: announces received since it
    started (the arxc counter on its uplink).
  - The upstream gateway, when config.json has "gateway_transport_id" (the
    transport identity hash that rnstatus prints on the gateway). It is asked
    over Reticulum with the same remote management request rnstatus -R makes
    (RNS/Utilities/rnstatus.py get_remote_status). The gateway must have
    enable_remote_management = Yes and list this tool's identity in
    remote_management_allowed.

Raw gateway status includes the IP addresses of connected clients, so only
interface names, up/down, counts and announce rates are ever written.

tools/lxmf_sender.py runs this every 5 minutes. By hand:
  python3 /opt/rns-apps/tools/gateway_stats.py --identity   # hash to allow
  python3 /opt/rns-apps/tools/gateway_stats.py              # collect once

Version: 1.0
Author: Brad Brown Jr (KC1JMH)
"""

import argparse
import os
import re
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import rnsapps as ra  # noqa: E402

RNS_DIR = os.environ.get("RNS_DIR", "/data/reticulum")
# Outside /data/apps, so backups do not carry the key.
IDENTITY_PATH = os.environ.get("STATS_IDENTITY", "/data/gateway-stats/identity")
INTERVAL = 300
RETRY = 60  # after a failure; RNS opens its status socket a moment after the one we wait for
TIMEOUT = 30


class StatsError(Exception):
    pass


# -------------------------------------------------------------- filtering ---

def own_address():
    """This container's address, to leave its own link out of the neighbors."""
    try:
        return socket.gethostbyname(socket.gethostname())
    except OSError:
        return None


def summarize(stats, own_ip=None):
    """Public view of a get_interface_stats() dict. Builds new dicts from a
    fixed list of keys, so nothing else in the status can reach the page."""
    own_links = {}
    for i in stats["interfaces"]:
        parent = i.get("parent_interface_name")
        if parent and own_ip and "/{}:".format(own_ip) in str(i.get("name")):
            own_links[parent] = own_links.get(parent, 0) + 1
    out = []
    for i in stats["interfaces"]:
        kind = str(i.get("type") or "")
        # Local* are programs on the gateway itself. Interfaces with a parent
        # are single clients or peers, named by their address.
        if kind.startswith("Local") or i.get("parent_interface_name"):
            continue
        up = bool(i.get("status"))
        if i.get("clients") is not None:
            group, count = "clients", max(i["clients"] - own_links.get(i.get("name"), 0), 0)
        elif i.get("peers") is not None:
            group, count = "peers", i["peers"]
        else:
            group, count = "link", 1 if up else 0
        name = "Local network" if kind == "AutoInterface" else str(i.get("short_name") or "Interface")
        out.append({
            "name": name[:40],
            "group": group,
            "up": up,
            "neighbors": int(count),
            "announces_per_min": round(float(i.get("incoming_announce_frequency") or 0) * 60, 1),
        })
    return out


def announces_received(stats):
    """Announces heard from the network, leaving out local programs."""
    return sum(int(i.get("arxc") or 0) for i in stats["interfaces"]
               if not str(i.get("type") or "").startswith("Local") and not i.get("parent_interface_name"))


# ------------------------------------------------------------- collecting ---

def load_identity(RNS):
    if os.path.exists(IDENTITY_PATH):
        identity = RNS.Identity.from_file(IDENTITY_PATH)
        if identity is None:
            raise StatsError("cannot read " + IDENTITY_PATH)
        return identity
    os.makedirs(os.path.dirname(IDENTITY_PATH), mode=0o700, exist_ok=True)
    identity = RNS.Identity()
    old = os.umask(0o077)
    try:
        identity.to_file(IDENTITY_PATH)
    finally:
        os.umask(old)
    return identity


def query_gateway(RNS, transport_id, identity, timeout=TIMEOUT):
    """The gateway's get_interface_stats() dict, or StatsError."""
    if not re.fullmatch(r"[0-9a-f]{32}", transport_id):
        raise StatsError("gateway_transport_id must be 32 hex characters")
    deadline = time.time() + timeout
    dest_hash = RNS.Destination.hash_from_name_and_identity("rnstransport.remote.management",
                                                            bytes.fromhex(transport_id))
    if not RNS.Transport.has_path(dest_hash):
        RNS.Transport.request_path(dest_hash)
        while not RNS.Transport.has_path(dest_hash):
            if time.time() > deadline:
                raise StatsError("no path to the gateway's management address")
            time.sleep(0.2)
    remote = RNS.Identity.recall(dest_hash)
    if remote is None:
        raise StatsError("gateway identity not known yet")
    dest = RNS.Destination(remote, RNS.Destination.OUT, RNS.Destination.SINGLE,
                           "rnstransport", "remote", "management")
    done, result = threading.Event(), []

    def answered(receipt):
        result.append(receipt.response)
        done.set()

    def established(link):
        link.identify(identity)
        link.request("/status", data=[False], response_callback=answered,
                     failed_callback=lambda receipt: done.set())

    link = RNS.Link(dest)
    link.set_link_established_callback(established)
    link.set_link_closed_callback(lambda closed: done.set())
    try:
        done.wait(max(deadline - time.time(), 1))
    finally:
        link.teardown()
    if not result or not isinstance(result[0], list) or not result[0]:
        raise StatsError("gateway did not answer (is this identity allowed?)")
    return result[0][0]


def collect(RNS):
    """Update stats.json. Each half keeps its last values if it fails."""
    path = ra.data_path("stats.json")
    data = ra.load_json(path, {})
    error = None
    local = RNS.Reticulum.get_instance().get_interface_stats()
    data["node"] = {"updated": int(time.time()), "announces": announces_received(local)}
    transport_id = str(ra.config().get("gateway_transport_id") or "").strip().lower()
    if transport_id:
        try:
            stats = query_gateway(RNS, transport_id, load_identity(RNS))
            data["gateway"] = {"updated": int(time.time()), "interfaces": summarize(stats, own_address())}
        except StatsError as e:
            error = str(e)
    else:
        data.pop("gateway", None)
    ra.save_json(path, data)
    return data, error


class Collector:
    """Runs collect() in the background so a slow gateway never holds up
    form delivery or uploads. Logs only when the outcome changes."""

    def __init__(self, RNS, log):
        self.RNS, self.log = RNS, log
        self.started, self.thread, self.last = 0, None, None

    def tick(self):
        if time.time() - self.started < INTERVAL or (self.thread and self.thread.is_alive()):
            return
        self.started = time.time()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        try:
            outcome = collect(self.RNS)[1] or "ok"
        except Exception as e:
            outcome = "{}: {}".format(type(e).__name__, e)
        if outcome != self.last:
            self.log("gateway stats: " + outcome)
            self.last = outcome
        if outcome != "ok":
            self.started = time.time() - INTERVAL + RETRY


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--identity", action="store_true", help="print the identity hash the gateway must allow")
    args = ap.parse_args()
    import RNS
    if args.identity:
        print(load_identity(RNS).hash.hex())
        return
    RNS.Reticulum(configdir=RNS_DIR, loglevel=RNS.LOG_ERROR)
    data, error = collect(RNS)
    print(ra.json.dumps(data, indent=2))
    if error:
        sys.exit("gateway: " + error)


if __name__ == "__main__":
    main()
