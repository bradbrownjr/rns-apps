#!/usr/bin/env python3
"""
LXMF daemon: delivers queued form submissions and receives file uploads.

The FORMS page writes each finished form to /data/apps/forms_outbox/*.json.
This daemon (started by the container entrypoint) attaches to the node's
shared Reticulum instance, and sends each submission as an LXMF message to
every destination in config.json "forms_deliver_to" (LXMF delivery hashes,
e.g. a Sideband address). Delivery state is written back into the JSON
file; undelivered messages are retried for 48 hours.

Uploads: a visitor attaches a file to an LXMF message and sends it to this
node's LXMF address (written to /data/apps/lxmf_address.txt for the Files
page). The sender must be a registered, unmuted handle and the message
signature must verify. Files over the size/quota limits are refused,
executables and archives are scanned with ClamAV, and what passes waits in
the pending queue for sysop approval. Config keys (config.json):
upload_max_bytes (2 MB), upload_daily_bytes (10 MB), upload_pending_max (50),
clamd_host, clamd_port, clamd_scan (executables|all|off).

Node announces: NomadNet node announces heard by the shared instance are
recorded in bbs.db (node_seen) for the NODES directory's "last heard" and
"recently heard" views. Writes are batched once a minute; entries not heard
for 30 days are pruned.

Stats: tools/gateway_stats.py refreshes the STATS page's numbers every 5
minutes, in its own thread.

Version: 1.7
Author: Brad Brown Jr (KC1JMH)
"""

import glob
import json
import os
import re
import socket
import subprocess
import sys
import time

RNS_DIR = os.environ.get("RNS_DIR", "/data/reticulum")
LXMF_DIR = os.environ.get("LXMF_DIR", "/data/lxmf")
APPS_DIR = os.environ.get("APPS_DIR", "/data/apps")
INSTANCE = os.environ.get("RNS_INSTANCE", "rns-apps")
POLL = 10
GIVE_UP = 48 * 3600
RETRY = 300


def log(msg):
    print("[lxmf-sender] " + msg, flush=True)


def instance_up():
    """True once nomadnet's shared Reticulum instance accepts connections."""
    for family, addr in ((socket.AF_UNIX, "\0rns/" + INSTANCE), (socket.AF_INET, ("127.0.0.1", 37428))):
        s = socket.socket(family, socket.SOCK_STREAM)
        s.settimeout(2)
        try:
            s.connect(addr)
            return True
        except OSError:
            pass
        finally:
            s.close()
    return False


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def save(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))


