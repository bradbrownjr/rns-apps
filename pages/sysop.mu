#!/usr/bin/env python3
"""
Sysop tools: message boards, file areas, node categories, mutes, users.

Sysops are the identities listed under "sysops" in /data/apps/config.json.
RNS verifies an identity cryptographically (the client signs with its
private key when it identifies), so this check can't be spoofed by choosing
a handle or sending variables: only a holder of that identity's key passes.

Every action link carries an action token (see rnsapps.token_ok), so a page
on another node can't make a sysop's client run one. Deleting asks first.

Version: 1.3
Author: Brad Brown Jr (KC1JMH)
"""

import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import bbs  # noqa: E402
import rnsapps as ra  # noqa: E402

VERSION = "1.3"
USERS_PER_PAGE = 12
CONFIRM = ("delboard", "rmfile", "delarea", "reject", "delcat")


def tok(action, target=""):
    return ra.token_vars(action, target)


def menu(conn, note=""):
    count = lambda sql: conn.execute(sql).fetchone()[0]  # noqa: E731
    out = [ra.heading("Sysop")]
    if note:
        out += [ra.color(note, ra.C_OK), ""]
    out += [ra.dim("{} boards, {} threads, {} posts, {} mail, {} users, {} muted".format(
        count("SELECT COUNT(*) FROM boards"), count("SELECT COUNT(*) FROM threads"),
        count("SELECT COUNT(*) FROM posts WHERE deleted=0"), count("SELECT COUNT(*) FROM mail"),
        len(ra.users()), count("SELECT COUNT(*) FROM mutes"))), "",
        ra.link("Boards", "sysop", v="boards"), ra.link("File areas", "sysop", v="areas"),
        ra.link("Node categories", "sysop", v="cats"),
        ra.link("Pending uploads ({})".format(count("SELECT COUNT(*) FROM uploads WHERE status='pending'")), "sysop", v="pending"),
        ra.link("Import from incoming folder", "sysop", v="incoming"),
        ra.link("Users", "sysop", v="users"), ra.link("Muted", "sysop", v="mutes"),
        "", ra.link("Forms submitted", "forms", a="outbox"), ra.nav()]
    return out


def boards_view(conn, note=""):
    out = [ra.heading("Boards")]
    if note:
        out += [ra.color(note, ra.C_OK)]
    out.append("")
    for b in conn.execute("SELECT * FROM boards ORDER BY sort, id"):
        flags = "".join([" ro" if b["readonly"] else "", " locked" if b["locked"] else "", " hidden" if b["hidden"] else ""])
        out.append("{} {}".format(ra.link(b["name"], "sysop", v="board", b=b["id"]), ra.dim(flags.strip())))
    out += ["", ra.heading("New board", 2), ra.dim("Name"), ra.input_field("name", 30, ""), ra.dim("Description"),
            ra.input_field("desc", 50, ""), ra.submit("Create board", "sysop", "name|desc", a="newboard", v="boards", **tok("newboard"))]
    return out + [ra.nav(("Sysop", "sysop"))]


def board_view(conn, board_id, note=""):
    b = conn.execute("SELECT * FROM boards WHERE id=?", (board_id,)).fetchone()
    if not b:
        return boards_view(conn, "No such board.")
    threads = conn.execute("SELECT COUNT(*) FROM threads WHERE board_id=?", (board_id,)).fetchone()[0]
    out = [ra.heading(b["name"])]
    if note:
        out.append(ra.color(note, ra.C_OK))
    out += [ra.dim("{} threads. Order {}.".format(threads, b["sort"])), "",
            ra.dim("Name"), ra.input_field("name", 30, b["name"]), ra.dim("Description"), ra.input_field("desc", 50, b["description"]),
            ra.submit("Save", "sysop", "name|desc", a="rename", v="board", b=board_id, **tok("rename", board_id)), ""]
    for col, label in (("readonly", "Read-only (only sysops post)"), ("locked", "Locked (nobody posts)"), ("hidden", "Hidden from non-sysops")):
        out.append("{}  {}".format(ra.bold("[x]") if b[col] else "[ ]",
                                   ra.link(label, "sysop", a="toggle", col=col, v="board", b=board_id, **tok("toggle", board_id))))
    out += ["", ra.link("Move up", "sysop", a="up", v="boards", b=board_id, **tok("up", board_id)), "  ",
            ra.link("Move down", "sysop", a="down", v="boards", b=board_id, **tok("down", board_id))]
    if threads == 0:
        out += ["", ra.link("Delete board", "sysop", a="delboard", v="boards", b=board_id)]
    else:
        out += ["", ra.dim("Only empty boards can be deleted. Hide it instead.")]
    return out + [ra.nav(ra.link("Boards", "sysop", v="boards"))]


