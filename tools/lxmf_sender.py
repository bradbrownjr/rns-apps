#!/usr/bin/env python3
"""
LXMF daemon: delivers queued form submissions and receives file uploads.

The FORMS page writes each finished form to /data/apps/forms_outbox/*.json.
This daemon (started by the container entrypoint) attaches to the node's
shared Reticulum instance, and sends each submission as an LXMF message to
every destination in config.json "forms_deliver_to" (LXMF delivery hashes,
e.g. a Sideband address). Delivery state is written back into the JSON
file by the main loop only (one writer); undelivered messages are retried
for 48 hours from the record's own "created" time. Path requests for
unknown destinations back off from 30 seconds to an hour.

Uploads: a visitor attaches a file to an LXMF message and sends it to this
node's LXMF address (written to /data/apps/lxmf_address.txt for the Files
page). The sender must be a registered, unmuted handle and the message
signature must verify. Files over the size/quota limits are refused,
executables and archives are scanned with ClamAV, and what passes waits in
the pending queue for sysop approval. Config keys (config.json):
upload_max_bytes (2 MB), upload_daily_bytes (10 MB), upload_pending_max (50),
clamd_host, clamd_port, clamd_scan (executables|all|off).

LXMF refuses a direct-delivery transfer larger than the router's
delivery_limit before it starts (LXMRouter.DELIVERY_LIMIT is 1000 KB in
lxmf 1.2.0). The router here is given a limit of a quarter more than
upload_max_bytes plus 64 KB, so a file a little over the limit still
arrives and gets a "refused, limit is ..." reply. Anything larger is
refused by LXMF itself; the sender then gets a reply only if their client
identified on the link, which first messages usually don't. The limit is
read at start-up, so restart the container after changing upload_max_bytes.

Node announces: NomadNet node announces heard by the shared instance are
recorded in bbs.db (node_seen) for the NODES directory's "last heard" and
"recently heard" views. Writes are batched once a minute; entries not heard
for 30 days are pruned.

Stats: tools/gateway_stats.py refreshes the STATS page's numbers every 5
minutes, in its own thread.

Version: 1.8
Author: Brad Brown Jr (KC1JMH)
"""

import calendar
import glob
import json
import os
import re
import socket
import subprocess
import sys
import tempfile
import time

VERSION = "1.8"
RNS_DIR = os.environ.get("RNS_DIR", "/data/reticulum")
LXMF_DIR = os.environ.get("LXMF_DIR", "/data/lxmf")
APPS_DIR = os.environ.get("APPS_DIR", "/data/apps")
INSTANCE = os.environ.get("RNS_INSTANCE", "rns-apps")
POLL = 10
GIVE_UP = 48 * 3600
RETRY = 300
DEFAULT_UPLOAD_MAX = 2 * 1024 * 1024
TRANSFER_OVERHEAD = 64 * 1024     # message text, fields and signature around the file

TOOLS_DIR = os.path.dirname(os.path.realpath(__file__))
for _path in (os.path.join(os.path.dirname(TOOLS_DIR), "lib"), TOOLS_DIR):
    if _path not in sys.path:
        sys.path.insert(0, _path)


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
    """Atomic write through a unique temp file in the same folder."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def record_created(rec, path):
    """Epoch a queued record was created, from its own data, never from the
    file's ctime (which every rewrite resets). Tries created_ts, then the
    ISO "created" string, then the YYYYmmddTHHMMSS file name prefix, then
    the file's mtime as a last resort."""
    ts = rec.get("created_ts") if isinstance(rec, dict) else None
    if isinstance(ts, (int, float)):
        return float(ts)
    created = rec.get("created") if isinstance(rec, dict) else None
    if isinstance(created, (int, float)):
        return float(created)
    for text, fmt in ((created, "%Y-%m-%dT%H:%M:%SZ"), (os.path.basename(path)[:15], "%Y%m%dT%H%M%S")):
        try:
            return float(calendar.timegm(time.strptime(text or "", fmt)))
        except ValueError:
            pass
    name = os.path.basename(path).split("-", 1)[0]
    if name.isdigit():
        return float(name)
    try:
        return os.path.getmtime(path)
    except OSError:
        return time.time()


class PathBackoff:
    """When to ask the network for a path to a destination we can't reach:
    first at once, then 30 s, 60 s, ... doubling up to an hour."""
    FIRST = 30
    MAX = 3600

    def __init__(self):
        self.state = {}  # dest -> (next allowed epoch, current interval)

    def due(self, dest, now=None):
        now = time.time() if now is None else now
        nxt, interval = self.state.get(dest, (0, 0))
        if now < nxt:
            return False
        interval = min(interval * 2, self.MAX) if interval else self.FIRST
        self.state[dest] = (now + interval, interval)
        return True

    def reset(self, dest):
        self.state.pop(dest, None)