def handle_upload(message, router, source, RNS, LXMF):
    """LXMF delivery callback: validate an uploaded file and queue it."""
    import hashlib
    import secrets

    import bbs
    import clam
    import rnsapps as ra

    cfg = ra.config()
    sender = RNS.Identity.recall(message.source_hash)

    def reply(text):
        if sender is None:
            return
        dest = RNS.Destination(sender, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        router.handle_outbound(LXMF.LXMessage(dest, source, text, title="Upload",
                                              desired_method=LXMF.LXMessage.DIRECT))

    if sender is None or not message.signature_validated:
        log("upload from unverifiable sender {}".format(RNS.prettyhexrep(message.source_hash)))
        return reply("Could not verify your identity. Try again after your client announces.") if sender else None
    address = message.source_hash.hex()
    text = message.content_as_string() if message.content else ""
    ident = ra.canonical(sender.hash.hex())
    linked_now = False
    if ident not in ra.users():
        ident = ra.ident_for_lxmf(address) or ""
    if not ident:
        found = ra.ident_for_text(text)
        if found:
            ident, linked_now = found, True
    if not ident:
        return reply("I don't know this messenger address. Log in to the BBS, open Files, and include "
                     "your handle and the link code shown there in your message. You only need the code the first time.")
    if address not in ra.users().get(ident, {}).get("lxmf", []):
        ra.bind_lxmf(ident, address)
        linked_now = True
    files = (message.fields or {}).get(LXMF.FIELD_FILE_ATTACHMENTS) or []
    if not files:
        return reply("No file attached. Attach a file and put a description in the message text.")
    conn = bbs.connect()
    ok, why = bbs.can_write(conn, ident)
    if not ok:
        return reply("Upload refused: {}".format(why))
    max_bytes = int(cfg.get("upload_max_bytes", 2 * 1024 * 1024))
    daily = int(cfg.get("upload_daily_bytes", 10 * 1024 * 1024))
    pending_max = int(cfg.get("upload_pending_max", 50))
    note = re.sub(re.escape(ra.link_code(ident)).replace("\\-", "-?"), "", text, flags=re.I).strip()[:300]
    note = "{}: {}".format(ra.display_name(ident), note) if note else ra.display_name(ident)
    results = []
    for entry in files[:3]:
        try:
            orig, data = str(entry[0]), bytes(entry[1])
        except (TypeError, IndexError, ValueError):
            continue
        if not data or len(data) > max_bytes:
            results.append("{}: refused, limit is {} KB.".format(bbs.safe_filename(orig), max_bytes // 1024))
            continue
        used = conn.execute("SELECT COALESCE(SUM(size),0) FROM uploads WHERE sender=? AND created>? AND status!='rejected'",
                            (ident, bbs.now() - 86400)).fetchone()[0]
        if used + len(data) > daily:
            results.append("{}: refused, daily upload quota reached.".format(bbs.safe_filename(orig)))
            continue
        if conn.execute("SELECT COUNT(*) FROM uploads WHERE status='pending'").fetchone()[0] >= pending_max:
            results.append("{}: refused, the approval queue is full. Try later.".format(bbs.safe_filename(orig)))
            continue
        stored = "{}-{}".format(secrets.token_hex(6), bbs.safe_filename(orig))
        path = os.path.join(bbs.files_dir("pending"), stored)
        with open(path, "wb") as f:
            f.write(data)
        scan = ""
        mode = cfg.get("clamd_scan", "executables")
        if clam.needs_scan(path, mode):
            state, sig = clam.scan(path, cfg.get("clamd_host", "172.17.0.1"), int(cfg.get("clamd_port", 3310)))
            if state == "infected":
                os.remove(path)
                log("upload from {} rejected: {}".format(ident[:12], sig))
                results.append("{}: rejected, the virus scan flagged it.".format(bbs.safe_filename(orig)))
                continue
            if state == "error":
                os.remove(path)
                log("clamd: " + sig)
                results.append("{}: the virus scanner is unavailable, try again later.".format(bbs.safe_filename(orig)))
                continue
            scan = "clean"
        with bbs.tx(conn):
            conn.execute("INSERT INTO uploads (fname, orig_name, size, sha256, sender, note, created, status, scan) "
                         "VALUES (?,?,?,?,?,?,?,'pending',?)",
                         (stored, bbs.safe_filename(orig), len(data), hashlib.sha256(data).hexdigest(), ident, note, bbs.now(), scan))
        log("queued upload {} from {}".format(stored, ident[:12]))
        results.append("{}: received, waiting for sysop approval.".format(bbs.safe_filename(orig)))
    if linked_now:
        results.insert(0, "This messenger address is now linked to your handle; you won't need the code again.")
    reply("\n".join(results) or "Nothing usable in that message.")


def maybe_backup(cfg):
    """Daily backup, run as a child process so a big copy never stalls LXMF."""
    global backup_proc
    if backup_proc is not None and backup_proc.poll() is None:
        return
    try:
        sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
        import backup
        if backup.due(cfg.get("backup_dir", "/data/backups")):
            log("starting daily backup")
            backup_proc = subprocess.Popen([sys.executable, os.path.join(os.path.dirname(os.path.realpath(__file__)), "backup.py")])
    except Exception as e:  # never let a backup problem take down the daemon
        log("backup check failed: {}".format(e))


backup_proc = None


def send_notices(router, source, RNS, LXMF, inflight):
    """Deliver queued lxmf_notify/*.json notices (upload approved/rejected)."""
    for path in sorted(glob.glob(os.path.join(APPS_DIR, "lxmf_notify", "*.json"))):
        if time.time() - os.path.getctime(path) > GIVE_UP:
            os.remove(path)
            inflight.pop(path, None)
            continue
        if path in inflight:
            msg, started = inflight[path]
            if msg.state == LXMF.LXMessage.DELIVERED:
                os.remove(path)
                inflight.pop(path)
            elif msg.state == LXMF.LXMessage.FAILED or time.time() - started > RETRY:
                inflight.pop(path)
            continue
        rec = load(path)
        if not rec:
            continue
        try:
            recipient_identity = RNS.Identity.recall(bytes.fromhex(rec["identity"]), from_identity_hash=True)
        except (ValueError, KeyError):
            os.remove(path)
            continue
        if recipient_identity is None:
            continue
        recipient = RNS.Destination(recipient_identity, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        msg = LXMF.LXMessage(recipient, source, rec["body"], title=rec["title"], desired_method=LXMF.LXMessage.DIRECT)
        router.handle_outbound(msg)
        inflight[path] = (msg, time.time())
        log("notice sent: {}".format(rec["title"]))


class NodeAnnounces:
    """Collects nomadnetwork.node announces; flush() writes them to bbs.db."""
    aspect_filter = "nomadnetwork.node"
    FLUSH = 60
    KEEP = 30 * 86400

    def __init__(self):
        self.pending = {}
        self.flushed = 0
        self.pruned = 0

    def received_announce(self, destination_hash, announced_identity, app_data):
        name = ""
        if app_data:
            try:
                name = app_data.decode("utf-8", "replace")
            except Exception:
                name = ""
        name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()[:60]
        self.pending[destination_hash.hex()] = (name, int(time.time()))

    def flush(self):
        if time.time() - self.flushed < self.FLUSH:
            return
        self.flushed = time.time()
        batch, self.pending = self.pending, {}
        prune = time.time() - self.pruned > 86400
        if not batch and not prune:
            return
        import bbs
        try:
            conn = bbs.connect()
            with bbs.tx(conn):
                for h, (name, ts) in batch.items():
                    conn.execute(
                        "INSERT INTO node_seen (hash, name, first_seen, last_seen) VALUES (?,?,?,?) "
                        "ON CONFLICT(hash) DO UPDATE SET last_seen=excluded.last_seen, "
                        "name=CASE WHEN excluded.name<>'' THEN excluded.name ELSE node_seen.name END",
                        (h, name, ts, ts))
                if prune:
                    conn.execute("DELETE FROM node_seen WHERE last_seen < ?", (int(time.time() - self.KEEP),))
                    self.pruned = time.time()
            conn.close()
        except Exception as e:
            log("node_seen write failed: {}".format(e))


def main():
    while not instance_up():
        time.sleep(5)
    import LXMF
    import RNS

    RNS.Reticulum(configdir=RNS_DIR, loglevel=RNS.LOG_ERROR)
    nodes = NodeAnnounces()
    RNS.Transport.register_announce_handler(nodes)
    sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
    import gateway_stats
    stats = gateway_stats.Collector(RNS, log)
    os.makedirs(LXMF_DIR, exist_ok=True)
    id_path = os.path.join(LXMF_DIR, "identity")
    if os.path.exists(id_path):
        identity = RNS.Identity.from_file(id_path)
    else:
        identity = RNS.Identity()
        identity.to_file(id_path)
    router = LXMF.LXMRouter(identity=identity, storagepath=LXMF_DIR)
    source = router.register_delivery_identity(identity, display_name=((load(os.path.join(APPS_DIR, "config.json")) or {}).get("node_name") or "rns-apps") + " files")
    log("up, sending as {}".format(RNS.prettyhexrep(source.hash)))
    router.register_delivery_callback(lambda m: handle_upload(m, router, source, RNS, LXMF))
    with open(os.path.join(APPS_DIR, "lxmf_address.txt"), "w") as f:
        f.write(source.hash.hex() + "\n")
    announced = 0
    notices = {}  # path -> (message, started)

    inflight = {}  # (file, dest) -> (message, started)

    def finish(path, dest, ok):
        rec = load(path)
        if rec is None:
            return
        if ok and dest not in rec.setdefault("delivered", []):
            rec["delivered"].append(dest)
            log("delivered {} to {}".format(rec.get("id"), dest))
        save(path, rec)
        inflight.pop((path, dest), None)

    while True:
        if time.time() - announced > 6 * 3600:
            router.announce(source.hash)
            announced = time.time()
        cfg = load(os.path.join(APPS_DIR, "config.json")) or {}
        send_notices(router, source, RNS, LXMF, notices)
        maybe_backup(cfg)
        nodes.flush()
        stats.tick()
        for path in sorted(glob.glob(os.path.join(APPS_DIR, "forms_outbox", "*.json"))):
            rec = load(path)
            if not rec:
                continue
            created = os.path.getctime(path)
            if time.time() - created > GIVE_UP:
                continue
            for dest in rec.get("deliver_to", []):
                if dest in rec.get("delivered", []):
                    continue
                key = (path, dest)
                if key in inflight:
                    msg, started = inflight[key]
                    if msg.state == LXMF.LXMessage.DELIVERED:
                        finish(path, dest, True)
                    elif msg.state == LXMF.LXMessage.FAILED or time.time() - started > RETRY:
                        inflight.pop(key, None)
                    continue
                try:
                    dest_hash = bytes.fromhex(dest)
                except ValueError:
                    continue
                recipient_identity = RNS.Identity.recall(dest_hash)
                if recipient_identity is None:
                    RNS.Transport.request_path(dest_hash)
                    continue
                recipient = RNS.Destination(recipient_identity, RNS.Destination.OUT,
                                            RNS.Destination.SINGLE, "lxmf", "delivery")
                msg = LXMF.LXMessage(recipient, source, rec["body"], title=rec["subject"],
                                     desired_method=LXMF.LXMessage.DIRECT)
                msg.register_delivery_callback(lambda m, p=path, d=dest: finish(p, d, True))
                router.handle_outbound(msg)
                inflight[key] = (msg, time.time())
                rec["attempts"] = rec.get("attempts", 0) + 1
                save(path, rec)
                log("sending {} to {} (attempt {})".format(rec.get("id"), dest, rec["attempts"]))
        time.sleep(POLL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