def note_lines(note, bad):
    return [ra.color(note, ra.C_WARN if bad else ra.C_OK), ""] if note else [""]


def cats_view(conn, note="", bad=False):
    out = [ra.heading("Node categories")] + note_lines(note, bad)
    for c in bbs.node_categories(conn):
        out.append("{} {}".format(ra.link(c["name"], "sysop", v="cat", g=c["id"]), ra.dim("({})".format(c["n"]))))
    out += ["", ra.heading("New category", 2), ra.dim("Name (max {})".format(bbs.MAX_CATEGORY)), ra.input_field("name", 24, ""),
            ra.submit("Add category", "sysop", "name", a="newcat", v="cats", **tok("newcat"))]
    return out + [ra.nav(("Sysop", "sysop"))]


def cat_view(conn, gid, note="", bad=False):
    c = next((r for r in bbs.node_categories(conn) if r["id"] == gid), None)
    if not c:
        return cats_view(conn, "No such category.", True)
    out = [ra.heading(c["name"])] + note_lines(note, bad)
    out += [ra.dim("{} listing{}.".format(c["n"], "" if c["n"] == 1 else "s")), "",
            ra.dim("Name (max {})".format(bbs.MAX_CATEGORY)), ra.input_field("name", 24, c["name"]),
            ra.submit("Save", "sysop", "name", a="renamecat", v="cat", g=gid, **tok("renamecat", gid)), "",
            ra.link("Move up", "sysop", a="upcat", v="cats", g=gid, **tok("upcat", gid)) + "  "
            + ra.link("Move down", "sysop", a="downcat", v="cats", g=gid, **tok("downcat", gid)), "",
            ra.link("Delete category", "sysop", a="delcat", v="cats", g=gid),
            ra.dim("Listings keep their other categories. A category can't be deleted while a listing has only it.")]
    return out + [ra.nav(ra.link("Node categories", "sysop", v="cats"))]


def areas_view(conn, note=""):
    out = [ra.heading("File areas")]
    if note:
        out.append(ra.color(note, ra.C_OK))
    out.append("")
    hidden = bbs.hidden_area_ids(conn)
    for r, depth in bbs.area_tree(conn, True):
        flag = " hidden" if r["hidden"] else (" hidden (parent)" if r["id"] in hidden else "")
        out.append("  " * depth + ra.link(r["name"], "sysop", v="area", f=r["id"]) + ra.dim("  {} files{}".format(
            conn.execute("SELECT COUNT(*) FROM files WHERE area_id=?", (r["id"],)).fetchone()[0], flag)))
    out += ["", ra.heading("New area", 2), ra.dim("Name"), ra.input_field("name", 30, ""), ra.dim("Description"), ra.input_field("desc", 50, ""),
            ra.dim("Parent area id (blank = top level)"), ra.input_field("parent", 6, ""),
            ra.submit("Create area", "sysop", "name|desc|parent", a="newarea", v="areas", **tok("newarea"))]
    return out + [ra.nav(("Sysop", "sysop"))]


