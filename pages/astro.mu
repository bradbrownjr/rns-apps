#!/usr/bin/env python3
"""
Astrobotany's garden and plant care, adapted for NomadNet.

Based on Astrobotany by Michael Lazar and Botany by Jacob Funke. Their ISC
license and original artwork are in data/astrobotany/LICENSE and art.json.

Version: 1.6
Author: Brad Brown Jr (KC1JMH)
"""

import copy
import json
import os
import random
import re
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "lib"))
import rnsapps as ra  # noqa: E402
import astro_extra as extra  # noqa: E402
import astro_art  # noqa: E402

VERSION = "1.6"
STATE_FILE = "astrobotany.json"
DAY = 86400
INTERVAL = 2
PER_PAGE = 8
CUTOFFS = (0, DAY, 3 * DAY, 10 * DAY, 20 * DAY, 30 * DAY)
STAGES = ("seed", "seedling", "young", "mature", "flowering", "seed-bearing")
SPECIES = ("poppy", "cactus", "aloe", "venus flytrap", "jade plant", "fern", "daffodil", "sunflower", "baobab", "lithops", "hemp", "pansy", "iris", "agave", "ficus", "moss", "sage", "snapdragon", "columbine", "brugmansia", "palm", "pachypodium")
COLORS = ("red", "orange", "yellow", "green", "blue", "indigo", "violet", "white", "black", "gold", "rainbow")
RARITIES = ("common", "uncommon", "rare", "legendary", "godly")


def load():
    return ra.load_json(ra.data_path(STATE_FILE), {"plants": {}, "players": {}})


def new_plant(now, generation=1):
    rarity = 0
    if random.random() >= 0.66:
        rarity = 1
        while rarity < len(RARITIES) - 1 and random.random() >= 0.5:
            rarity += 1
    return {"created": now, "updated": now, "watered": now - DAY,
            "fertilized": now - 4 * DAY, "score": 0, "shaken": 0,
            "generation": generation, "species": random.choice(SPECIES),
            "color": random.choice(COLORS), "rarity": RARITIES[rarity]}


def refresh(plant, now):
    """Apply Astrobotany's watered-time score and fertilizer bonus."""
    last = plant["updated"]
    plant["updated"] = now
    if now - plant["watered"] >= 5 * DAY:
        plant["dead"] = True
        return
    start = max(plant["watered"], last)
    end = min(plant["watered"] + DAY, now)
    ticks = max(0, end - start)
    start = max(plant["fertilized"], last, plant["watered"])
    end = min(plant["fertilized"] + 3 * DAY, plant["watered"] + DAY, now)
    ticks += max(0, end - start) * 0.5
    plant["score"] += int(ticks * (1 + (plant["generation"] - 1) * 0.2))


def stage(plant):
    return max(i for i, cutoff in enumerate(CUTOFFS) if plant["score"] >= cutoff)


