"""
Shared helpers for rns-apps NomadNet pages.

NomadNet runs an executable page once per request and serves its stdout as
micron. The page gets no stdin, and its environment holds only PATH plus:

    remote_identity   hex identity hash, only if the visitor identified
    link_id           hex link id
    field_<name>      submitted form fields
    var_<name>        link variables

Version: 1.15
Author: Brad Brown Jr (KC1JMH)
"""

import fcntl
import hashlib
import http.client
import ipaddress
import json
import math
import os
import re
import socket
import ssl
import sys
import tempfile
import time
import traceback
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from datetime import datetime, timezone

VERSION = "1.15"

# NomadNet passes no environment beyond PATH, so these defaults are what the
# container uses. The env overrides exist for running pages locally.
APP_ROOT = os.environ.get("RNS_APPS_ROOT", os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DATA_DIR = os.environ.get("RNS_APPS_DATA", "/data/apps")
CACHE_DIR = os.path.join(DATA_DIR, "cache")

HTTP_TIMEOUT = 8
USER_AGENT = "rns-apps/{} (+https://github.com/bradbrownjr/rns-apps)".format(VERSION)
CALLSIGN_RE = re.compile(r"^[A-Z]{1,2}\d[A-Z]{1,3}$")
HANDLE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{1,19}$")

# Micron colors
C_HEAD = "fd8"
C_LINK = "7cf"
C_DIM = "888"
C_WARN = "f84"
C_OK = "8d8"


# ---------------------------------------------------------------- request ---

def device_identity():
    """The identity this device signed in with (hex), or None."""
    value = os.environ.get("remote_identity", "").strip().lower()
    return value if re.fullmatch(r"[0-9a-f]{32}", value) else None


def identity():
    """Visitor's account identity (hex), or None if they did not identify.
    A device linked to another account (see link_device) maps to that
    account, so handles, mail and sysop rights follow the person."""
    return canonical(device_identity())


def var(name, default=""):
    """Link variable. link() and submit() percent-encode values, so decode."""
    value = os.environ.get("var_" + name)
    return default.strip() if value is None else unquote(value).strip()


def field(name, default=""):
    """Form field. input_field() shows '>' as FIELD_GT, so turn it back.
    The plain name is read too, for hand-built requests and older pages."""
    value = os.environ.get("field_" + FIELD_PREFIX + name)
    if value is None:
        value = os.environ.get("field_" + name, default)
    return value.replace(FIELD_GT, ">").strip()


def arg(name, default=""):
    """Form field if submitted, else link variable. Lets one page take both."""
    return field(name) or var(name, default)


def int_var(name, default=0):
    try:
        return int(var(name, str(default)))
    except ValueError:
        return default


# ----------------------------------------------------------------- micron ---

# A line starting with one of these is markup in NomadNet and MeshChat:
# comment, divider, section reset, section heading.
LINE_MARKUP = "#-<>"
# Field values end at the first '>' and cannot escape it, so input_field()
# shows '>' as this lookalike and field() turns it back.
FIELD_GT = "\u203a"  # ›
# MeshChat cleans pages with DOMPurify, which removes an input's name when it
# matches a property of document or of a form (SANITIZE_DOM), and MeshChat then
# leaves that field out of the request. Plain "name", "title" and "location"
# are lost that way, so every field name gets this prefix on the page.
FIELD_PREFIX = "f_"
# Link labels end at the first ']', split on backticks and show backslashes
# as typed, so they get lookalikes instead of escapes.
_LABEL_CHARS = str.maketrans({"[": "(", "]": ")", "`": "'", "\r": " ", "\n": " "})


def _hidden(ch):
    """True for a character NomadNet deletes from a page before it reads the
    markup: accents that are characters of their own, zero-width and direction
    marks, controls, emoji skin tones (nomadnet/util.py, strip_modifiers)."""
    kind = unicodedata.category(ch)
    return (kind[0] == "M" or kind in ("Cf", "Cc") and ch not in "\t\n\r"
            or "\U0001f3fb" <= ch <= "\U0001f3ff" or ch == "\u2065" or "\ufff0" <= ch <= "\ufff8")


def _unhide(text):
    """Drop hidden characters where deleting them later would undo esc(): at the
    start, and between # and !. The rest stay, since MeshChat shows them and
    many languages need them."""
    if text.isascii() and text.isprintable():
        return text
    out, held = [], []
    for ch in text:
        if _hidden(ch):
            held.append(ch)
            continue
        if out and not (out[-1] == "#" and ch == "!"):
            out += held
        out.append(ch)
        held = []
    return "".join(out + held) if out else ""


def esc(text):
    """
    Escape untrusted text for micron text (not link labels or field values).
    Newlines become spaces.

    The result is also safe at the start of a line. A leading # - < or >
    gets a backslash; both parsers drop a backslash before an ordinary
    character. A leading backtick gets an empty bold toggle in front:
    NomadNet strips a line's leading backslash and then still checks the
    rest for `t (table), `{ (partial) and `( (image).

    "#!" becomes "#\\!": NomadNet looks for #!bg= and #!fg= anywhere in a
    page (Browser.py), so user text could otherwise recolor the whole page.

    "[" gets a backslash because MeshChat's parser (micron-parser, makeOutput)
    starts a link there even without a backtick, so a post could otherwise hold
    a link with any label. Both parsers print "\\[" as "[".

    NomadNet deletes some characters before any of that, so they can't be left
    where one would hide the character that needs escaping (see _unhide).
    """
    text = _unhide(str(text).replace("\r", " ").replace("\n", " "))
    out = text.replace("\\", "\\\\").replace("`", "\\`").replace("#!", "#\\!").replace("[", "\\[")
    if text and text[0] in LINE_MARKUP:
        return "\\" + out
    if text.startswith("`"):
        return "`!`!" + out
    return out


def paragraphs(text):
    """Escape multi-line text for micron, keeping its line breaks."""
    return [esc(line) if line.strip() else "" for line in str(text).replace("\r", "").split("\n")]


def literal(text):
    """Wrap preformatted text (NWS products etc.) in a micron literal block."""
    body = str(text).replace("`", "'").rstrip()
    return "`=\n{}\n`=".format(body)


def link_label(text):
    """Untrusted text made safe as a link label (see _LABEL_CHARS)."""
    return str(text).translate(_LABEL_CHARS)


def link_vars(variables):
    """Link variables as name=value strings. Values are percent-encoded, so
    no | ` = ] or space reaches the link; var() decodes them."""
    return ["{}={}".format(k, quote(v)) for k, v in variables.items()]


def link(label, page, **variables):
    """Link to a page on this node. page is a name like 'wall' or a full path."""
    path = page if page.startswith("/") else "/page/{}.mu".format(page)
    target = ":" + path
    extra = "|".join(link_vars(variables))
    if extra:
        target += "`" + extra
    return "`F{}`_`[{}`{}]`_`f".format(C_LINK, link_label(label), target)


def submit(label, page, fields="*", **variables):
    """Link that submits form fields (all by default) plus link variables.
    fields: names as given to input_field(), joined with |."""
    path = page if page.startswith("/") else "/page/{}.mu".format(page)
    parts = [f if f == "*" else FIELD_PREFIX + f for f in fields.split("|") if f]
    parts += link_vars(variables)
    return "`B357`F{}`[ {} `:{}`{}]`f`b".format("fff", link_label(label), path, "|".join(parts))


def input_field(name, width=40, value=""):
    """Text field. Both parsers take the value raw up to the first '>', so
    it is not escaped; '>' becomes FIELD_GT and newlines become spaces."""
    value = str(value).replace("\r", " ").replace("\n", " ").replace(">", FIELD_GT)
    return "`B333`<{}|{}`{}>`b".format(width, FIELD_PREFIX + name, value)


def checkbox(name, label, checked=False):
    """
    Checkbox, one per field name: MeshChat keeps only the last of several boxes
    that share a name, so give each its own and list them all in submit().
    Syntax `<?|name|value|*`label> (NomadNet MicronParser ~975-1000, MeshChat
    parseField). Only checked boxes are sent; the value is "1". The label ends
    at the first '>' and can't be escaped, so it gets the same lookalikes as
    input_field and link labels.
    """
    label = link_label(label).replace(">", FIELD_GT)
    return "`B333`<?|{}|1{}`{}>`b".format(FIELD_PREFIX + name, "|*" if checked else "", label)


def quote(value):
    """Percent-encode a value for a link variable (no | ` = or spaces survive)."""
    return urllib.parse.quote(str(value), safe="")


def unquote(value):
    return urllib.parse.unquote(str(value))


def dim(text):
    return "`F{}{}`f".format(C_DIM, esc(text))


def color(text, rgb):
    return "`F{}{}`f".format(rgb, esc(text))


def bold(text):
    return "`!{}`!".format(esc(text))


def heading(title, level=1):
    return "{}{}".format(">" * level, esc(title))


def divider():
    return "-"


def nav(*extra):
    """Footer navigation. extra is a list of (label, page) or prebuilt links.
    Starts with '<' so the footer is not indented inside the last section."""
    items = []
    for item in extra:
        items.append(link(*item) if isinstance(item, tuple) else item)
    items.append(link("Main menu", "index"))
    return "\n".join(["<", "", divider(), "  ".join(items)])


# ------------------------------------------------------------------ files ---

def data_path(name):
    os.makedirs(DATA_DIR, exist_ok=True)
    return os.path.join(DATA_DIR, name)


@contextmanager
def locked(name):
    """Exclusive lock for read-modify-write on a data file."""
    with open(data_path(name + ".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def load_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def save_json(path, data):
    """Atomic write: temp file in the same directory, then rename."""
    folder = os.path.dirname(path)
    os.makedirs(folder, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=folder, prefix=".tmp-")
    try:
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise


def config():
    """Node config from DATA_DIR/config.json (see config.example.json)."""
    cfg = load_json(data_path("config.json"), {})
    cfg.setdefault("node_name", "rns-apps")
    cfg.setdefault("sysops", [])
    cfg["sysops"] = [s.lower() for s in cfg["sysops"]]
    return cfg


def load_apps():
    return load_json(os.path.join(APP_ROOT, "apps.json"), {"categories": {}})


# ------------------------------------------------------------------ users ---

def users():
    return load_json(data_path("users.json"), {})


def profile(ident):
    """Registered profile dict (handle, and optional name/callsign/location), or {}."""
    return users().get(ident, {}) if ident else {}


def _secret():
    """Server secret for upload link codes, created on first use (chmod 600)."""
    path = data_path("secret.key")
    if not os.path.exists(path):
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as f:
            f.write(os.urandom(32).hex())
    with open(path) as f:
        return f.read().strip().encode()


LXMF_CODE_WINDOW = 86400   # messenger link codes change daily; the previous day's still works
LXMF_KEEP = 3              # messenger addresses kept per account, most recently used last


def _lxmf_code(ident, gen, window):
    import base64
    import hashlib
    import hmac
    msg = "lxmf-link:{}:{}:{}".format(ident, gen, window).encode()
    text = base64.b32encode(hmac.new(_secret(), msg, hashlib.sha256).digest())[:8].decode()
    return "{}-{}".format(text[:4], text[4:])


def link_codes(ident, now=None):
    """Messenger link codes that are valid for ident right now: this window's
    and the previous window's. Each is an HMAC under the node secret over the
    identity, the day and a per-account counter (lxmf_gen) that bind_lxmf
    bumps when a code is used, so a code works once and for two days at most."""
    window = int((time.time() if now is None else now) // LXMF_CODE_WINDOW)
    gen = profile(ident).get("lxmf_gen", 0)
    return [_lxmf_code(ident, gen, window), _lxmf_code(ident, gen, window - 1)]


def link_code(ident):
    """Short code (ABCD-EFGH) a registered user puts in an LXMF message so the
    node can tie that messenger address to their identity. Derived from a
    server secret, so it can't be computed from the identity alone."""
    return link_codes(ident)[0]


def ident_for_text(text, now=None):
    """Identity whose currently valid link code appears in text, or None."""
    found = re.findall(r"\b([A-Za-z2-7]{4})-?([A-Za-z2-7]{4})\b", text or "")
    wanted = {"{}-{}".format(a, b).upper() for a, b in found}
    if not wanted:
        return None
    for ident in users():
        if wanted.intersection(link_codes(ident, now)):
            return ident
    return None


def ident_for_lxmf(address):
    """Identity that has linked this LXMF address (hex), or None."""
    for ident, rec in users().items():
        if address in rec.get("lxmf", []):
            return ident
    return None


def bind_lxmf(ident, address, used_code=False):
    """Record an LXMF address on a profile, or mark a linked one as just used.
    The list is kept most recently used last (LXMF_KEEP entries), so an
    address that keeps uploading is never pushed out by older ones.
    used_code=True retires the link code that was just used."""
    with locked("users"):
        data = users()
        rec = data.get(ident)
        if rec is None:
            return False
        addrs = [a for a in rec.get("lxmf", []) if a != address] + [address]
        rec["lxmf"] = addrs[-LXMF_KEEP:]
        if used_code:
            rec["lxmf_gen"] = rec.get("lxmf_gen", 0) + 1
        save_json(data_path("users.json"), data)
    return True


# ---------------------------------------------------------------- devices ---
# One person, several devices: each client has its own Reticulum identity.
# A registered account shows a three-word code; entering it on another
# identified device records that device as an alias of the account.
# devices.json: {"aliases": {device: account}, "codes": {code: {...}},
#                "fails": {"all": [epoch, ...], "by": {device: [epoch, ...]}}}

LINK_WORDS = """
acorn amber anchor apple arrow aspen atlas autumn badge bagel bamboo banjo
barn basil beach beacon bear beaver bell berry birch bison blanket blossom
boat bonfire border bottle branch bread breeze brick bridge brook bucket
buffalo button cabin cactus camel camera candle canoe canyon carrot castle
cedar cello chalk cherry chimney cider circle cliff clock cloud clover coast
cobalt comet compass copper coral cotton cougar coyote crane crater cricket
crystal cupcake dagger daisy delta desert diesel dingo dolphin donkey dragon
eagle easel echo elbow ember engine falcon feather fern ferry fiddle field
finch flame flint forest fossil fox galaxy garden garlic geyser ginger glacier
goose granite grape gravel guitar hammer harbor hawk hazel helmet heron hickory
honey hornet island ivory jacket jaguar jasmine jelly jungle kayak kettle
kitten koala ladder lagoon lantern lemon lettuce lilac lily lizard lobster
locket lotus magnet mango maple marble meadow melon meteor mint mitten monkey
moose mosaic moss mountain muffin mustang nectar needle nickel oak oasis ocean
olive onion orbit orchid otter owl paddle panda panther parrot peach peanut
pebble pelican pepper piano pickle pigeon pillow pine planet plum pocket pony
poppy potato prairie pretzel puffin pumpkin quartz quill rabbit radar radio
raven reef ribbon river robin rocket saddle salmon sandal satin school shadow
shell shovel silver sketch sled sparrow spider spruce squash squid stable
star stone summit sunset swan tablet teapot thistle thunder tiger timber toast
tomato topaz torch tractor trail trumpet tulip tundra turtle valley velvet
violin volcano wagon walnut walrus whale wheat whistle willow window winter
wizard wolf yarrow zebra
""".split()
LINK_TTL = 600            # seconds a code stays valid
LINK_MAX_FAILS = 10       # wrong codes per device identity per hour
# Identities cost nothing to create, so a per-device limit alone does not
# bound guessing. The node-wide ceiling keeps it bounded: 200 guesses an hour
# against 258^3 (17 million) codes that live 10 minutes is about one chance in
# 86,000 per pending code per hour, and one person mistyping no longer locks
# everyone else out.
LINK_MAX_FAILS_ALL = 200


def _devices():
    data = load_json(data_path("devices.json"), {})
    data.setdefault("aliases", {})
    data.setdefault("codes", {})
    fails = data.get("fails")
    if not isinstance(fails, dict):          # older format: one node-wide list
        fails = {"all": fails if isinstance(fails, list) else [], "by": {}}
    fails.setdefault("all", [])
    fails.setdefault("by", {})
    data["fails"] = fails
    return data


def _prune_fails(fails, now):
    fails["all"] = [t for t in fails["all"] if t > now - 3600]
    fails["by"] = {d: kept for d, ts in fails["by"].items()
                   for kept in [[t for t in ts if t > now - 3600]] if kept}


def canonical(ident):
    """Account identity for a device identity (itself unless linked)."""
    if not ident:
        return ident
    return _devices()["aliases"].get(ident, ident)


def linked_devices(account):
    """Device identities linked to this account."""
    return sorted(d for d, a in _devices()["aliases"].items() if a == account)


def normalize_code(text):
    return "-".join(re.findall(r"[a-z]+", (text or "").lower()))


def new_link_code(account):
    """Create a fresh three-word code for a registered account (replaces any
    earlier one). Returns (code, expires_epoch)."""
    import secrets
    now = time.time()
    with locked("devices"):
        data = _devices()
        data["codes"] = {c: v for c, v in data["codes"].items()
                         if v["expires"] > now and v["account"] != account}
        while True:
            code = "-".join(secrets.choice(LINK_WORDS) for _ in range(3))
            if code not in data["codes"]:
                break
        data["codes"][code] = {"account": account, "expires": now + LINK_TTL}
        save_json(data_path("devices.json"), data)
    return code, now + LINK_TTL


def pending_link_code(account):
    """(code, expires) still valid for this account, or (None, 0)."""
    now = time.time()
    for code, v in _devices()["codes"].items():
        if v["account"] == account and v["expires"] > now:
            return code, v["expires"]
    return None, 0


def cancel_link_code(account):
    with locked("devices"):
        data = _devices()
        data["codes"] = {c: v for c, v in data["codes"].items() if v["account"] != account}
        save_json(data_path("devices.json"), data)


def link_device(device, code_text):
    """Link this device identity to the account that issued code_text.
    Returns (ok, message)."""
    if not device:
        return False, "Identify first."
    code = normalize_code(code_text)
    now = time.time()
    with locked("devices"):
        data = _devices()
        fails = data["fails"]
        _prune_fails(fails, now)
        if len(fails["by"].get(device, [])) >= LINK_MAX_FAILS or len(fails["all"]) >= LINK_MAX_FAILS_ALL:
            save_json(data_path("devices.json"), data)
            return False, "Too many wrong codes recently. Try again in an hour."
        entry = data["codes"].get(code)
        if not entry or entry["expires"] <= now:
            fails["all"].append(now)
            fails["by"].setdefault(device, []).append(now)
            save_json(data_path("devices.json"), data)
            return False, "That code is wrong or has expired. Make a new one on your other device."
        account = entry["account"]
        if device == account or data["aliases"].get(device) == account:
            return False, "This device is already part of that account."
        if device in data["aliases"]:
            return False, "This device is linked to another account. Unlink it there first."
        if device in data["aliases"].values():
            return False, "Other devices are linked to this one. Unlink them first."
        if profile(device):
            return False, "This device has its own registration. Remove it below, then link."
        del data["codes"][code]
        data["aliases"][device] = account
        save_json(data_path("devices.json"), data)
    return True, "Linked. This device now signs in as {}.".format(handle_for(account) or "your account")


def unlink_device(account, device):
    """Remove a device from an account. Returns True if it was linked."""
    with locked("devices"):
        data = _devices()
        if data["aliases"].get(device) != account:
            return False
        del data["aliases"][device]
        save_json(data_path("devices.json"), data)
    return True


def handle_for(ident):
    return profile(ident).get("handle")


def callsign_for(ident):
    """Optional amateur callsign. Apps that need one should ask when this is None."""
    return profile(ident).get("callsign") or None


RESERVED_HANDLES = {"sysop", "admin", "administrator", "root", "moderator", "mod", "system", "staff",
                    "support", "postmaster", "guest", "anonymous", "node", "bbs"}


def handle_skeleton(handle):
    """Lookalike-proof form of a handle: case, separators and common
    substitutions (0/o, 1/l/i, 5/s, 3/e) are folded so 'Brad', 'BRAD',
    'Br4d'-style and 'Bradl'/'BradI' variants collide."""
    h = re.sub(r"[_.\-]", "", handle.lower())
    return h.translate(str.maketrans({"0": "o", "1": "l", "i": "l", "5": "s", "3": "e", "$": "s"}))


def handle_reserved_for(handle):
    """Identity that owns this handle by config, '' if reserved for nobody,
    None if free. config.json: "sysop_handles": {"<identity>": "Brad"} and
    optional "reserved_handles": ["..."]."""
    cfg = config()
    skel = handle_skeleton(handle)
    for ident, name in (cfg.get("sysop_handles") or {}).items():
        if handle_skeleton(name) == skel:
            return ident.lower()
    for name in RESERVED_HANDLES | set(h.lower() for h in cfg.get("reserved_handles", [])):
        if handle_skeleton(name) == skel:
            return ""
    return None


def sysop_badge(ident):
    return color(" [sysop]", C_OK) if is_sysop(ident) else ""


def sysop_links(ident, *links):
    """Shortcuts to sysop.mu for sysops, as page lines; [] for everyone else.
    links: (label, {link variables}). sysop.mu checks the identity itself."""
    if not is_sysop(ident):
        return []
    return ["", "  ".join(link(label, "sysop", **v) for label, v in links)]


def save_profile(ident, handle, name="", callsign="", location=""):
    """
    Validate and store a profile. Only the handle is required and public;
    name, callsign and location are optional and visible to sysops only.
    Returns (ok, message).
    """
    handle, name, location = handle.strip(), " ".join(name.split()), " ".join(location.split())
    callsign = callsign.strip().upper()
    if not HANDLE_RE.match(handle):
        return False, "Handle must be 2-20 letters, digits, '_', '.' or '-'."
    if callsign and not CALLSIGN_RE.match(callsign):
        return False, "'{}' doesn't look like a callsign (no SSID). Leave it blank if you have none.".format(callsign)
    if len(name) > 40 or len(location) > 40:
        return False, "Name and location are limited to 40 characters."
    owner = handle_reserved_for(handle)
    if owner is not None and owner != ident and not is_sysop(ident):
        return False, "Handle '{}' is reserved.".format(handle)
    if owner == "" and not is_sysop(ident):
        return False, "Handle '{}' is reserved.".format(handle)
    with locked("users"):
        data = users()
        for other, rec in data.items():
            if other != ident and handle_skeleton(rec.get("handle", "")) == handle_skeleton(handle):
                return False, "Handle '{}' is too close to one already taken.".format(handle)
        rec = data.get(ident, {})
        rec.update({"handle": handle, "name": name, "callsign": callsign, "location": location,
                    "updated": utc_iso()})
        rec.setdefault("registered", rec["updated"])
        data[ident] = rec
        save_json(data_path("users.json"), data)
    return True, "Saved."


def clear_profile(ident):
    with locked("users"):
        data = users()
        removed = data.pop(ident, None) is not None
        save_json(data_path("users.json"), data)
    return removed


def is_sysop(ident):
    return bool(ident) and ident in config()["sysops"]


def display_name(ident):
    """Handle if registered, else a short identity tag."""
    handle = handle_for(ident)
    if handle:
        return handle
    return "<{}>".format(ident[:8]) if ident else "guest"


# ------------------------------------------------------------------- time ---

def utc_now():
    return datetime.now(timezone.utc)


def utc_iso():
    return utc_now().strftime("%Y-%m-%dT%H:%M:%SZ")


def fmt_ts(iso, fmt="%m/%d %H:%M"):
    try:
        return datetime.strptime(iso, "%Y-%m-%dT%H:%M:%SZ").strftime(fmt)
    except (TypeError, ValueError):
        return "--/-- --:--"


def node_uptime():
    """
    Age of PID 1, i.e. the NomadNet node inside the container. /proc/uptime
    alone is the host kernel's uptime, since containers share the kernel.
    """
    try:
        with open("/proc/uptime") as f:
            host_up = float(f.read().split()[0])
        with open("/proc/1/stat") as f:
            # starttime is field 22; split after the "(comm)" field, which may contain spaces
            start_ticks = int(f.read().rsplit(")", 1)[1].split()[19])
        seconds = int(host_up - start_ticks / os.sysconf("SC_CLK_TCK"))
    except (OSError, ValueError, IndexError):
        return "unknown"
    days, rem = divmod(seconds, 86400)
    return "{}d {}h {}m".format(days, rem // 3600, rem % 3600 // 60)


def age_text(epoch):
    minutes = int((time.time() - epoch) / 60)
    if minutes < 60:
        return "{} min ago".format(minutes)
    if minutes < 48 * 60:
        return "{} h ago".format(minutes // 60)
    return "{} days ago".format(minutes // 1440)


# ------------------------------------------------------------------ fetch ---
# Two ways to fetch over HTTP:
#
#   http_get(url)   for URLs the code or the sysop wrote (APIs, feeds.json).
#   safe_get(url)   for URLs that come from visitors or remote content (the
#                   web browser, article links in feeds). It only connects to
#                   public addresses, so a visitor can't use the node to reach
#                   its own LAN, loopback or cloud metadata services.
#
# Both cap the response size while reading.

HTTP_MAX_BYTES = 8 * 1024 * 1024
SAFE_PORTS = frozenset({80, 443, 8080, 8443})
MAX_REDIRECTS = 5
_REDIRECTS = {301, 302, 303, 307, 308}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


class FetchError(Exception):
    """A fetch failed in a way worth telling the visitor about."""


class BlockedAddress(FetchError, PermissionError):
    """The URL points somewhere this node refuses to connect to."""


class TooLarge(FetchError):
    """The response was bigger than the caller allowed."""


class HTTPStatusError(FetchError):
    """safe_get got a non-2xx, non-redirect status (.status)."""

    def __init__(self, status):
        super().__init__("HTTP {}".format(status))
        self.status = status


def is_public_ip(address):
    """
    True if address (str or ipaddress object) is a globally routable unicast
    address. ipaddress's is_global follows the IANA special-purpose registries
    (https://docs.python.org/3/library/ipaddress.html#ipaddress.IPv4Address.is_global)
    but still calls multicast (224/4, ff0e::) and the deprecated site-local
    range fec0::/10 global, so those are refused here too. IPv6 forms that
    carry an IPv4 address (v4-mapped, 6to4, Teredo, NAT64) are judged by the
    IPv4 address inside them.
    """
    try:
        ip = ipaddress.ip_address(address) if isinstance(address, str) else address
    except ValueError:
        return False
    if ip.version == 6:
        if ip.ipv4_mapped is not None:
            return is_public_ip(ip.ipv4_mapped)
        if ip.sixtofour is not None and not is_public_ip(ip.sixtofour):
            return False
        if ip.teredo is not None and not is_public_ip(ip.teredo[1]):
            return False
        if ip in _NAT64 and not is_public_ip(ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)):
            return False
        if ip.is_site_local:
            return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


def resolve_public(host, port):
    """
    Resolve host and return [(family, ip), ...]. Raises BlockedAddress if any
    address is not public: a name with one public and one private address
    must not be fetched at all, since the connect could land on either.
    Callers connect to these IPs directly (no second lookup), which closes
    the DNS-rebinding gap between checking a name and connecting to it.
    getaddrinfo also turns numeric forms like 2130706433 or 0177.0.0.1 into
    the address they mean, so those are checked as that address.
    """
    if not host:
        raise BlockedAddress("That address has no host name.")
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, proto=socket.IPPROTO_TCP)
    except (socket.gaierror, UnicodeError) as e:
        raise FetchError("Can't resolve {}.".format(host)) from e
    out = []
    for family, _, _, _, sockaddr in infos:
        ip = sockaddr[0]
        if not is_public_ip(ip.split("%", 1)[0]):
            raise BlockedAddress("That host isn't on the public internet.")
        if (family, ip) not in out:
            out.append((family, ip))
    if not out:
        raise FetchError("Can't resolve {}.".format(host))
    return out


def connect_pinned(addresses, port, timeout):
    """TCP connect to the first reachable of the pre-validated addresses."""
    err = None
    for family, ip in addresses:
        sock = socket.socket(family, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((ip, port))
            return sock
        except OSError as e:
            sock.close()
            err = e
    raise err or OSError("no address to connect to")


class _PinnedHTTP(http.client.HTTPConnection):
    """HTTPConnection that connects to already-validated IPs while sending
    the real host name in the Host header."""

    def __init__(self, host, port, addresses, timeout):
        super().__init__(host, port, timeout=timeout)
        self._addresses = addresses

    def connect(self):
        self.sock = connect_pinned(self._addresses, self.port, self.timeout)


class _PinnedHTTPS(_PinnedHTTP):
    """TLS on a pinned connection. The certificate is still checked against
    the host name, and SNI carries the host name (ssl.create_default_context
    turns on CERT_REQUIRED and check_hostname; wrap_socket's server_hostname
    sets both SNI and the name checked,
    https://docs.python.org/3/library/ssl.html#ssl.create_default_context)."""

    default_port = 443

    def __init__(self, host, port, addresses, timeout):
        super().__init__(host, port, addresses, timeout)
        self._tls = ssl.create_default_context()

    def connect(self):
        super().connect()
        self.sock = self._tls.wrap_socket(self.sock, server_hostname=self.host)


def _read_capped(resp, max_bytes, deadline=None, truncate=False):
    """
    Read at most max_bytes from a file-like response. read(n) returns at most
    n bytes and b"" at EOF, and handles chunked transfer coding
    (https://docs.python.org/3/library/http.client.html#http.client.HTTPResponse.read).
    Raises TooLarge past the cap unless truncate is set. Socket timeouts apply
    per read, so deadline (time.monotonic) bounds the total time a slow server
    can hold the page. Returns (body, truncated).
    """
    chunks, size = [], 0
    while size <= max_bytes:
        if deadline is not None and time.monotonic() > deadline:
            raise TimeoutError("response took too long")
        data = resp.read(min(65536, max_bytes + 1 - size))
        if not data:
            return b"".join(chunks), False
        chunks.append(data)
        size += len(data)
    if not truncate:
        raise TooLarge("response is over {} bytes".format(max_bytes))
    return b"".join(chunks)[:max_bytes], True


class Response:
    """Result of safe_get: final url, status, headers, body, truncated."""

    def __init__(self, url, status, headers, body, truncated):
        self.url, self.status, self.headers = url, status, headers
        self.body, self.truncated = body, truncated


def safe_get(url, timeout=HTTP_TIMEOUT, headers=None, max_bytes=HTTP_MAX_BYTES,
             max_redirects=MAX_REDIRECTS, truncate=False, ports=SAFE_PORTS, deadline=None):
    """
    GET a URL that came from a visitor or from remote content.

    http/https only, ports limited to `ports`, every resolved address must be
    public (is_public_ip), and the connection goes to the validated IP. Each
    redirect hop is checked the same way; max_redirects=0 makes any 3xx an
    error. Caller headers are dropped once a redirect changes origin. The
    body is capped at max_bytes (TooLarge, or cut short with truncate=True)
    and the whole fetch, redirects included, must finish within `deadline`
    seconds (default 2 * timeout). Non-2xx responses raise FetchError.
    """
    deadline = time.monotonic() + (deadline or timeout * 2)
    extra = dict(headers or {})
    origin = None
    for hop in range(max_redirects + 1):
        parts = urllib.parse.urlsplit(url)
        scheme = parts.scheme.lower()
        if scheme not in ("http", "https"):
            raise BlockedAddress("Only http and https addresses work here.")
        try:
            port = parts.port or (443 if scheme == "https" else 80)
        except ValueError:
            raise BlockedAddress("That address has a bad port number.") from None
        if port not in ports:
            raise BlockedAddress("That port isn't allowed.")
        host = parts.hostname or ""
        if origin is not None and (scheme, host, port) != origin:
            extra = {}
        origin = (scheme, host, port)
        addresses = resolve_public(host, port)
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError("fetch took too long")
        cls = _PinnedHTTPS if scheme == "https" else _PinnedHTTP
        conn = cls(host, port, addresses, min(timeout, remaining))
        try:
            path = parts.path or "/"
            if parts.query:
                path += "?" + parts.query
            hdrs = {"User-Agent": USER_AGENT}
            hdrs.update(extra)
            conn.request("GET", path, headers=hdrs)
            resp = conn.getresponse()
            if resp.status in _REDIRECTS:
                location = resp.getheader("Location")
                if not location:
                    raise FetchError("HTTP {} without a Location header".format(resp.status))
                if hop >= max_redirects:
                    raise FetchError("too many redirects" if max_redirects else
                                     "HTTP {} redirect not followed".format(resp.status))
                url = urllib.parse.urljoin(url, location.strip())
                continue
            if not 200 <= resp.status < 300:
                raise HTTPStatusError(resp.status)
            body, cut = _read_capped(resp, max_bytes, deadline, truncate)
            return Response(url, resp.status, resp.headers, body, cut)
        finally:
            conn.close()
    raise FetchError("too many redirects")


def http_get(url, timeout=HTTP_TIMEOUT, headers=None, max_bytes=HTTP_MAX_BYTES, truncate=False):
    """GET a trusted URL (one the code or the sysop wrote). Raises TooLarge
    past max_bytes, or returns the first max_bytes with truncate=True.
    Use safe_get for URLs from visitors or remote content."""
    hdrs = {"User-Agent": USER_AGENT}
    hdrs.update(headers or {})
    req = urllib.request.Request(url, headers=hdrs)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return _read_capped(resp, max_bytes, truncate=truncate)[0]


def http_json(url, timeout=HTTP_TIMEOUT, headers=None, max_bytes=HTTP_MAX_BYTES):
    return json.loads(http_get(url, timeout, headers, max_bytes).decode("utf-8", "replace"))


# ------------------------------------------------------------------ cache ---

def cache_path(key):
    """
    Cache file for a key: a readable prefix plus a SHA-1 of the whole key, so
    keys that differ only in punctuation or case get different files and long
    keys (URLs) stay under the 255-byte file name limit.
    """
    prefix = re.sub(r"[^A-Za-z0-9_.-]", "_", key)[:60]
    digest = hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()
    return os.path.join(CACHE_DIR, "{}-{}.json".format(prefix, digest))


class CacheResult(tuple):
    """
    (data, ts, stale), so `data, ts, stale = cached(...)` still works, plus:

        failed   the fetch was tried this time and raised
        error    that exception, or None

    `failed and data is None` means the source is unreachable and nothing is
    cached, which is different from a fetch that found nothing.
    """

    def __new__(cls, data, ts, stale, error=None):
        self = super().__new__(cls, (data, ts, stale))
        self.error = error
        return self

    data = property(lambda self: self[0])
    ts = property(lambda self: self[1])
    stale = property(lambda self: self[2])
    failed = property(lambda self: self.error is not None)


def cached(key, ttl, fetch):
    """
    Return CacheResult(data, fetched_epoch, stale) for a cache key.

    Serves the cache while it is younger than ttl seconds. Otherwise calls
    fetch(), stores the result, and falls back to the old cache if fetch()
    fails. Returns (None, None, True) with .failed set when there is nothing
    at all. A fetch that raises is never cached, so raise for any failure
    that must not be remembered.
    """
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = cache_path(key)
    entry = load_json(path, None)
    if entry and time.time() - entry.get("ts", 0) < ttl:
        return CacheResult(entry["data"], entry["ts"], False)
    try:
        data = fetch()
    except Exception as e:
        log_error("fetch failed for {}".format(key))
        if entry:
            return CacheResult(entry["data"], entry["ts"], True, e)
        return CacheResult(None, None, True, e)
    entry = {"ts": time.time(), "data": data}
    try:
        save_json(path, entry)
    except (OSError, TypeError, ValueError):
        log_error("cache write failed for {}".format(key))
    return CacheResult(data, entry["ts"], False)


def cache_peek(key):
    """(data, ts) from the cache regardless of age, or (None, None). Never fetches."""
    entry = load_json(cache_path(key), None)
    return (entry["data"], entry["ts"]) if entry else (None, None)


def cache_put(key, data):
    os.makedirs(CACHE_DIR, exist_ok=True)
    save_json(cache_path(key), {"ts": time.time(), "data": data})


def cache_drop(key):
    try:
        os.remove(cache_path(key))
    except OSError:
        pass


def freshness(ts, stale):
    """One-line note on where the data came from."""
    if ts is None:
        return color("Source unavailable and nothing cached yet. Try again later.", C_WARN)
    stamp = datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    if stale:
        return color("OFFLINE: showing cached copy from {} ({})".format(stamp, age_text(ts)), C_WARN)
    return dim("Updated {} ({})".format(stamp, age_text(ts)))


# -------------------------------------------------------------------- geo ---

GRID_RE = re.compile(r"^[A-R]{2}\d{2}([A-X]{2})?$", re.I)
LATLON_RE = re.compile(r"^\s*(-?\d{1,2}(?:\.\d+)?)\s*[, ]\s*(-?\d{1,3}(?:\.\d+)?)\s*$")


def grid_to_latlon(grid):
    """Center of a 4 or 6 character Maidenhead locator -> (lat, lon)."""
    g = grid.strip().upper()
    lon = (ord(g[0]) - 65) * 20 - 180
    lat = (ord(g[1]) - 65) * 10 - 90
    lon += int(g[2]) * 2
    lat += int(g[3])
    if len(g) >= 6:
        lon += (ord(g[4]) - 65) * (2 / 24) + (1 / 24)
        lat += (ord(g[5]) - 65) * (1 / 24) + (1 / 48)
    else:
        lon += 1
        lat += 0.5
    return lat, lon


def distance_mi(lat1, lon1, lat2, lon2):
    """Great-circle distance in miles."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 3958.8 * 2 * math.asin(math.sqrt(h))


def hamdb(call):
    """HamDB (US FCC data) record for a callsign, or None. Cached 24 h.
    Raises FetchError when HamDB is unreachable and nothing is cached."""
    call = call.upper()
    res = cached("hamdb_" + call, 86400,
                 lambda: http_json("https://api.hamdb.org/v1/{}/json".format(call)))
    if res.failed and res.data is None:
        raise FetchError("The callsign lookup service (hamdb.org) is unreachable.")
    data = res.data
    rec = (data or {}).get("hamdb", {}).get("callsign", {})
    return rec if rec.get("call") and rec.get("call") != "NOT_FOUND" else None


def nws_point(lat, lon):
    """NWS /points metadata (grid, forecast URLs, nearest city/state). Cached 30 days.
    Raises FetchError when the NWS is unreachable and nothing is cached."""
    key = "nwspoint_{:.4f}_{:.4f}".format(lat, lon)
    res = cached(key, 30 * 86400,
                 lambda: http_json("https://api.weather.gov/points/{:.4f},{:.4f}".format(lat, lon)))
    if res.failed and res.data is None:
        # The NWS answers 404 (or 400) for points outside its coverage: that
        # is "no data here", not an outage.
        if isinstance(res.error, urllib.error.HTTPError) and res.error.code in (400, 404):
            return {}
        raise FetchError("The National Weather Service is unreachable.")
    data = res.data
    return (data or {}).get("properties") or {}


def resolve_location(text):
    """
    Turn user input into (lat, lon, label). Accepts a callsign (HamDB),
    a Maidenhead grid, 'lat,lon', or a place name / ZIP (OpenStreetMap
    Nominatim, cached 30 days). Raises ValueError with a visitor-friendly
    message when it can't, or FetchError when a lookup service is down.
    """
    text = " ".join(text.split())
    if not text:
        raise ValueError("Enter a callsign, grid square, ZIP or place name.")
    if CALLSIGN_RE.match(text.upper()):
        rec = hamdb(text)
        if not rec or not rec.get("lat"):
            raise ValueError("No location found for callsign {}.".format(text.upper()))
        return float(rec["lat"]), float(rec["lon"]), text.upper()
    if GRID_RE.match(text):
        lat, lon = grid_to_latlon(text)
        return lat, lon, text.upper()
    m = LATLON_RE.match(text)
    if m:
        return float(m.group(1)), float(m.group(2)), "{}, {}".format(m.group(1), m.group(2))
    url = "https://nominatim.openstreetmap.org/search?format=json&limit=1&countrycodes=us&q=" + urllib.parse.quote(text)
    res = cached("geo_" + text.lower(), 30 * 86400, lambda: http_json(url))
    if res.failed and res.data is None:
        raise FetchError("The place-name lookup is unreachable. Try a grid square or lat,lon.")
    data = res.data
    if not data:
        raise ValueError("Couldn't find '{}'. Try a ZIP, 'City ST', or a grid square.".format(text))
    return float(data[0]["lat"]), float(data[0]["lon"]), text


# ------------------------------------------------------------------- run ---

def log_error(context):
    try:
        with open(data_path("errors.log"), "a") as f:
            f.write("[{}] {}\n{}\n".format(utc_iso(), context, traceback.format_exc()))
    except OSError:
        pass


def run(render, cache_seconds=0):
    """
    Entry point for every page. render() returns micron text.

    NomadNet discards stderr, so failures are logged to DATA_DIR/errors.log
    and the visitor gets a short error page instead of a blank one.
    """
    try:
        body = render()
    except Exception:
        log_error("page {} failed".format(os.path.basename(sys.argv[0])))
        body = "\n".join([
            heading("Error"),
            "Something went wrong building this page. It has been logged.",
            nav(),
        ])
    sys.stdout.write("#!c={}\n".format(cache_seconds))
    sys.stdout.write(body.rstrip() + "\n")


# ---------------------------------------------------------- action tokens ---
# A page on another node can link to <this node>:/page/sysop.mu`a=rmfile|x=3.
# If the visitor's client identifies on connect, that link would run with
# their identity (cross-node request forgery). So every link or submit that
# changes something carries k=<token>: an HMAC under the node secret over the
# account identity, the action, its target and a time window. The page checks
# it before acting. Other nodes can't compute it, and it is useless to anyone
# but the identity it was made for.

TOKEN_VAR = "k"
TOKEN_WINDOW = 4 * 3600    # a token works for the rest of its window plus one more
TOKEN_EXPIRED = "That link has expired or came from another page. Nothing was changed; try again."


def _action_mac(ident, action, target, window):
    import hashlib
    import hmac
    msg = "act:{}:{}:{}:{}".format(ident, action, target, window).encode()
    return hmac.new(_secret(), msg, hashlib.sha256).hexdigest()[:20]


def action_token(action, target="", ident=None, now=None):
    """Token for one state-changing action by ident (default: the visitor's
    account) on target. '' when there is no identity."""
    ident = identity() if ident is None else ident
    if not ident:
        return ""
    window = int((time.time() if now is None else now) // TOKEN_WINDOW)
    return _action_mac(ident, action, str(target), window)


def token_vars(action, target="", ident=None):
    """{TOKEN_VAR: token}, to splat into link()/submit() variables."""
    return {TOKEN_VAR: action_token(action, target, ident)}


def token_ok(action, target="", ident=None, token=None, now=None):
    """True if the request carries a valid token for this action and target.
    token defaults to the k link variable; the current and previous windows
    are accepted."""
    import hmac
    ident = identity() if ident is None else ident
    token = var(TOKEN_VAR) if token is None else token
    if not ident or not re.fullmatch(r"[0-9a-f]{20}", token or ""):
        return False
    window = int((time.time() if now is None else now) // TOKEN_WINDOW)
    return any(hmac.compare_digest(token, _action_mac(ident, action, str(target), w))
               for w in (window, window - 1))
