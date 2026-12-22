#!/usr/bin/env python3
"""
NODES: a shared directory of NomadNet node addresses.

Any registered, unmuted identity can add a node (or a page on one) under a
category. Starring an entry is both a vote and a bookmark: entries sort by
stars, and "My stars" lists what you starred. The LXMF daemon records node
announces it hears (bbs.db node_seen), which gives each entry a "last heard"
time and feeds the "Recently heard" list that new entries are added from.
Sysops can separately report a page they just opened. No automatic requests.

A listing has one to three categories (bbs.db node_categories, managed by
sysops on the Sysop page) and shows under each. Authors can edit or delete
their own entries (a muted author can't edit); sysops can edit or delete any.

Version: 1.8
Author: Brad Brown Jr (KC1JMH)
"""

import os
import re
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import bbs  # noqa: E402
import rnsapps as ra  # noqa: E402

VERSION = "1.8"
PAGE = "nodes"
PER_PAGE = 10
ADD_INTERVAL = 60          # seconds between new entries per identity
HEARD_DAYS = 7
CONFIRM_INTERVAL = 24 * 3600  # per listing
MAX_NAME = 40
MAX_DESC = 120
DEFAULT_PATH = "/page/index.mu"

HASH_RE = re.compile(r"^[0-9a-f]{32}$")
PATH_RE = re.compile(r"^/(page|file)/[A-Za-z0-9_.\-/]{1,100}$")


def find_cat(conn, text):
    """A category row from a link variable: its id, or (older links) its name."""
    text = ra.unquote(text).strip()
    if not text:
        return None
    if text.isdigit():
        row = conn.execute("SELECT id, name FROM node_categories WHERE id=?", (int(text),)).fetchone()
        if row:
            return row
    return conn.execute("SELECT id, name FROM node_categories WHERE name=?", (text,)).fetchone()


def checked_categories(conn):
    """Ids of the category boxes ticked in the submitted form (one field per box)."""
    return [r["id"] for r in bbs.node_categories(conn) if ra.field("cat_{}".format(r["id"]))]


def category_boxes(conn, checked):
    """One checkbox per line, so a phone screen shows them all."""
    return [ra.checkbox("cat_{}".format(r["id"]), r["name"], r["id"] in checked) for r in bbs.node_categories(conn)]


def category_fields(conn):
    return "|".join("cat_{}".format(r["id"]) for r in bbs.node_categories(conn))


# ----------------------------------------------------------------- parsing ---

def parse_address(text, path_text=""):
    """
    Accepts '<hash>', 'hash', 'hash:/page/x.mu' or a pasted micron link target.
    Returns (hash, path) or raises ValueError with a visitor-friendly message.
    """
    text = text.strip().strip("<>").lower()
    path = path_text.strip()
    if ":" in text:
        text, _, tail = text.partition(":")
        if not path:
            path = tail
        text = text.strip("<>")
    if not HASH_RE.match(text):
        raise ValueError("The node address must be 32 hex characters.")
    path = path or DEFAULT_PATH
    if not path.startswith("/"):
        path = "/page/" + path
    if path.startswith("/page/") and not path.endswith(".mu") and "." not in path.rsplit("/", 1)[-1]:
        path += ".mu"
    if not PATH_RE.match(path) or ".." in path:
        raise ValueError("Page path should look like /page/index.mu.")
    return text, path


# ----------------------------------------------------------------- output ---

def remote_link(label, h, path):
    """Link to a page on another node. h and path are validated before storage."""
    return "`F{}`_`[{}`{}:{}]`_`f".format(ra.C_LINK, ra.link_label(label), h, path)


def short_hash(h):
    return "<{}..{}>".format(h[:6], h[-4:])


def heard_text(ts):
    return "heard " + ra.age_text(ts) if ts else "not heard yet"


def entry_lines(r, ident, back):
    """Two short lines per entry (phone screens fit about 36 columns)."""
    star = ra.color("*{}".format(r["stars"]), ra.C_HEAD) if r["stars"] else ra.dim("*0")
    mine = ra.color(" (starred)", ra.C_OK) if ident and r["starred"] else ""
    line1 = "{} {}{}".format(remote_link(r["name"], r["hash"], r["path"]), star, mine)
    desc = r["description"] or ""
    if len(desc) > 60:
        desc = desc[:57] + "..."
    info = [ra.dim(desc)] if desc else []
    info.append(ra.dim(heard_text(r["last_seen"])))
    if r["last_confirmed"]:
        info.append(ra.dim("sysop reached " + ra.age_text(r["last_confirmed"])))
    info.append(ra.link("info", PAGE, v="entry", id=r["id"], b=back))
    return [line1, "  " + "  ".join(info)]