def act(ident, action, target, now=None):
    if not ident or not ra.handle_for(ident):
        return False, "Identify and register a handle to play."
    if action not in ("plant", "water", "fertilize", "shake", "buy", "harvest"):
        return False, "Unknown action."
    now = time.time() if now is None else now
    with ra.locked("astrobotany"):
        data = load()
        plants, players = data.setdefault("plants", {}), data.setdefault("players", {})
        player = players.get(ident, {})
        if now - player.get("last_action", 0) < INTERVAL:
            return False, "Wait a moment before the next action."
        if action == "plant":
            if ident in plants:
                return False, "You already have a plant."
            plants[ident] = new_plant(now)
            player.update({"fertilizer": 1, "coins": 0})
            note = "Your seed is ready. Water it to help it grow."
        else:
            if ident not in plants:
                return False, "Start your own plant before helping in the garden."
            if action in ("shake", "buy", "harvest"):
                target = ident
            if not re.fullmatch(r"[0-9a-f]{32}", target or "") or target not in plants:
                return False, "That plant is not in the garden."
            plant = plants[target]
            previous_score = plant["score"]
            refresh(plant, now)
            ticks = max(0, plant["score"] - previous_score)
            mutations = extra.catalog().get("mutations", [])
            if ticks and mutations and not plant.get("mutation") and random.random() > (199999 / 200000) ** ticks:
                plant["mutation"] = random.choice(mutations)
            if target != ident and action in ("water", "fertilize") and players.get(target, {}).get("fence"):
                return False, "A fence protects this plant."
            if action != "harvest" and plant.get("dead"):
                return False, "This plant has died. Its owner can start another."
            if action == "water":
                if now - plant["watered"] < 864:
                    return False, "The soil is already damp."
                if target != ident and now - player.get("helped_at", 0) < 6 * 3600:
                    return False, "Your watering can is empty. Try again in six hours."
                plant["watered"] = now
                if target != ident:
                    player["helped_at"] = now
                note = "You water the plant."
            elif action == "fertilize":
                if now - plant["fertilized"] < 3 * DAY:
                    return False, "The soil is still rich with nutrients."
                if player.get("fertilizer", 0) < 1:
                    return False, "You have no fertilizer."
                player["fertilizer"] -= 1
                plant["fertilized"] = now
                note = "You apply a bottle of fertilizer."
            elif action == "shake":
                earned = (plant["score"] - plant.get("shaken", 0)) // 3600
                plant["shaken"] = plant.get("shaken", 0) + earned * 3600
                earned = min(earned, 100)
                player["coins"] = player.get("coins", 0) + earned
                note = "You shake your plant and find {} coins.".format(earned)
            elif action == "buy":
                if player.get("coins", 0) < 75:
                    return False, "A bottle of fertilizer costs 75 coins."
                player["coins"] -= 75
                player["fertilizer"] = player.get("fertilizer", 0) + 1
                note = "You bought a bottle of fertilizer."
            else:
                if not plant.get("dead") and stage(plant) < 5:
                    return False, "You can harvest a seed-bearing or dead plant."
                if ra.arg("ok") != "1":
                    return False, "Confirm before replacing your plant."
                generation = plant["generation"] + 1 if not plant.get("dead") else 1
                plants[ident] = new_plant(now, generation)
                note = "You planted a new seed (generation {}).".format(generation)
        player["last_action"] = now
        players[ident] = player
        ra.save_json(ra.data_path(STATE_FILE), data)
        return True, note


def current(plant, now):
    plant = copy.deepcopy(plant)
    if not plant.get("dead"):
        refresh(plant, now)
    return plant


def description(plant):
    n = stage(plant)
    parts = []
    if n > 2:
        parts.append(plant["rarity"])
    if plant.get("mutation"):
        parts.append(plant["mutation"])
    if n > 3:
        parts.append(plant["color"])
    parts.append(STAGES[n])
    if n > 1:
        parts.append(plant["species"])
    if plant.get("dead"):
        parts.append("(dead)")
    return " ".join(parts)


def art_name(plant, now=None, christmas_until=0):
    n = stage(plant)
    now = time.time() if now is None else now
    date = datetime.fromtimestamp(now, timezone.utc)
    if plant.get("dead"):
        name = "rip"
    elif christmas_until > now:
        name = "christmas"
    elif (date.month, date.day) == (10, 31):
        name = "jackolantern"
    elif n == 0:
        name = "seed"
    elif n == 1:
        name = "seedling"
    else:
        name = plant["species"].replace(" ", "") + str(1 if n == 2 else 3 if n == 4 else 2)
    return name


def art(plant, now=None, christmas_until=0):
    name = art_name(plant, now, christmas_until)
    path = os.path.join(ra.APP_ROOT, "data", "astrobotany", "art.json")
    picture = ra.load_json(path, {}).get(name, "")
    if name == "christmas":
        # Keep the original tree inside a 32-column display; omit wide decoration.
        picture = "\n".join(line[7:39].rstrip() for line in picture.splitlines()[:20])
    return picture