def area_view(conn, fid, note=""):
    r = conn.execute("SELECT * FROM file_areas WHERE id=?", (fid,)).fetchone()
    if not r:
        return areas_view(conn, "No such area.")
    out = [ra.heading(r["name"]), ra.dim("Area id {}".format(fid))]
    if note:
        out.append(ra.color(note, ra.C_OK))
    out += ["", ra.dim("Name"), ra.input_field("name", 30, r["name"]), ra.dim("Description"), ra.input_field("desc", 50, r["description"]),
            ra.submit("Save", "sysop", "name|desc", a="renamearea", v="area", f=fid, **tok("renamearea", fid)), "",
            "{}  {}".format(ra.bold("[x]") if r["hidden"] else "[ ]",
                            ra.link("Hidden from non-sysops", "sysop", a="togglearea", v="area", f=fid, **tok("togglearea", fid)))]
    if not r["hidden"] and fid in bbs.hidden_area_ids(conn):
        out.append(ra.dim("A parent area is hidden, so this one is too."))
    out.append("")
    for f in conn.execute("SELECT * FROM files WHERE area_id=? ORDER BY created DESC", (fid,)):
        out.append("{} {}".format(ra.esc(f["title"]), ra.link("remove", "sysop", a="rmfile", v="area", f=fid, x=f["id"])))
    empty = not conn.execute("SELECT 1 FROM files WHERE area_id=?", (fid,)).fetchone() and not conn.execute(
        "SELECT 1 FROM file_areas WHERE parent_id=?", (fid,)).fetchone()
    banned = {fid} | bbs.area_descendants(conn, fid)
    parent = r["parent_id"]
    out += ["", ra.heading("Move", 2), ra.dim("Now under: " + (" / ".join(n for _, n in bbs.area_path(conn, parent)) if parent else "top level"))]
    if parent:
        out.append(ra.link("Move to top level", "sysop", a="movearea", v="area", f=fid, to=0, **tok("movearea", fid)))
    for cand, depth in bbs.area_tree(conn, True):
        if cand["id"] not in banned and cand["id"] != parent:
            out.append("  " * depth + ra.link("Move under " + cand["name"], "sysop", a="movearea", v="area", f=fid, to=cand["id"],
                                              **tok("movearea", fid)))
    out += ["", ra.link("Delete area", "sysop", a="delarea", v="areas", f=fid) if empty else ra.dim("Only empty areas (no files or sub-areas) can be deleted.")]
    return out + [ra.nav(("Areas", "sysop"))]


def incoming_view(conn, fid, name, note=""):
    """Files dropped in <files>/incoming, filed into an area with a title."""
    out = [ra.heading("Import files")]
    if note:
        out.append(ra.color(note, ra.C_OK))
    folder = bbs.files_dir("incoming")
    names = sorted(n for n in os.listdir(folder) if os.path.isfile(os.path.join(folder, n)) and not n.startswith("."))
    if not names:
        return out + ["", "Nothing in the incoming folder.", ra.dim("Copy files into the incoming folder of the files directory."),
                      ra.nav(("Sysop", "sysop"))]
    if not name:
        out.append("")
        for n in names:
            out.append(ra.link(n, "sysop", v="incoming", n=ra.quote(n)) + ra.dim("  " + bbs.human_size(os.path.getsize(os.path.join(folder, n)))))
        return out + [ra.nav(("Sysop", "sysop"))]
    out += ["", ra.esc(name), ra.dim("Choose an area:")]
    for r, depth in bbs.area_tree(conn, True):
        out.append("  " * depth + ra.submit("Import into {}".format(r["name"]), "sysop", "title|desc", a="import", v="areas",
                                            n=ra.quote(name), f=r["id"], **tok("import", name)))
    out += ["", ra.dim("Title"), ra.input_field("title", 40, name), ra.dim("Description"), ra.input_field("desc", 60, ""),
            ra.dim("(fill in title and description, then pick the area)")]
    return out + [ra.nav(("Sysop", "sysop"))]


def pending_view(conn, note=""):
    out = [ra.heading("Pending uploads")]
    if note:
        out.append(ra.color(note, ra.C_OK))
    rows = conn.execute("SELECT * FROM uploads WHERE status='pending' ORDER BY created").fetchall()
    out.append("")
    for u in rows:
        out.append(ra.link("{} ({})".format(u["orig_name"] or u["fname"], bbs.human_size(u["size"])), "sysop", v="upload", u=u["id"]))
        out.append(ra.dim("from {}  {}  scan: {}".format(ra.display_name(u["sender"]), ra.age_text(u["created"]), u["scan"] or "not needed")))
    if not rows:
        out.append("Nothing waiting.")
    return out + [ra.nav(("Sysop", "sysop"))]