def pager(view, page, pages, **extra):
    items = []
    if page > 1:
        items.append(ra.link("< Prev", PAGE, v=view, p=page - 1, **extra))
    if page < pages:
        items.append(ra.link("Next >", PAGE, v=view, p=page + 1, **extra))
    return items


# ---------------------------------------------------------------- queries ---

ENTRY_SQL = """
SELECT n.*, (SELECT COUNT(*) FROM node_stars s WHERE s.node_id = n.id) AS stars,
       (SELECT 1 FROM node_stars s WHERE s.node_id = n.id AND s.identity = ?) AS starred,
       (SELECT last_seen FROM node_seen w WHERE w.hash = n.hash) AS last_seen
FROM nodes n
"""


def entries(conn, ident, where="", params=(), order="stars DESC, n.name COLLATE NOCASE", limit=None, offset=0):
    sql = ENTRY_SQL + (" WHERE " + where if where else "") + " ORDER BY " + order
    if limit:
        sql += " LIMIT {} OFFSET {}".format(int(limit), int(offset))
    return conn.execute(sql, (ident or "",) + tuple(params)).fetchall()


def count(conn, where="", params=()):
    return conn.execute("SELECT COUNT(*) FROM nodes n" + (" WHERE " + where if where else ""), params).fetchone()[0]


# ---------------------------------------------------------------- actions ---

def announced_name(conn, h):
    """The name a node announces, cut at a word to fit MAX_NAME ('' if not heard)."""
    row = conn.execute("SELECT name FROM node_seen WHERE hash=?", (h,)).fetchone() if h else None
    name = " ".join(((row["name"] if row else "") or "").split())
    if len(name) > MAX_NAME:
        cut = name[:MAX_NAME + 1].rsplit(" ", 1)[0]
        name = cut if len(cut) <= MAX_NAME else name[:MAX_NAME]
        name = name.rstrip(" |-:,")
    return name


def category_error(cat_ids):
    if not 1 <= len(cat_ids) <= bbs.MAX_NODE_CATEGORIES:
        return "Pick 1 to {} categories.".format(bbs.MAX_NODE_CATEGORIES)
    return ""


def add_entry(conn, ident, cat_ids, addr, path, name, desc):
    ok, why = bbs.can_write(conn, ident)
    if not ok:
        return False, why, None
    cat_ids = [i for i in dict.fromkeys(cat_ids) if conn.execute("SELECT 1 FROM node_categories WHERE id=?", (i,)).fetchone()]
    if category_error(cat_ids):
        return False, category_error(cat_ids), None
    try:
        h, path = parse_address(addr, path)
    except ValueError as e:
        return False, str(e), None
    name = " ".join(name.split())
    desc = " ".join(desc.split())
    if not name:
        name = announced_name(conn, h)
        if len(name) < 2:
            return False, "We haven't heard a name from that node. Type one in.", None
    if len(name) < 2 or len(name) > MAX_NAME:
        return False, "Name must be 2-{} characters.".format(MAX_NAME), None
    if len(desc) > MAX_DESC:
        return False, "Description is limited to {} characters.".format(MAX_DESC), None
    with bbs.tx(conn):
        dup = conn.execute("SELECT id FROM nodes WHERE hash=? AND path=?", (h, path)).fetchone()
        if dup:
            return False, "That address is already listed.", dup["id"]
        if not ra.is_sysop(ident) and not bbs.rate_ok(conn, "nodes", "author", ident, ADD_INTERVAL):
            return False, "Slow down - one new entry per {} seconds.".format(ADD_INTERVAL), None
        cur = conn.execute(
            "INSERT INTO nodes (hash, path, name, description, author, created) VALUES (?,?,?,?,?,?)",
            (h, path, name, desc, ident, bbs.now()))
        new_id = cur.lastrowid
        bbs.set_node_categories(conn, new_id, cat_ids)
        conn.execute("INSERT OR IGNORE INTO node_stars VALUES (?,?,?)", (ident, new_id, bbs.now()))
    return True, "Added.", new_id