def render():
    ident = ra.identity()
    action, target = ra.arg("action"), ra.arg("plant")
    out = [ra.heading("Astrobotany")]
    if action and ident and not ra.token_ok("astro-" + action):
        out += [ra.color(ra.TOKEN_EXPIRED, ra.C_WARN), ""]
    elif action:
        if action in ("plant", "water", "fertilize", "shake", "buy", "harvest"):
            ok, note = act(ident, action, target)
        else:
            ok, note = extra.perform(ident, action, time.time(), current, stage)
        out += [ra.color(note, ra.C_OK if ok else ra.C_WARN), ""]
        if ok and action in ("plant", "shake", "buy", "harvest"):
            target = ident
    data = load()
    plants, players = data.get("plants", {}), data.get("players", {})
    registered = bool(ident and ra.handle_for(ident))
    now = time.time()
    extra_out = extra.view(ra.arg("view"), ident, data, now, current, stage)
    if extra_out is not None:
        return "\n".join(out + extra_out[1:])
    if re.fullmatch(r"[0-9a-f]{32}", target or "") and target in plants:
        plant = current(plants[target], now)
        owner = extra.name(target, players)
        christmas_until = players.get(target, {}).get("christmas_until", 0)
        festive = not plant.get("dead") and christmas_until > now
        picture = (ra.literal(art(plant, now, christmas_until)) if extra.art_mode(ident, data) == "mono"
                   else astro_art.render(art_name(plant, now, christmas_until), plant["color"]))
        out += [owner + "'s plant", picture, "Christmas tree" if festive else ra.esc(description(plant))]
        if plant.get("name"):
            out.append("Name: " + ra.esc(plant["name"]))
        if players.get(target, {}).get("song"):
            out.append(ra.link("Plant song (MIDI)", "/file/botany/" + extra.song_file(target)))
        elapsed = now - plant["watered"]
        health = "dead" if plant.get("dead") else "healthy" if elapsed < DAY else "dry" if elapsed < 3 * DAY else "wilting"
        out += [ra.dim("Health: {}  Generation: {}".format(health, plant["generation"])),
                ra.dim("Water: {}%  Fertilizer: {}%".format(max(0, min(100, int((1 - elapsed / DAY) * 100))), max(0, min(100, int((1 - (now - plant["fertilized"]) / (3 * DAY)) * 100))))), ""]
        if registered and ident in plants:
            player = players.get(ident, {})
            out.append(ra.dim("Your coins: {}  Fertilizer: {}".format(player.get("coins", 0), player.get("fertilizer", 0))))
            if not plant.get("dead"):
                out.append("  ".join([ra.link("Water", "astro", action="water", **ra.token_vars("astro-water"), plant=target), ra.link("Fertilize", "astro", action="fertilize", **ra.token_vars("astro-fertilize"), plant=target)]))
                if stage(plant) == 4:
                    out.append(ra.link("Pick a petal", "astro", action="petal", **ra.token_vars("astro-petal"), plant=target))
            if target != ident:
                out.append(ra.link("Send a postcard", "astro", view="compose", to=target))
            if target == ident:
                out.append(ra.link("Name plant", "astro", view="rename"))
                if not plant.get("dead") and not festive and extra.count(player, "christmas cheer"):
                    out.append(ra.link("Apply Christmas cheer", "astro", action="cheer", **ra.token_vars("astro-cheer"), plant=ident))
                if not plant.get("dead"):
                    out.append("  ".join([ra.link("Shake for coins", "astro", action="shake", **ra.token_vars("astro-shake")), ra.link("Buy fertilizer (75)", "astro", action="buy", **ra.token_vars("astro-buy"))]))
                if plant.get("dead") or stage(plant) == 5:
                    out += ["", "Replace this plant with a new seed?", ra.link("Yes, start again", "astro", action="harvest", **ra.token_vars("astro-harvest"), ok=1)]
        else:
            out.append(ra.dim("Start a plant to tend the garden."))
        garden = ra.link("Garden", "astro", ink=extra.art_mode(ident, data))
        out += ["", "<", extra.art_option(ident, data, target)]
        return "\n".join(out + [ra.nav(garden)])
    out += ["Grow a plant and visit the community garden.", ""]
    if registered:
        out.append(ra.link("Your plant", "astro", plant=ident) if ident in plants else ra.link("Start a plant", "astro", action="plant", **ra.token_vars("astro-plant")))
        date = datetime.fromtimestamp(now, timezone.utc)
        if ident in plants and date.month == 12 and date.day >= 20 and players.get(ident, {}).get("holiday_gift_year") != date.year:
            out.append(ra.link("Claim holiday gift", "astro", action="holiday_gift", **ra.token_vars("astro-holiday_gift")))
    else:
        out += [ra.dim("Identify and register a handle to play."), ra.link("Register", "register")]
    out += ["", "  ".join(ra.link(label, "astro", view=view, ink=extra.art_mode(ident, data)) for label, view in (("Store", "store"), ("Inventory", "inventory"), ("Pond", "pond"))),
            "  ".join(ra.link(label, "astro", view=view, ink=extra.art_mode(ident, data)) for label, view in (("Board", "board"), ("Postcards", "mailbox"), ("Rankings", "scores"))),
            "  ".join(ra.link(label, "astro", view=view, ink=extra.art_mode(ident, data)) for label, view in (("Garden map", "map"), ("Plant song", "synth"))),
            "", "Water keeps a plant growing for 24 hours. It wilts after three days and dies after five days without water. You can water another player's plant once every six hours.",
            "", "Fertilizer boosts growth for three days. Shake your plant for coins and buy more fertilizer.", "", ra.heading("Garden", 2)]
    filters = (("all", "All"), ("healthy", "Healthy"), ("dry", "Dry"), ("wilting", "Wilting"), ("flowering", "Flowers"), ("dead", "Dead"))
    out += ["  ".join(ra.link(label, "astro", filter=key, ink=extra.art_mode(ident, data)) for key, label in filters), ""]
    selected = ra.var("filter", "all")
    if selected not in dict(filters):
        selected = "all"
    def matches(owner):
        plant = current(plants[owner], now)
        elapsed = now - plant["watered"]
        health = "dead" if plant.get("dead") else "healthy" if elapsed < DAY else "dry" if elapsed < 3 * DAY else "wilting"
        return selected == "all" or selected == health or (selected == "flowering" and health != "dead" and stage(plant) == 4)
    owners = sorted((owner for owner in plants if matches(owner)), key=lambda owner: (ra.display_name(owner).lower(), owner))
    if not owners:
        out.append("No plants yet.")
    pages = max(1, (len(owners) + PER_PAGE - 1) // PER_PAGE)
    page = min(max(ra.int_var("p", 1), 1), pages)
    for owner in owners[(page - 1) * PER_PAGE:page * PER_PAGE]:
        plant = current(plants[owner], now)
        out.append(ra.link(ra.display_name(owner), "astro", plant=owner, ink=extra.art_mode(ident, data)) + ra.sysop_badge(owner) + "  " + ra.dim(description(plant)))
        if players.get(owner, {}).get("badge"):
            out.append(ra.dim("  Badge: " + extra.badge_name(players[owner]["badge"])))
    if pages > 1:
        out.append(ra.dim("Page {} of {}".format(page, pages)))
        links = []
        if page > 1:
            links.append(ra.link("< Back", "astro", p=page - 1, filter=selected, ink=extra.art_mode(ident, data)))
        if page < pages:
            links.append(ra.link("Next >", "astro", p=page + 1, filter=selected, ink=extra.art_mode(ident, data)))
        out.append("  ".join(links))
    out += ["", "<", extra.art_option(ident, data), "", ra.dim("Adapted from Astrobotany by Michael Lazar and Botany by Jacob Funke.")]
    return "\n".join(out + [ra.nav()])


if __name__ == "__main__":
    ra.run(render)
