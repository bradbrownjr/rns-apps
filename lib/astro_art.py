"""Render Astrobotany artwork in Micron colors.

Version: 1.0
Author: Brad Brown Jr (KC1JMH)

Converted from Astrobotany artwork. See data/astrobotany/LICENSE.
"""
import os

import rnsapps as ra

VERSION = "1.0"
FLOWERS = {
    "red": "f66", "orange": "f93", "yellow": "fe6", "green": "7d7",
    "blue": "7af", "indigo": "88e", "violet": "d8f", "white": "fff",
    "black": "777", "gold": "ec6",
}
RAINBOW = ("f66", "f93", "fe6", "7d7", "7af", "d8f")


def rgb(code, flower, pos):
    if code in (133, 199):
        if flower == "rainbow":
            return RAINBOW[pos % len(RAINBOW)]
        return FLOWERS.get(flower, "f8c")
    if code == 0:
        return None
    index = min(max(int(code) + 15, 0), 255)
    if index < 16:
        colors = ("000", "800", "080", "880", "008", "808", "088", "ccc",
                  "888", "f00", "0f0", "ff0", "00f", "f0f", "0ff", "fff")
        return colors[index]
    if index < 232:
        n = index - 16
        levels = (0, 95, 135, 175, 215, 255)
        return "{:x}{:x}{:x}".format(round(levels[n // 36] / 17),
                                       round(levels[(n // 6) % 6] / 17),
                                       round(levels[n % 6] / 17))
    shade = round((8 + (index - 232) * 10) / 17)
    return "{:x}{:x}{:x}".format(shade, shade, shade)


def render(name, flower):
    """Render escaped, non-centered lines; literal blocks cannot contain colors."""
    path = os.path.join(ra.APP_ROOT, "data", "astrobotany", "art-color.json")
    rows = ra.load_json(path, {}).get(name, [])
    if name == "christmas":
        rows = rows[:20]
    out = []
    for row in rows:
        cells = []
        for code, text in row:
            cells.extend((code, ch) for ch in text)
        if name == "christmas":
            cells = cells[7:39]
        while cells and cells[-1][1] == " ":
            cells.pop()
        if not cells:
            out.append("`f ")
            continue
        result, active, chunk = ["`f"], None, ""
        for pos, (code, char) in enumerate(cells):
            color = rgb(code, flower, pos)
            if color != active:
                if chunk:
                    result.append(ra.esc(chunk))
                    chunk = ""
                result.append("`F" + color if color else "`f")
                active = color
            chunk += char
        if chunk:
            result.append(ra.esc(chunk))
        result.append("`f")
        out.append("".join(result))
    return "\n".join(out)


def tint(text, color):
    """Color fixed artwork without treating its characters as Micron."""
    return "\n".join("`F" + color + ra.esc(line or " ") + "`f" for line in text.split("\n"))