def can_edit(conn, ident, row):
    """(ok, why): the author while allowed to write, or a sysop."""
    if not ident:
        return False, "Identify to this node to edit entries."
    if ra.is_sysop(ident):
        return True, ""
    if row["author"] != ident:
        return False, "You can only edit entries you added."
    return bbs.can_write(conn, ident)


def save_edit(conn, ident, node_id, name, desc, cat_ids):
    """Change name, description and categories. Stars, author, created, id and address stay."""
    name = " ".join(name.split())
    desc = " ".join(desc.split())
    with bbs.tx(conn):
        row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
        if not row:
            return False, "That entry is gone."
        ok, why = can_edit(conn, ident, row)
        if not ok:
            return False, why
        if len(name) < 2 or len(name) > MAX_NAME:
            return False, "Name must be 2-{} characters.".format(MAX_NAME)
        if len(desc) > MAX_DESC:
            return False, "Description is limited to {} characters.".format(MAX_DESC)
        cat_ids = [i for i in dict.fromkeys(cat_ids) if conn.execute("SELECT 1 FROM node_categories WHERE id=?", (i,)).fetchone()]
        if category_error(cat_ids):
            return False, category_error(cat_ids)
        conn.execute("UPDATE nodes SET name=?, description=? WHERE id=?", (name, desc, node_id))
        bbs.set_node_categories(conn, node_id, cat_ids)
    return True, "Saved."


def confirmation_target(row):
    # SQLite can reuse the id of a deleted listing.
    return "{}:{}:{}".format(row["id"], row["hash"], row["path"])


def confirm_visit(conn, ident, node_id):
    """Record a sysop's explicit report without requesting the listed page."""
    if not ident or not ra.is_sysop(ident):
        return False, "Only a sysop can confirm a visit."
    with bbs.tx(conn):
        row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
        if not row or not row["path"].startswith("/page/"):
            return False, "No such page."
        if not ra.token_ok("node-reached", confirmation_target(row)):
            return False, ra.TOKEN_EXPIRED
        now = bbs.now()
        if row["last_confirmed"] and now - row["last_confirmed"] < CONFIRM_INTERVAL:
            return False, "Already confirmed in the last 24 hours."
        # One shared cooldown avoids storing which sysop visited which page.
        if conn.execute("SELECT 1 FROM nodes WHERE last_confirmed > ? LIMIT 1", (now - 30,)).fetchone():
            return False, "Wait 30 seconds between confirmations."
        conn.execute("UPDATE nodes SET last_confirmed=? WHERE id=?", (now, node_id))
    return True, "Visit confirmed."


def toggle_star(conn, ident, node_id, on):
    if not ident:
        return False, "Identify to this node to star entries."
    if not ra.handle_for(ident):
        return False, "Register a handle first."
    with bbs.tx(conn):
        if not conn.execute("SELECT 1 FROM nodes WHERE id=?", (node_id,)).fetchone():
            return False, "That entry is gone."
        if on:
            conn.execute("INSERT OR IGNORE INTO node_stars VALUES (?,?,?)", (ident, node_id, bbs.now()))
        else:
            conn.execute("DELETE FROM node_stars WHERE identity=? AND node_id=?", (ident, node_id))
    return True, "Starred." if on else "Star removed."


def delete_entry(conn, ident, node_id):
    row = conn.execute("SELECT author FROM nodes WHERE id=?", (node_id,)).fetchone()
    if not row:
        return False, "That entry is already gone."
    if row["author"] != ident and not ra.is_sysop(ident):
        return False, "You can only delete entries you added."
    with bbs.tx(conn):
        conn.execute("DELETE FROM nodes WHERE id=?", (node_id,))
    return True, "Deleted."


# ------------------------------------------------------------------ views ---

def note_line(ok, note):
    return [ra.color(note, ra.C_OK if ok else ra.C_WARN), ""] if note else []


def home_view(conn, ident, note=()):
    out = [ra.heading("Node directory")] + list(note)
    out.append(ra.dim("NomadNet nodes and pages, added by visitors. Star the ones you like."))
    out.append("")
    for cat in bbs.node_categories(conn):
        out.append("{} {}".format(ra.link(cat["name"], PAGE, v="cat", c=cat["id"]), ra.dim("({})".format(cat["n"]))))
    out += ["", ra.heading("Most starred", 2)]
    top = entries(conn, ident, limit=5)
    if not top:
        out.append("Nothing listed yet. Add the first node!")
    for r in top:
        out += entry_lines(r, ident, "home")
    links = [ra.link("Add a node", PAGE, v="add"), ra.link("Recently heard", PAGE, v="heard")]
    if ra.is_sysop(ident):
        links.insert(1, ra.link("Manage categories", "sysop", v="cats"))
    if ident:
        links.insert(0, ra.link("My stars", PAGE, v="mine"))
    else:
        out += ["", ra.dim("Identify to this node to add or star entries.")]
    return "\n".join(out + ["", "  ".join(links), ra.nav()])


