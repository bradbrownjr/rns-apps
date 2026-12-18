#!/usr/bin/env python3
"""
Print this node's NomadNet address (the hash visitors open), its identity,
and the LXMF address that receives uploads and sends notices.

    docker exec rns-apps python3 /opt/rns-apps/tools/node_info.py [nomadnet dir] [lxmf dir]

The LXMF address belongs to tools/lxmf_sender.py, which uses its own
identity in /data/lxmf/identity, not the NomadNet node identity.

Version: 1.1
Author: Brad Brown Jr (KC1JMH)
"""

import os
import sys

import RNS
from RNS.vendor.configobj import ConfigObj

VERSION = "1.1"
NOMAD_DIR = sys.argv[1] if len(sys.argv) > 1 else "/data/nomadnet"
LXMF_DIR = sys.argv[2] if len(sys.argv) > 2 else os.environ.get("LXMF_DIR", "/data/lxmf")

identity = RNS.Identity.from_file(NOMAD_DIR + "/storage/identity")
if identity is None:
    sys.exit("No identity in {}/storage yet - has the node started?".format(NOMAD_DIR))
node = ConfigObj(NOMAD_DIR + "/config").get("node", {})

print("Node name:     {}".format(node.get("node_name", "?")))
print("Node address:  {}".format(RNS.Destination.hash(identity, "nomadnetwork", "node").hex()))
print("Identity:      {}".format(identity.hash.hex()))
lxmf_id_path = os.path.join(LXMF_DIR, "identity")
lxmf_identity = RNS.Identity.from_file(lxmf_id_path) if os.path.exists(lxmf_id_path) else None
if lxmf_identity is None:
    print("LXMF address:  none yet ({} missing - has lxmf_sender started?)".format(lxmf_id_path))
else:
    print("LXMF address:  {} (uploads and notices)".format(RNS.Destination.hash(lxmf_identity, "lxmf", "delivery").hex()))