def delivery_limit_kb(max_bytes):
    """LXMRouter delivery_limit (KB of 1000 bytes) for an app upload limit:
    room for a file a quarter over the limit, so it arrives and is refused
    with a reply instead of being dropped by LXMF without a word."""
    return (max_bytes + max_bytes // 4 + TRANSFER_OVERHEAD + 999) // 1000


def upload_max_bytes(cfg):
    return int(cfg.get("upload_max_bytes", DEFAULT_UPLOAD_MAX))


def strip_codes(text, codes):
    for code in codes:
        text = re.sub(re.escape(code).replace("\\-", "-?"), "", text, flags=re.I)
    return text.strip()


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
    used_code = False
    if ident not in ra.users():
        ident = ra.ident_for_lxmf(address) or ""
    if not ident:
        found = ra.ident_for_text(text)
        if found:
            ident, used_code = found, True
    if not ident:
        return reply("I don't know this messenger address. Log in to the BBS, open Files, and include "
                     "your handle and the link code shown there in your message. You only need the code the first time.")
    codes = ra.link_codes(ident)          # before bind_lxmf retires a used code
    linked_now = address not in ra.users().get(ident, {}).get("lxmf", [])
    ra.bind_lxmf(ident, address, used_code=used_code)   # also marks a known address as most recently used
    files = (message.fields or {}).get(LXMF.FIELD_FILE_ATTACHMENTS) or []
    if not files:
        return reply("No file attached. Attach a file and put a description in the message text.")
    conn = bbs.connect()
    ok, why = bbs.can_write(conn, ident)
    if not ok:
        return reply("Upload refused: {}".format(why))
    max_bytes = upload_max_bytes(cfg)
    daily = int(cfg.get("upload_daily_bytes", 10 * 1024 * 1024))
    pending_max = int(cfg.get("upload_pending_max", 50))
    note = strip_codes(text, codes)[:300]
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
            conn.execute("INSERT INTO uploads (fname, orig_name, size, sha256, sender, note, created, status, scan, sender_lxmf) "
                         "VALUES (?,?,?,?,?,?,?,'pending',?,?)",
                         (stored, bbs.safe_filename(orig), len(data), hashlib.sha256(data).hexdigest(), ident, note, bbs.now(), scan,
                          address))
        log("queued upload {} from {}".format(stored, ident[:12]))
        results.append("{}: received, waiting for sysop approval.".format(bbs.safe_filename(orig)))
    if linked_now:
        results.insert(0, "This messenger address is now linked to your handle; you won't need the code again.")
    reply("\n".join(results) or "Nothing usable in that message.")


def watch_oversize(router, source, RNS, LXMF, max_bytes):
    """Reply to transfers LXMF refuses for size, when we can tell who sent them.

    LXMRouter.delivery_link_established() registers self.delivery_resource_advertised
    as each link's resource callback, so an instance attribute set here
    takes its place for links made afterwards."""
    original = router.delivery_resource_advertised

    def advertised(resource):
        accepted = original(resource)
        if not accepted:
            size = resource.get_data_size() or 0
            remote = resource.link.get_remote_identity() if resource.link else None
            log("refused {} KB upload transfer from {}".format(size // 1000, RNS.prettyhexrep(remote.hash) if remote else "an unidentified sender"))
            if remote is not None:
                dest = RNS.Destination(remote, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
                router.handle_outbound(LXMF.LXMessage(
                    dest, source, "Your message was {} KB, too big to receive. The file limit is {} KB.".format(
                        size // 1024, max_bytes // 1024), title="Upload", desired_method=LXMF.LXMessage.DIRECT))
        return accepted

    router.delivery_resource_advertised = advertised


def maybe_backup(cfg):
    """Daily backup, run as a child process so a big copy never stalls LXMF."""
    global backup_proc
    if backup_proc is not None and backup_proc.poll() is None:
        return
    try:
        import backup
        if backup.due(cfg.get("backup_dir", "/data/backups")):
            log("starting daily backup")
            backup_proc = subprocess.Popen([sys.executable, os.path.join(TOOLS_DIR, "backup.py")])
    except Exception as e:  # never let a backup problem take down the daemon
        log("backup check failed: {}".format(e))


backup_proc = None


def send_notices(router, source, RNS, LXMF, inflight, backoff):
    """Deliver queued lxmf_notify/*.json notices (upload approved/rejected,
    new mail). A notice with "lxmf" goes to that messenger address (the one
    an upload came from); otherwise to the identity's own lxmf.delivery."""
    for path in sorted(glob.glob(os.path.join(APPS_DIR, "lxmf_notify", "*.json"))):
        rec = load(path)
        if time.time() - record_created(rec or {}, path) > GIVE_UP:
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
        if not rec:
            continue
        try:
            if rec.get("lxmf"):
                dest_hash = bytes.fromhex(rec["lxmf"])
                recipient_identity = RNS.Identity.recall(dest_hash)
                if recipient_identity is None and backoff.due(rec["lxmf"]):
                    RNS.Transport.request_path(dest_hash)
            else:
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


def outbox_pass(path, rec, inflight, backoff, now, send, delivered_state, failed_state):
    """One delivery pass over a queued form. Updates rec in memory and
    returns True if it changed (the caller saves it). Only the main loop
    calls this, so the file has a single writer.

    inflight: (path, dest) -> (message, started). send(dest_hash, dest, rec)
    returns a message, or None if the destination is not known yet."""
    changed = False
    if now - record_created(rec, path) > GIVE_UP:
        return False
    for dest in rec.get("deliver_to", []):
        if dest in rec.setdefault("delivered", []):
            continue
        key = (path, dest)
        if key in inflight:
            msg, started = inflight[key]
            if msg.state == delivered_state:
                rec["delivered"].append(dest)
                inflight.pop(key)
                changed = True
                log("delivered {} to {}".format(rec.get("id"), dest))
            elif msg.state == failed_state or now - started > RETRY:
                inflight.pop(key)
            continue
        try:
            dest_hash = bytes.fromhex(dest)
        except ValueError:
            continue
        msg = send(dest_hash, dest, rec)
        if msg is None:
            continue
        backoff.reset(dest)
        inflight[key] = (msg, now)
        rec["attempts"] = rec.get("attempts", 0) + 1
        changed = True
        log("sending {} to {} (attempt {})".format(rec.get("id"), dest, rec["attempts"]))
    return changed


def main():
    while not instance_up():
        time.sleep(5)
    import LXMF
    import RNS

    RNS.Reticulum(configdir=RNS_DIR, loglevel=RNS.LOG_ERROR)
    nodes = NodeAnnounces()
    RNS.Transport.register_announce_handler(nodes)
    import gateway_stats
    stats = gateway_stats.Collector(RNS, log)
    os.makedirs(LXMF_DIR, exist_ok=True)
    id_path = os.path.join(LXMF_DIR, "identity")
    if os.path.exists(id_path):
        identity = RNS.Identity.from_file(id_path)
    else:
        identity = RNS.Identity()
        identity.to_file(id_path)
    start_cfg = load(os.path.join(APPS_DIR, "config.json")) or {}
    max_bytes = upload_max_bytes(start_cfg)
    router = LXMF.LXMRouter(identity=identity, storagepath=LXMF_DIR, delivery_limit=delivery_limit_kb(max_bytes))
    source = router.register_delivery_identity(identity, display_name=(start_cfg.get("node_name") or "rns-apps") + " files")
    watch_oversize(router, source, RNS, LXMF, max_bytes)
    log("up, sending as {}, upload transfers up to {} KB".format(RNS.prettyhexrep(source.hash), delivery_limit_kb(max_bytes)))
    router.register_delivery_callback(lambda m: handle_upload(m, router, source, RNS, LXMF))
    with open(os.path.join(APPS_DIR, "lxmf_address.txt"), "w") as f:
        f.write(source.hash.hex() + "\n")
    announced = 0
    notices = {}  # path -> (message, started)
    inflight = {}  # (file, dest) -> (message, started)
    backoff = PathBackoff()

    def send(dest_hash, dest, rec):
        recipient_identity = RNS.Identity.recall(dest_hash)
        if recipient_identity is None:
            if backoff.due(dest):
                RNS.Transport.request_path(dest_hash)
            return None
        recipient = RNS.Destination(recipient_identity, RNS.Destination.OUT, RNS.Destination.SINGLE, "lxmf", "delivery")
        msg = LXMF.LXMessage(recipient, source, rec["body"], title=rec["subject"],
                             desired_method=LXMF.LXMessage.DIRECT)
        router.handle_outbound(msg)
        return msg

    while True:
        if time.time() - announced > 6 * 3600:
            router.announce(source.hash)
            announced = time.time()
        cfg = load(os.path.join(APPS_DIR, "config.json")) or {}
        send_notices(router, source, RNS, LXMF, notices, backoff)
        maybe_backup(cfg)
        nodes.flush()
        stats.tick()
        for path in sorted(glob.glob(os.path.join(APPS_DIR, "forms_outbox", "*.json"))):
            rec = load(path)
            if not rec:
                continue
            if outbox_pass(path, rec, inflight, backoff, time.time(), send,
                           LXMF.LXMessage.DELIVERED, LXMF.LXMessage.FAILED):
                save(path, rec)
        time.sleep(POLL)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