def list_view(conn, ident, title, view, where, params, extra, empty, note=(), tools=()):
    total = count(conn, where, params)
    pages = max((total + PER_PAGE - 1) // PER_PAGE, 1)
    page = min(max(ra.int_var("p", 1), 1), pages)
    out = [ra.heading(title)] + list(note)
    rows = entries(conn, ident, where, params, limit=PER_PAGE, offset=(page - 1) * PER_PAGE)
    if not rows:
        out.append(empty)
    back = "{}:{}".format(view, extra.get("c", ""))
    for r in rows:
        out += entry_lines(r, ident, back)
    out += ["", ra.dim("{} entr{}, page {} of {}".format(total, "y" if total == 1 else "ies", page, pages))]
    out += tools
    nav = pager(view, page, pages, **extra) + [("Directory", PAGE)]
    return "\n".join(out + [ra.nav(*nav)])


def entry_view(conn, ident, node_id, note=()):
    rows = entries(conn, ident, "n.id=?", (node_id,))
    if not rows:
        return "\n".join([ra.heading("Node directory")] + list(note) + ["That entry is gone.", ra.nav(("Directory", PAGE))])
    r = rows[0]
    seen = conn.execute("SELECT name FROM node_seen WHERE hash=?", (r["hash"],)).fetchone()
    out = [ra.heading(r["name"])] + list(note)
    out.append(remote_link("Open " + r["path"], r["hash"], r["path"]))
    out.append("")
    if r["description"]:
        out += [ra.esc(r["description"]), ""]
    out.append("Address  : {}".format(ra.esc(r["hash"])))
    out.append("Listed in: {}".format("  ".join(ra.link(c["name"], PAGE, v="cat", c=c["id"]) for c in bbs.categories_of(conn, r["id"]))))
    out.append("Stars    : {}".format(r["stars"]))
    heard = ra.age_text(r["last_seen"]) if r["last_seen"] else "not heard yet"
    out.append("Last heard (announce): " + heard)
    if r["path"].startswith("/page/"):
        reached = ra.age_text(r["last_confirmed"]) if r["last_confirmed"] else "no report"
        out.append("Last reached (sysop): " + reached)
        out.append(ra.dim("Reports describe past visits only."))
    if seen and seen["name"] and seen["name"] != r["name"]:
        out.append("Announces as: {}".format(ra.esc(seen["name"])))
    out.append("Added by : {} {}".format(bbs.who(r["author"]),
                                         ra.dim(time.strftime("%Y-%m-%d", time.gmtime(r["created"] or 0)))))
    actions = []
    back = ra.var("b")
    can_delete = bool(ident) and (r["author"] == ident or ra.is_sysop(ident))
    if ident:
        if r["starred"]:
            actions.append(ra.link("Unstar", PAGE, v="entry", a="unstar", id=r["id"], b=back, **ra.token_vars("node-star", r["id"])))
        else:
            actions.append(ra.link("Star it", PAGE, v="entry", a="star", id=r["id"], b=back, **ra.token_vars("node-star", r["id"])))
        if can_edit(conn, ident, r)[0]:
            actions.append(ra.link("Edit", PAGE, v="edit", id=r["id"], b=back))
        if can_delete:
            actions.append(ra.link("Delete", PAGE, v="entry", a="del", id=r["id"], b=back))
    if actions:
        out += ["", "  ".join(actions)]
    if (ident and ra.is_sysop(ident) and r["path"].startswith("/page/")
            and (not r["last_confirmed"] or bbs.now() - r["last_confirmed"] >= CONFIRM_INTERVAL)):
        out += ["", "Only if you just opened this page:",
                ra.link("Confirm my visit", PAGE, v="entry", a="reached", id=node_id, b=back,
                        **ra.token_vars("node-reached", confirmation_target(r)))]
    if can_delete and ra.var("a") == "del" and not ra.var("ok"):
        out += ["", ra.color("Delete this entry? ", ra.C_WARN)
                + ra.link("Yes, delete", PAGE, v="entry", a="del", id=r["id"], ok=1, **ra.token_vars("node-del", r["id"]))]
    return "\n".join(out + [ra.nav(*back_nav(conn))])


def back_nav(conn):
    back = ra.var("b")
    view, _, cat = back.partition(":")
    items = []
    found = find_cat(conn, cat) if view == "cat" else None
    if found:
        items.append(ra.link(found["name"], PAGE, v="cat", c=found["id"]))
    elif view in ("mine", "heard"):
        items.append(ra.link("My stars" if view == "mine" else "Recently heard", PAGE, v=view))
    items.append(ra.link("Directory", PAGE))
    return items


def heard_view(conn, ident):
    since = bbs.now() - HEARD_DAYS * 86400
    total = conn.execute("SELECT COUNT(*) FROM node_seen WHERE last_seen >= ?", (since,)).fetchone()[0]
    pages = max((total + PER_PAGE - 1) // PER_PAGE, 1)
    page = min(max(ra.int_var("p", 1), 1), pages)
    rows = conn.execute(
        "SELECT w.*, (SELECT MIN(id) FROM nodes n WHERE n.hash = w.hash) AS listed "
        "FROM node_seen w WHERE last_seen >= ? ORDER BY last_seen DESC LIMIT ? OFFSET ?",
        (since, PER_PAGE, (page - 1) * PER_PAGE)).fetchall()
    out = [ra.heading("Recently heard"),
           ra.dim("Nodes this node heard announce in the last {} days.".format(HEARD_DAYS)), ""]
    if not rows:
        out.append("No announces recorded yet.")
    for r in rows:
        name = r["name"] or short_hash(r["hash"])
        line = "{} {}".format(remote_link(name, r["hash"], DEFAULT_PATH), ra.dim(ra.age_text(r["last_seen"])))
        if r["listed"]:
            line += "  " + ra.link("listed", PAGE, v="entry", id=r["listed"], b="heard:")
        elif ident:
            line += "  " + ra.link("add", PAGE, v="add", h=r["hash"])
        out.append(line)
    out += ["", ra.dim("{} node{}, page {} of {}".format(total, "" if total == 1 else "s", page, pages))]
    return "\n".join(out + [ra.nav(*(pager("heard", page, pages) + [("Directory", PAGE)]))])


def add_view(conn, ident, note=()):
    out = [ra.heading("Add a node")] + list(note)
    ok, why = bbs.can_write(conn, ident)
    if not ok:
        reg = ["", ra.link("Register", "register")] if ident and not ra.handle_for(ident) else []
        return "\n".join(out + [ra.color(why, ra.C_WARN)] + reg + [ra.nav(("Directory", PAGE))])
    h = ra.var("h").lower()
    h = h if HASH_RE.match(h) else ""
    if ra.var("a") == "save":
        checked = checked_categories(conn)      # redisplay after an error: keep what was ticked
    else:
        pre = find_cat(conn, ra.var("c"))
        checked = [pre["id"]] if pre else []
    name = ra.field("name") or announced_name(conn, h)
    out += [
        "Node address (32 hex):",
        ra.input_field("addr", 34, ra.field("addr") or h),
        "Page (blank = {}):".format(DEFAULT_PATH),
        ra.input_field("path", 34, ra.field("path")),
        "Name (max {}):".format(MAX_NAME),
        ra.input_field("name", 34, name[:MAX_NAME]),
        "Description (optional, max {}):".format(MAX_DESC),
        ra.input_field("desc", 34, ra.field("desc")),
        "Categories (pick 1 to {}):".format(bbs.MAX_NODE_CATEGORIES),
    ] + category_boxes(conn, checked) + [
        "",
        ra.submit("Add to directory", PAGE, "addr|path|name|desc|" + category_fields(conn), v="add", a="save", **ra.token_vars("node-save")),
        "",
        ra.dim("The address is the node's destination hash, found in your client's announce list. Leave the name blank to use the announced name."),
    ]
    return "\n".join(out + [ra.nav(("Directory", PAGE))])


def edit_view(conn, ident, node_id, note=()):
    row = conn.execute("SELECT * FROM nodes WHERE id=?", (node_id,)).fetchone()
    out = [ra.heading("Edit listing")] + list(note)
    if not row:
        return "\n".join(out + ["That entry is gone.", ra.nav(("Directory", PAGE))])
    ok, why = can_edit(conn, ident, row)
    back = ra.link("Back to entry", PAGE, v="entry", id=node_id, b=ra.var("b"))
    if not ok:
        return "\n".join(out + [ra.color(why, ra.C_WARN), ra.nav(back, ("Directory", PAGE))])
    if ra.var("a") == "save":
        name, desc, checked = ra.field("name"), ra.field("desc"), checked_categories(conn)
    else:
        name, desc = row["name"], row["description"]
        checked = [c["id"] for c in bbs.categories_of(conn, node_id)]
    out += [
        "Name (max {}):".format(MAX_NAME),
        ra.input_field("name", 34, name[:MAX_NAME]),
        "Description (optional, max {}):".format(MAX_DESC),
        ra.input_field("desc", 34, desc),
        "Categories (pick 1 to {}):".format(bbs.MAX_NODE_CATEGORIES),
    ] + category_boxes(conn, checked) + [
        "",
        ra.submit("Save", PAGE, "name|desc|" + category_fields(conn), v="edit", a="save", id=node_id, b=ra.var("b"),
                  **ra.token_vars("node-edit", node_id)),
        "",
        ra.dim("The address and page can't be changed."),
    ]
    return "\n".join(out + [ra.nav(back, ("Directory", PAGE))])


# ----------------------------------------------------------------- render ---

def render():
    ident = ra.identity()
    view, action = ra.var("v"), ra.var("a")
    conn = bbs.connect()

    if view == "add":
        if action == "save" and not ra.token_ok("node-save"):
            return add_view(conn, ident, note_line(False, ra.TOKEN_EXPIRED))
        if action == "save":
            ok, msg, new_id = add_entry(conn, ident, checked_categories(conn), ra.field("addr"),
                                        ra.field("path"), ra.field("name"), ra.field("desc"))
            if new_id:
                return entry_view(conn, ident, new_id, note_line(ok, msg))
            return add_view(conn, ident, note_line(ok, msg))
        return add_view(conn, ident)

    if view == "edit":
        node_id = ra.int_var("id")
        if action == "save" and not ra.token_ok("node-edit", node_id):
            return edit_view(conn, ident, node_id, note_line(False, ra.TOKEN_EXPIRED))
        if action == "save":
            ok, msg = save_edit(conn, ident, node_id, ra.field("name"), ra.field("desc"), checked_categories(conn))
            if ok:
                return entry_view(conn, ident, node_id, note_line(ok, msg))
            return edit_view(conn, ident, node_id, note_line(ok, msg))
        return edit_view(conn, ident, node_id)

    if view == "entry":
        node_id = ra.int_var("id")
        note = []
        if action == "reached":
            note = note_line(*confirm_visit(conn, ident, node_id))
        elif action in ("star", "unstar"):
            if ident and not ra.token_ok("node-star", node_id):
                note = note_line(False, ra.TOKEN_EXPIRED)
            else:
                note = note_line(*toggle_star(conn, ident, node_id, action == "star"))
        elif action == "del" and ra.var("ok") and not ra.token_ok("node-del", node_id):
            note = note_line(False, ra.TOKEN_EXPIRED)
        elif action == "del" and ra.var("ok"):
            ok, msg = delete_entry(conn, ident, node_id) if ident else (False, "Identify first.")
            if ok:
                return home_view(conn, ident, note_line(ok, msg))
            note = note_line(ok, msg)
        return entry_view(conn, ident, node_id, note)

    if view == "cat":
        cat = find_cat(conn, ra.var("c"))
        if not cat:
            return home_view(conn, ident, note_line(False, "No such category."))
        where = "n.id IN (SELECT node_id FROM node_category_links WHERE category_id=?)"
        return list_view(conn, ident, cat["name"], "cat", where, (cat["id"],), {"c": cat["id"]},
                         "Nothing in this category yet. " + ra.link("Add one", PAGE, v="add", c=cat["id"]),
                         tools=ra.sysop_links(ident, ("Manage this category", {"v": "cat", "g": cat["id"]})))

    if view == "mine":
        if not ident:
            return "\n".join([ra.heading("My stars"), "Identify to this node to see your stars.", ra.nav(("Directory", PAGE))])
        return list_view(conn, ident, "My stars", "mine",
                         "n.id IN (SELECT node_id FROM node_stars WHERE identity=?)", (ident,), {},
                         "You haven't starred anything yet.")

    if view == "heard":
        return heard_view(conn, ident)

    return home_view(conn, ident)


if __name__ == "__main__":
    ra.run(render)