def upload_view(conn, uid, note=""):
    u = conn.execute("SELECT * FROM uploads WHERE id=?", (uid,)).fetchone()
    if not u or u["status"] != "pending":
        return pending_view(conn, "No such pending upload.")
    out = [ra.heading(u["orig_name"] or u["fname"])]
    if note:
        out.append(ra.color(note, ra.C_WARN))
    out += [ra.dim("{}  from {}  scan: {}".format(bbs.human_size(u["size"]), ra.display_name(u["sender"]), u["scan"] or "not needed")),
            ra.dim("sha256 " + (u["sha256"] or "")[:32]), ""] + ra.paragraphs(u["note"]) + ["", ra.dim("Title"),
            ra.input_field("title", 40, u["orig_name"] or u["fname"]), ra.dim("Approve into area:")]
    for r, depth in bbs.area_tree(conn, True):
        out.append("  " * depth + ra.submit("Approve into {}".format(r["name"]), "sysop", "title", a="approve", v="pending", u=uid, f=r["id"],
                                            **tok("approve", uid)))
    out += ["", ra.dim("Reject reason (optional, sent to the uploader)"), ra.input_field("reason", 50, ""),
            ra.submit("Reject and delete", "sysop", "reason", a="reject", v="pending", u=uid)]
    return out + [ra.nav(("Pending", "sysop"))]


