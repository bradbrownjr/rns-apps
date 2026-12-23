#!/usr/bin/env python3
"""
Text adventures: Zork I, II and III, plus any version 3 stories the sysop adds.

The game runs until it asks for a command, then its state is saved for the
visitor's account. See lib/zmachine.py and data/stories/README.md.

Version: 1.0
Author: Brad Brown Jr (KC1JMH)
"""

import os
import re
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "lib"))
import rnsapps as ra  # noqa: E402
import zmachine  # noqa: E402

VERSION = "1.0"
SHIPPED = os.path.join(ROOT, "data", "stories")
TITLES = {
    "zork1": ("Zork I", "The Great Underground Empire"),
    "zork2": ("Zork II", "The Wizard of Frobozz"),
    "zork3": ("Zork III", "The Dungeon Master"),
}
MAX_COMMAND = 100
MAX_STORY = 128 * 1024  # version 3 stories can't be larger (section 1.1.4)


def stories():
    """{key: (title, subtitle, path)}. The sysop's own files come after Zork."""
    found = {}
    for folder in (SHIPPED, ra.data_path("stories")):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        for name in names:
            match = re.fullmatch(r"([A-Za-z0-9_-]{1,40})\.z3", name)
            if match and match.group(1).lower() not in found:
                key = match.group(1).lower()
                title, sub = TITLES.get(key, (re.sub(r"[_-]+", " ", key).title(), ""))
                found[key] = (title, sub, os.path.join(folder, name))
    return found


def menu(found, ident):
    out = [ra.heading("Text Adventures"),
           "Type what you want to do, such as OPEN MAILBOX or GO NORTH.", ""]
    for key, (title, sub, _) in found.items():
        out.append(ra.link(title, "adventure", g=key) + ("  " + ra.esc(sub) if sub else ""))
    if not ident:
        out += ["", ra.dim("Identify to this node to play. Your game is saved for you.")]
    return "\n".join(out + [ra.nav()])


def save_path(ident, key):
    folder = ra.data_path("adventure")
    os.makedirs(folder, exist_ok=True)
    return os.path.join(folder, "{}-{}.json".format(ident, key))


def play(key, path, ident):
    """Take the visitor's command, if this request carries a fresh one, and return their game."""
    with open(path, "rb") as fh:
        story = fh.read(MAX_STORY + 1)
    game_path = save_path(ident, key)
    problem = ""
    with ra.locked("adventure-" + ident):
        game = ra.load_json(game_path, None)
        machine = None
        # A state only fits the exact story file it came from.
        if game and game.get("story") == story[0x02:0x04].hex() + story[0x12:0x1e].hex():
            machine = zmachine.Machine(story, game["state"])
        if machine is None:
            machine = zmachine.Machine(story)
            game = {"story": story[0x02:0x04].hex() + story[0x12:0x1e].hex(), "turn": 0,
                    "command": "", "text": machine.run()}
            game["state"] = machine.state()
            ra.save_json(game_path, game)
        turn = game["turn"]
        command = " ".join(ra.field("cmd").split())[:MAX_COMMAND]
        again = ra.var("again") == "1" and machine.finished
        # The turn number is part of the token, so a page sent twice moves once.
        if (command or again) and ra.token_ok("adventure", "{}:{}".format(key, turn), ident):
            try:
                if again:
                    machine, command = zmachine.Machine(story), ""
                    text = machine.run()
                else:
                    text = machine.run(command)
                game = dict(game, turn=turn + 1, command=command, text=text, state=machine.state())
                ra.save_json(game_path, game)
            except zmachine.ZError:
                ra.log_error("adventure " + key)
                problem = "The game couldn't do that. Try something else."
                machine = zmachine.Machine(story, game["state"])
        elif command or again:
            problem = "That page was out of date. This is where your game is now."
    return machine, game, problem


def render():
    ident = ra.identity()
    found = stories()
    key = ra.var("g").lower()
    if key not in found or not ident:
        return menu(found, ident)
    title, _, path = found[key]
    machine, game, problem = play(key, path, ident)

    place, score = machine.status()
    out = [ra.heading(title), ra.dim("{}   {}".format(place, score).strip()), ""]
    if problem:
        out += [ra.color(problem, ra.C_WARN), ""]
    if game["command"]:
        out += [ra.dim("> " + game["command"]), ""]
    out += ra.paragraphs(re.sub(r"\n*>?\s*$", "", game["text"]).strip("\n"))
    out.append("")
    token = ra.token_vars("adventure", "{}:{}".format(key, game["turn"]), ident)
    if machine.finished:
        out.append(ra.link("Play again", "adventure", g=key, again=1, **token))
    else:
        out += [ra.input_field("cmd", 30), ra.submit("Send", "adventure", "cmd", g=key, **token),
                "", ra.dim("Your game is kept after every command.")]
    out.append(ra.nav(("All stories", "adventure")))
    return "\n".join(out)


if __name__ == "__main__":
    ra.run(render)