def users_view(conn, page, note=""):
    users = sorted(ra.users().items(), key=lambda kv: kv[1].get("handle", "").lower())
    muted = {r["identity"] for r in conn.execute("SELECT identity FROM mutes")}
    pages = max((len(users) + USERS_PER_PAGE - 1) // USERS_PER_PAGE, 1)
    page = min(max(page, 1), pages)
    out = [ra.heading("Users")]
    if note:
        out.append(ra.color(note, ra.C_OK))
    out.append("")
    for ident, rec in users[(page - 1) * USERS_PER_PAGE:page * USERS_PER_PAGE]:
        extra = " ".join(x for x in (rec.get("callsign"), rec.get("name"), rec.get("location"),
                                     "msgr " + rec["lxmf"][-1][:8] if rec.get("lxmf") else "") if x)
        state = ra.color(" [muted]", ra.C_WARN) if ident in muted else ""
        if ident in muted:
            action = ra.link("unmute", "sysop", a="unmute", i=ident, v="users", p=page, **tok("unmute", ident))
        elif ra.is_sysop(ident):
            action = ""
        else:
            action = ra.link("mute", "sysop", a="mute", i=ident, v="users", p=page, **tok("mute", ident))
        out.append("{}{}{}".format(ra.esc(rec.get("handle", "?")), ra.sysop_badge(ident), state) + ("  " + action if action else ""))
        out.append(ra.dim("{} {}".format(ident[:12], extra)[:100]))
    pager = []
    if page > 1:
        pager.append(ra.link("< Prev", "sysop", v="users", p=page - 1))
    if page < pages:
        pager.append(ra.link("Next >", "sysop", v="users", p=page + 1))
    return out + ["", ra.dim("Page {} of {}".format(page, pages)), ra.nav(*pager, ("Sysop", "sysop"))]


def mutes_view(conn, note=""):
    out = [ra.heading("Muted")]
    if note:
        out.append(ra.color(note, ra.C_OK))
    rows = conn.execute("SELECT * FROM mutes ORDER BY created DESC").fetchall()
    out.append("")
    for r in rows:
        out += ["{} {}".format(bbs.who(r["identity"]), ra.link("unmute", "sysop", a="unmute", i=r["identity"], v="mutes",
                                                               **tok("unmute", r["identity"]))),
                ra.dim((r["reason"] or "no reason")[:80])]
    if not rows:
        out.append("No one is muted.")
    out += ["", ra.dim("Mute by handle"), ra.input_field("handle", 20, ""), ra.dim("Reason"), ra.input_field("reason", 40, ""),
            ra.submit("Mute", "sysop", "handle|reason", a="mutehandle", v="mutes", **tok("mutehandle"))]
    return out + [ra.nav(("Sysop", "sysop"))]


def confirm_view(conn, a, bid, fid, uid):
    """'Are you sure?' page for a destructive action; the Yes link carries the token."""
    if a == "delcat":
        gid = ra.int_var("g", 0)
        c = next((r for r in bbs.node_categories(conn) if r["id"] == gid), None)
        if not c:
            return cats_view(conn, "No such category.", True)
        return [ra.heading("Delete category?"), ra.esc(c["name"]), ra.dim("{} listing{} in it.".format(c["n"], "" if c["n"] == 1 else "s")), "",
                ra.link("Yes, delete it", "sysop", a="delcat", v="cats", g=gid, ok=1, **tok("delcat", gid)),
                "  ", ra.link("No", "sysop", v="cat", g=gid), ra.nav()]
    if a == "delboard":
        b = conn.execute("SELECT name FROM boards WHERE id=?", (bid,)).fetchone()
        return [ra.heading("Delete board?"), ra.esc(b["name"] if b else "?"), "",
                ra.link("Yes, delete it", "sysop", a="delboard", v="boards", b=bid, ok=1, **tok("delboard", bid)),
                "  ", ra.link("No", "sysop", v="board", b=bid), ra.nav()]
    if a == "rmfile":
        x = ra.int_var("x", 0)
        f = conn.execute("SELECT title, fname FROM files WHERE id=?", (x,)).fetchone()
        if not f:
            return area_view(conn, fid, "That file is already gone.")
        return [ra.heading("Remove file?"), "{} {}".format(ra.esc(f["title"]), ra.dim(f["fname"])),
                "This deletes the file from disk.", "",
                ra.link("Yes, remove it", "sysop", a="rmfile", v="area", f=fid, x=x, ok=1, **tok("rmfile", x)),
                "  ", ra.link("No", "sysop", v="area", f=fid), ra.nav()]
    if a == "delarea":
        r = conn.execute("SELECT name FROM file_areas WHERE id=?", (fid,)).fetchone()
        return [ra.heading("Delete area?"), ra.esc(r["name"] if r else "?"), "",
                ra.link("Yes, delete it", "sysop", a="delarea", v="areas", f=fid, ok=1, **tok("delarea", fid)),
                "  ", ra.link("No", "sysop", v="area", f=fid), ra.nav()]
    # reject: carry the typed reason through the confirmation as a link variable
    u = conn.execute("SELECT * FROM uploads WHERE id=? AND status='pending'", (uid,)).fetchone()
    if not u:
        return pending_view(conn, "Already handled.")
    reason = ra.field("reason")[:200]
    return [ra.heading("Reject upload?"), ra.esc(u["orig_name"] or u["fname"]),
            ra.dim("Reason: " + (reason or "none")), "The file is deleted and the uploader is told.", "",
            ra.link("Yes, reject it", "sysop", a="reject", v="pending", u=uid, ok=1, why=ra.quote(reason), **tok("reject", uid)),
            "  ", ra.link("No", "sysop", v="upload", u=uid), ra.nav()]


def action_target(a, bid, fid, uid):
    """What an action's token is bound to."""
    if a in ("rename", "toggle", "up", "down", "delboard"):
        return bid
    if a in ("renamearea", "togglearea", "movearea", "delarea"):
        return fid
    if a in ("renamecat", "upcat", "downcat", "delcat"):
        return ra.int_var("g", 0)
    if a in ("approve", "reject"):
        return uid
    if a == "rmfile":
        return ra.int_var("x", 0)
    if a in ("mute", "unmute"):
        return ra.var("i")
    if a == "import":
        return ra.unquote(ra.var("n"))
    return ""


ACTIONS = ("newboard", "rename", "toggle", "up", "down", "delboard", "newarea", "renamearea", "togglearea", "movearea",
           "rmfile", "delarea", "import", "approve", "reject", "mute", "unmute", "mutehandle",
           "newcat", "renamecat", "upcat", "downcat", "delcat")


def mute(conn, target, reason=""):
    """Mute a registered, non-sysop account. Returns a note."""
    target = (target or "").lower()
    if not re.fullmatch(r"[0-9a-f]{32}", target):
        return "No such user."
    target = ra.canonical(target)
    if ra.is_sysop(target):
        return "Sysops can't be muted."
    if not ra.profile(target):
        return "No such user."
    conn.execute("INSERT OR REPLACE INTO mutes VALUES (?,?,?)", (target, reason[:80], bbs.now()))
    return "Muted."


def render():
    ident = ra.identity()
    if not ra.is_sysop(ident):
        return "\n".join([ra.heading("Sysop"), "Sysops only. This node recognizes sysops by their verified Reticulum identity.", ra.nav()])
    conn = bbs.connect()
    a, v = ra.var("a"), ra.var("v")
    bid, note = ra.int_var("b", 0), ""
    fid, uid = ra.int_var("f", 0), ra.int_var("u", 0)
    gid, bad = ra.int_var("g", 0), False

    if a in CONFIRM and not ra.var("ok"):
        if a != "delboard" or bid:
            return "\n".join(confirm_view(conn, a, bid, fid, uid))
        a = ""
    if a in ACTIONS and not ra.token_ok(a, action_target(a, bid, fid, uid)):
        note, a, bad = ra.TOKEN_EXPIRED, "", True

    if a == "newboard" and ra.field("name"):
        conn.execute("INSERT INTO boards (name, description, sort, created) VALUES (?,?,COALESCE((SELECT MAX(sort)+10 FROM boards),10),?)",
                     (ra.field("name")[:40], ra.field("desc")[:100], bbs.now()))
        note = "Board created."
    elif a == "rename" and bid and ra.field("name"):
        conn.execute("UPDATE boards SET name=?, description=? WHERE id=?", (ra.field("name")[:40], ra.field("desc")[:100], bid))
        note = "Saved."
    elif a == "toggle" and bid and ra.var("col") in ("readonly", "locked", "hidden"):
        conn.execute("UPDATE boards SET {0}=1-{0} WHERE id=?".format(ra.var("col")), (bid,))
        note = "Updated."
    elif a in ("up", "down") and bid:
        rows = conn.execute("SELECT id, sort FROM boards ORDER BY sort, id").fetchall()
        idx = next((n for n, r in enumerate(rows) if r["id"] == bid), None)
        swap = idx + (-1 if a == "up" else 1) if idx is not None else None
        if swap is not None and 0 <= swap < len(rows):
            order = [r["id"] for r in rows]
            order[idx], order[swap] = order[swap], order[idx]
            with bbs.tx(conn):
                for n, board_id in enumerate(order):
                    conn.execute("UPDATE boards SET sort=? WHERE id=?", ((n + 1) * 10, board_id))
        note = "Moved."
    elif a == "delboard" and bid:
        if conn.execute("SELECT COUNT(*) FROM threads WHERE board_id=?", (bid,)).fetchone()[0] == 0:
            conn.execute("DELETE FROM boards WHERE id=?", (bid,))
            note = "Board deleted."
    elif a == "newarea" and ra.field("name"):
        parent = int(ra.field("parent")) if ra.field("parent").isdigit() else None
        if parent and not conn.execute("SELECT 1 FROM file_areas WHERE id=?", (parent,)).fetchone():
            note = "No area with that parent id."
        else:
            conn.execute("INSERT INTO file_areas (parent_id, name, description, sort) VALUES (?,?,?,COALESCE((SELECT MAX(sort)+10 FROM file_areas),10))",
                         (parent, ra.field("name")[:40], ra.field("desc")[:100]))
            note = "Area created."
    elif a == "renamearea" and fid and ra.field("name"):
        conn.execute("UPDATE file_areas SET name=?, description=? WHERE id=?", (ra.field("name")[:40], ra.field("desc")[:100], fid))
        note = "Saved."
    elif a == "togglearea" and fid:
        conn.execute("UPDATE file_areas SET hidden=1-hidden WHERE id=?", (fid,))
        note = "Updated."
    elif a == "movearea" and fid:
        to = ra.int_var("to", 0)
        if to and (to == fid or to in bbs.area_descendants(conn, fid) or not conn.execute("SELECT 1 FROM file_areas WHERE id=?", (to,)).fetchone()):
            note = "Can't move it there."
        else:
            conn.execute("UPDATE file_areas SET parent_id=? WHERE id=?", (to or None, fid))
            note = "Moved."
    elif a == "rmfile" and ra.int_var("x", 0):
        bbs.remove_file(conn, ra.int_var("x", 0))
        note = "File removed."
    elif a == "delarea" and fid:
        if not conn.execute("SELECT 1 FROM files WHERE area_id=?", (fid,)).fetchone() and not conn.execute(
                "SELECT 1 FROM file_areas WHERE parent_id=?", (fid,)).fetchone():
            conn.execute("DELETE FROM file_areas WHERE id=?", (fid,))
            note = "Area deleted."
    elif a == "import" and fid and ra.var("n"):
        name = os.path.basename(ra.unquote(ra.var("n")))
        src = os.path.join(bbs.files_dir("incoming"), name)
        if os.path.isfile(src) and not name.startswith("."):
            ok, note = bbs.publish_file(conn, fid, src, name, ra.field("title") or name, ra.field("desc"), "", "")
        else:
            note = "That file is gone."
    elif a in ("approve", "reject") and uid:
        u = conn.execute("SELECT * FROM uploads WHERE id=? AND status='pending'", (uid,)).fetchone()
        src = os.path.join(bbs.files_dir("pending"), u["fname"]) if u else ""
        if not u:
            note = "Already handled."
        elif a == "reject":
            if os.path.exists(src):
                os.remove(src)
            conn.execute("UPDATE uploads SET status='rejected' WHERE id=?", (uid,))
            reason = ra.unquote(ra.var("why"))[:200]
            bbs.notify(u["sender"], "Upload rejected", "Your upload {} was not accepted.{}".format(
                u["orig_name"], " Reason: " + reason if reason else ""), lxmf=u["sender_lxmf"] or None)
            note = "Rejected."
        elif u["scan"].startswith("infected"):
            note = "Scan flagged this file; reject it."
        elif fid and os.path.exists(src):
            ok, note = bbs.publish_file(conn, fid, src, u["orig_name"] or u["fname"], ra.field("title") or u["orig_name"],
                                        u["note"], u["sender"], u["scan"])
            if ok:
                conn.execute("UPDATE uploads SET status='approved' WHERE id=?", (uid,))
                bbs.notify(u["sender"], "Upload approved", "Your upload {} is now in Files.".format(u["orig_name"]),
                           lxmf=u["sender_lxmf"] or None)
                note = "Approved."
        else:
            note = "Pick an area."
    elif a in ("newcat", "renamecat", "upcat", "downcat", "delcat"):
        if a == "newcat":
            ok, note = bbs.add_node_category(conn, ra.field("name"))
        elif not gid:
            ok, note = False, "No such category."
        elif a == "renamecat":
            ok, note = bbs.rename_node_category(conn, gid, ra.field("name"))
        elif a == "delcat":
            ok, note = bbs.delete_node_category(conn, gid)
        else:
            ok, note = bbs.move_node_category(conn, gid, -1 if a == "upcat" else 1)
        bad = not ok
    elif a == "mute" and ra.var("i"):
        note = mute(conn, ra.var("i"))
    elif a == "unmute" and ra.var("i"):
        conn.execute("DELETE FROM mutes WHERE identity=?", (ra.var("i"),))
        note = "Unmuted."
    elif a == "mutehandle":
        target = bbs.find_handle(ra.field("handle"))
        note = mute(conn, target, ra.field("reason")) if target else "No such handle."

    # keep download access lists for hidden file areas current (sysops, moves, new files)
    bbs.sync_file_acls(conn)

    if v == "boards":
        return "\n".join(boards_view(conn, note))
    if v == "cats" and a == "delcat" and bad and gid:
        return "\n".join(cat_view(conn, gid, note, bad))
    if v == "cats":
        return "\n".join(cats_view(conn, note, bad))
    if v == "cat" and gid:
        return "\n".join(cat_view(conn, gid, note, bad))
    if v == "board" and bid:
        return "\n".join(board_view(conn, bid, note))
    if v == "areas" or a == "import":
        return "\n".join(areas_view(conn, note))
    if v == "area" and fid:
        return "\n".join(area_view(conn, fid, note))
    if v == "incoming":
        return "\n".join(incoming_view(conn, fid, ra.unquote(ra.var("n")) if ra.var("n") else "", note))
    if v == "upload" or (a in ("approve", "reject") and note not in ("Approved.", "Rejected.", "Already handled.")):
        return "\n".join(upload_view(conn, uid, note))
    if v == "pending":
        return "\n".join(pending_view(conn, note))
    if v == "users":
        return "\n".join(users_view(conn, ra.int_var("p", 1), note))
    if v == "mutes":
        return "\n".join(mutes_view(conn, note))
    return "\n".join(menu(conn, note))


if __name__ == "__main__":
    ra.run(render)
