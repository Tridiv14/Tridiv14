#!/usr/bin/env python3
"""Generate assets/*.svg and README sections from data/projects.json.

Every model is a list of isometric parts that come apart and reassemble.
Text is drawn as outlines from fonts/, so it looks the same on every device.

Usage: pip install fonttools && python scripts/build.py
"""
import json
import math
import re
from functools import lru_cache
from html import escape
from pathlib import Path

from fontTools.pens.svgPathPen import SVGPathPen
from fontTools.ttLib import TTFont

ROOT = Path(__file__).resolve().parent.parent
ASSETS = ROOT / "assets"
THEME = json.loads((ROOT / "data/projects.json").read_text(encoding="utf-8"))["theme"]
INK, WHITE = "#17181D", "#FFFFFF"
# One accent colour. Everything else is neutral.
COLORS = {"accent": THEME["accent"], "white": WHITE, "ink": INK, "dark": "#41444F", "grey": "#C6C9D1", "paper": "#F0F1F4"}
SHADOW = {THEME["accent"]: THEME["accent_shadow"]}  # the accent shades towards its own dark tone, not grey
CYCLE = 10  # seconds per assembly loop


# -------------------------------------------------------------------- text
@lru_cache(None)
def font(name):
    f = TTFont(ROOT / "fonts" / f"{name}.ttf")
    return f.getGlyphSet(), f.getBestCmap(), f["hmtx"], f["head"].unitsPerEm


DISPLAY, BODY, BOLD = "Unbounded-ExtraBold", "Figtree-Medium", "Figtree-Bold"
glyphs = {}  # outlines used by the SVG being drawn; cleared by svg()


def measure(value, size, face=BODY):
    _, cmap, hmtx, em = font(face)
    return sum(hmtx[cmap[ord(c)]][0] for c in value) * size / em


def text(x, y, value, size, face=BODY, fill=INK, anchor="start"):
    gs, cmap, hmtx, em = font(face)
    missing = [c for c in value if ord(c) not in cmap]
    if missing:
        raise SystemExit(f"{face} has no glyph for {missing} in {value!r}")
    if anchor != "start":
        x -= measure(value, size, face) * (.5 if anchor == "middle" else 1)
    out, pen_x = [], 0
    for c in value:
        name = cmap[ord(c)]
        gid = f"{face[0]}{face[-1]}{ord(c)}"
        if gid not in glyphs:
            pen = SVGPathPen(gs, ntos=lambda v: str(round(v)))
            gs[name].draw(pen)
            glyphs[gid] = pen.getCommands()
        if glyphs[gid]:
            out.append(f'<use href="#{gid}" x="{pen_x}"/>')
        pen_x += hmtx[name][0]
    k = size / em
    return f'<g transform="translate({x:.1f} {y:.1f}) scale({k:.5f} {-k:.5f})" fill="{fill}">{"".join(out)}</g>'


def wrap_text(value, size, limit, face=BODY):
    lines = [""]
    for word in value.split():
        trial = f"{lines[-1]} {word}".strip()
        if measure(trial, size, face) > limit and lines[-1]:
            lines.append(word)
        else:
            lines[-1] = trial
    return lines


# --------------------------------------------------------- isometric solids
def iso(x, y, z):
    """+x runs down-right, +y runs down-left, +z runs up."""
    return (x - y) * .866, (x + y) * .5 - z


def tint(color, k):
    """Blend a colour towards ink for the faces turned away from the light."""
    a, b = (tuple(int(c[i:i + 2], 16) for i in (1, 3, 5)) for c in (color, SHADOW.get(color, INK)))
    return "#" + "".join(f"{round(p*(1-k)+q*k):02X}" for p, q in zip(a, b))


class Part:
    """SVG shapes that move together. `away` is the exploded offset in iso space."""

    def __init__(self, away=(0, 0, 0)):
        self.svg, self.points, self.away = [], [], iso(*away)
        self.anchor = None

    def face(self, pts, fill, stroke=INK, width=2, extra=""):
        flat = [iso(*p) for p in pts]
        self.points += flat
        d = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in flat) + "Z"
        self.svg.append(f'<path d="{d}" fill="{fill}" stroke="{stroke}" stroke-width="{width}" {extra}/>')
        return self

    def line(self, pts, stroke=INK, width=2, extra=""):
        flat = [iso(*p) for p in pts]
        self.svg.append(f'<path d="M{"L".join(f"{x:.1f} {y:.1f}" for x, y in flat)}" fill="none" stroke="{stroke}" stroke-width="{width}" {extra}/>')
        return self

    def box(self, x, y, z, w, d, h, color):
        X, Y, Z = x + w, y + d, z + h
        self.face([(x, Y, z), (X, Y, z), (X, Y, Z), (x, Y, Z)], tint(color, .14))
        self.face([(X, Y, z), (X, y, z), (X, y, Z), (X, Y, Z)], tint(color, .32))
        self.face([(x, y, Z), (X, y, Z), (X, Y, Z), (x, Y, Z)], color)
        self.anchor = self.anchor or iso(x + w / 2, y + d / 2, z)
        return self

    def rod(self, axis, cx, cy, cz, r, length, color, cap=None):
        """Cylinder along 'x', 'y' or 'z', starting at its centre point."""
        far, near = disc(axis, cx, cy, cz, r), disc(axis, *(c + length * (a == axis) for c, a in zip((cx, cy, cz), "xyz")), r)
        hull = convex([iso(*p) for p in far + near])
        self.points += hull
        d = "M" + "L".join(f"{x:.1f} {y:.1f}" for x, y in hull) + "Z"
        self.svg.append(f'<path d="{d}" fill="{tint(color, .22)}" stroke="{INK}" stroke-width="2"/>')
        self.face(near, cap or color)
        self.anchor = self.anchor or iso(cx, cy, cz)
        return self


def disc(axis, cx, cy, cz, r, n=40):
    ring = [(r * math.cos(t * math.tau / n), r * math.sin(t * math.tau / n)) for t in range(n)]
    return [{"z": (cx + a, cy + b, cz), "y": (cx + a, cy, cz + b), "x": (cx, cy + a, cz + b)}[axis] for a, b in ring]


def convex(pts):
    pts = sorted(set((round(x, 2), round(y, 2)) for x, y in pts))

    def half(points):
        out = []
        for p in points:
            while len(out) > 1 and (out[-1][0]-out[-2][0])*(p[1]-out[-2][1]) - (out[-1][1]-out[-2][1])*(p[0]-out[-2][0]) <= 0:
                out.pop()
            out.append(p)
        return out[:-1]
    return half(pts) + half(pts[::-1])


def brick(w, d, color, ghost=False):
    u, p = 15, Part()
    if ghost:  # an outline for work that is not public yet
        W, D, H = w * u, d * u, 13
        dash = 'stroke-dasharray="4 4"'
        p.face([(0, D, 0), (W, D, 0), (W, 0, 0), (W, 0, H), (0, 0, H), (0, D, H)], "none", INK, 2, dash)
        p.line([(0, D, H), (W, D, H), (W, 0, H)], INK, 2, dash).line([(W, D, H), (W, D, 0)], INK, 2, dash)
        return [p]
    p.box(0, 0, 0, w * u, d * u, 13, color)
    for i in range(w):
        for j in range(d):
            p.rod("z", (i + .5) * u, (j + .5) * u, 13, 4.2, 4, color)
    return [p]


# ------------------------------------------------------------------ models
def rover():
    C = COLORS
    wheels = lambda y, away: [Part(away).rod("y", x, y, 18, 18, 12, INK, C["dark"]).face(disc("y", x, y + 12, 18, 7), C["white"]) for x in (28, 104)]
    chassis = Part((0, 0, 0)).box(0, 4, 16, 134, 58, 8, C["ink"])
    body = (Part((0, 0, 34)).box(0, 0, 24, 134, 66, 26, C["white"])
            .face([(134, 58, 32), (134, 46, 32), (134, 46, 42), (134, 58, 42)], C["accent"])
            .face([(134, 20, 32), (134, 8, 32), (134, 8, 42), (134, 20, 42)], C["accent"])
            .line([(66, 66, 26), (66, 66, 49)]))
    cabin = (Part((0, 0, 74)).box(24, 6, 50, 74, 54, 26, C["grey"])
             .face([(30, 60, 55), (58, 60, 55), (58, 60, 71), (30, 60, 71)], C["dark"]).face([(64, 60, 55), (92, 60, 55), (92, 60, 71), (64, 60, 71)], C["dark"])
             .face([(98, 54, 55), (98, 12, 55), (98, 12, 71), (98, 54, 71)], C["dark"]))
    lidar = Part((0, 0, 112)).rod("z", 61, 33, 76, 9, 5, C["ink"]).rod("z", 61, 33, 81, 15, 15, C["dark"])
    for i in range(3):  # scan rings
        lidar.svg.append(f'<ellipse class="ping" style="animation-delay:{i*.8}s" cx="{iso(61,33,89)[0]:.1f}" cy="{iso(61,33,89)[1]:.1f}" rx="80" ry="46" fill="none" stroke="{INK}" stroke-width="3"/>')
    return wheels(-8, (0, -34, 0)) + [chassis] + wheels(62, (0, 34, 0)) + [body, cabin, lidar]


def spool():
    C = COLORS
    wound = Part((0, 0, 34)).rod("z", 0, 0, 10, 40, 48, C["accent"])
    for z in range(16, 56, 6):
        wound.line([(40 * math.cos(t), 40 * math.sin(t), z) for t in [math.radians(a) for a in range(-45, 136, 6)]], tint(C["accent"], .45), 1.6)
    top = Part((0, 0, 72)).rod("z", 0, 0, 58, 58, 9, C["white"]).face(disc("z", 0, 0, 67, 15), INK)
    for a in range(0, 360, 60):
        t = math.radians(a)
        top.face(disc("z", 37 * math.cos(t), 37 * math.sin(t), 67, 8, 24), C["dark"])
    return [Part().rod("z", 0, 0, 0, 58, 10, C["white"]), wound, top]


def camera():
    C = COLORS
    body = Part().box(0, 0, 0, 104, 44, 62, C["white"]).face([(8, 44, 46), (30, 44, 46), (30, 44, 54), (8, 44, 54)], C["accent"])
    for z in (14, 22, 30, 38):
        body.line([(104, 34, z), (104, 10, z)])
    lens = (Part((0, 46, 0)).rod("y", 62, 44, 29, 25, 14, C["ink"]).rod("y", 62, 58, 29, 20, 16, C["accent"], C["ink"])
            .face(disc("y", 62, 74, 29, 13), C["dark"]).face(disc("y", 57, 74, 34, 4, 20), C["white"], C["white"]))
    handle = Part((0, 0, 40)).box(22, 16, 62, 10, 12, 14, C["ink"]).box(74, 16, 62, 10, 12, 14, C["ink"]).box(16, 14, 76, 76, 16, 9, C["dark"])
    light = Part((0, 0, 72)).rod("z", 80, 22, 85, 6, 6, C["accent"])
    light.svg.insert(0, '<g class="blink">')
    light.svg.append("</g>")
    return [body, handle, light, lens]


def mask():
    C = COLORS
    at = lambda y: lambda u, v: (u, y, v)
    b = at(12)
    back = Part().box(0, 0, 0, 92, 12, 112, C["ink"])
    for g in range(12, 92, 16):
        back.line([b(g, 4), b(g, 108)], C["dark"], 1.4)
    for g in range(12, 112, 16):
        back.line([b(4, g), b(88, g)], C["dark"], 1.4)
    for u in (30, 62):
        back.face([b(u - 9, 66), b(u + 9, 66), b(u + 9, 80), b(u - 9, 80)], C["accent"])
    back.face([b(26, 28), b(66, 28), b(66, 36), b(26, 36)], C["accent"])
    f = at(30)
    front = Part((0, 74, 0)).box(0, 20, 0, 92, 10, 112, C["accent"])
    hair = [f(4, 108), f(88, 108), f(88, 84), f(70, 94), f(44, 90), f(20, 94), f(4, 84)]
    front.face(hair, C["dark"])
    for u in (30, 62):
        front.face(disc("y", u, 30, 70, 6, 24), INK)
    smile = [f(46 + 20 * math.cos(math.radians(a)), 44 + 16 * math.sin(math.radians(a))) for a in range(200, 341, 10)]
    front.line(smile, INK, 4, 'stroke-linecap="round"')
    return [back, front]


def blocks():
    C, out = COLORS, []
    for i in range(3):
        x = i * 58
        cube = Part((0, 0, 30 * i)).box(x, 0, 0, 42, 42, 42, C["white"] if i < 2 else C["accent"])
        cube.face([(x + 11, 42, 12), (x + 31, 42, 12), (x + 31, 42, 26), (x + 11, 42, 26)], INK).line(
            [(x + 15 + 6 * math.cos(math.radians(a)) + 6, 42, 26 + 9 * math.sin(math.radians(a))) for a in range(0, 181, 15)], INK, 4)
        out.append(cube)
        if i < 2:
            out.append(Part((0, 0, 15)).box(x + 42, 15, 14, 16, 12, 12, C["dark"]))
    card = Part((0, 0, 92)).box(92, -7, 45, 74, 56, 5, C["white"])
    card.face(disc("z", 116, 9, 50, 9, 24), C["dark"]).face([(103, 24, 50), (129, 24, 50), (129, 38, 50), (103, 38, 50)], C["dark"])
    for y in (8, 20, 32):
        card.line([(138, y, 50), (158, y, 50)], INK, 3)
    return out + [card]


def graph():
    C = COLORS
    board = Part().box(0, 0, 0, 142, 112, 9, C["white"])
    nodes = [(24, 24), (74, 18), (120, 36), (66, 62), (24, 86), (112, 90)]
    for a, b in ((0, 1), (1, 2), (0, 3), (1, 3), (3, 2), (3, 4), (3, 5), (2, 5)):
        board.line([(*nodes[a], 9), (*nodes[b], 9)], C["grey"] if 3 not in (a, b) else INK, 4)
    pegs = []
    for i, (x, y) in sorted(enumerate(nodes), key=lambda n: sum(n[1])):
        hot = i == 3
        pegs.append(Part((0, 0, 52 if hot else 26)).rod("z", x, y, 9, 13 if hot else 9, 24 if hot else 13, C["accent"] if hot else C["dark"]))
    lens = Part((0, 0, 88))
    cx, cy = iso(66, 62, 44)
    hx, hy = iso(116, 62, 44)
    lens.svg += [f'<path d="M{cx+30:.0f} {cy+17:.0f}L{hx+34:.0f} {hy+20:.0f}" stroke="{INK}" stroke-width="15" stroke-linecap="round"/>',
                 f'<path d="M{cx+40:.0f} {cy+23:.0f}L{hx+34:.0f} {hy+20:.0f}" stroke="{C["grey"]}" stroke-width="10" stroke-linecap="round"/>',
                 f'<ellipse cx="{cx:.0f}" cy="{cy:.0f}" rx="37" ry="22" fill="{WHITE}" fill-opacity=".35" stroke="{INK}" stroke-width="11"/>',
                 f'<ellipse cx="{cx:.0f}" cy="{cy:.0f}" rx="37" ry="22" fill="none" stroke="{C["grey"]}" stroke-width="6.500"/>'.replace("6.500", "6.5")]
    lens.points += [(cx - 42, cy - 27), (hx + 40, hy + 26)]
    return [board] + pegs + [lens]


def robot():
    C = COLORS
    feet = Part().box(8, 8, 0, 54, 44, 10, C["ink"])
    body = Part((0, 0, 22)).box(4, 4, 10, 62, 52, 44, C["dark"]).face([(16, 56, 20), (54, 56, 20), (54, 56, 44), (16, 56, 44)], C["white"])
    for i, h in enumerate((6, 14, 20, 11, 16, 7)):  # voice level on the chest
        u = 21 + i * 5.600
        a, b = iso(u, 56, 32 - h / 2), iso(u, 56, 32 + h / 2)
        body.svg.append(f'<path class="bar" style="animation-delay:{-i*.23:.2f}s;transform-origin:{a[0]:.1f}px {(a[1]+b[1])/2:.1f}px" d="M{a[0]:.1f} {a[1]:.1f}V{b[1]:.1f}" stroke="{INK}" stroke-width="3.5" stroke-linecap="round"/>')
    arm = lambda x, away: Part(away).box(x, 21, 18, 10, 18, 30, C["white"])
    neck = Part((0, 0, 42)).rod("z", 35, 30, 54, 12, 7, C["ink"])
    head = Part((0, 0, 62)).box(-6, -4, 61, 82, 68, 52, C["accent"]).face([(4, 64, 72), (66, 64, 72), (66, 64, 103), (4, 64, 103)], INK)
    for u in (21, 49):
        x, y = iso(u, 64, 88)
        head.svg.append(f'<ellipse class="eye" style="transform-origin:{x:.1f}px {y:.1f}px" cx="{x:.1f}" cy="{y:.1f}" rx="6.500" ry="8.500" fill="{C["accent"]}"/>'.replace(".500", ".5"))
    aerial = Part((0, 0, 92)).rod("z", 35, 30, 113, 3, 18, C["ink"]).rod("z", 35, 30, 131, 8, 9, C["accent"])
    return [arm(-6, (-34, 0, 0)), feet, body, arm(66, (34, 0, 0)), neck, head, aerial]


def crate():
    C = COLORS
    tape = Part((0, 0, 40)).box(-3, -3, 58, 96, 86, 12, C["accent"])
    tape.face([(36, -3, 70), (54, -3, 70), (54, 83, 70), (36, 83, 70)], C["dark"]).face([(36, 83, 58), (54, 83, 58), (54, 83, 70), (36, 83, 70)], tint(C["dark"], .14))
    return [Part().box(0, 0, 0, 90, 80, 58, C["accent"]).face([(28, 80, 14), (62, 80, 14), (62, 80, 40), (28, 80, 40)], C["white"]), tape]


MODELS = {f.__name__: f for f in (rover, spool, camera, mask, blocks, graph, robot, crate)}


def scene(parts, cx, cy, scale=1, animate=True, top=None, bottom=None):
    """Draw parts centred on cx, cy, with dashed guides to their exploded spots.

    The explosion shrinks until every part stays between `top` and `bottom`.
    """
    pts = [p for part in parts for p in part.points]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    ox, oy = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    spread = 1
    while top is not None and spread > .2 and any(
            not top <= cy + (y + part.away[1] * spread - oy) * scale <= bottom for part in parts for _, y in part.points):
        spread -= .02
    guides, solids = [], []
    for i, part in enumerate(parts):
        dx, dy = (v * spread for v in part.away)
        moves = animate and (abs(dx) + abs(dy) > .1)
        if moves and part.anchor:
            ax, ay = part.anchor
            guides.append(f"M{ax:.1f} {ay:.1f}l{dx:.1f} {dy:.1f}")
        style = f' class="part" style="--x:{dx:.1f}px;--y:{dy:.1f}px;animation-delay:{i*.13:.2f}s"' if moves else ""
        solids.append(f"<g{style}>{''.join(part.svg)}</g>")
    guide = f'<path class="guide" d="{"".join(guides)}" stroke="{INK}" stroke-width="2" stroke-dasharray="2 6" stroke-linecap="round" opacity="0"/>' if guides else ""
    return f'<g transform="translate({cx-ox*scale:.1f} {cy-oy*scale:.1f}) scale({scale})" stroke-linejoin="round">{guide}{"".join(solids)}</g>'


CSS = (f".part{{animation:build {CYCLE}s infinite both}}.guide{{animation:guide {CYCLE}s infinite both}}"
       "@keyframes build{0%,5%{transform:translate(var(--x),var(--y));animation-timing-function:cubic-bezier(.5,0,.3,1.25)}"
       "13%{transform:translate(0,0)}80%{transform:translate(0,0);animation-timing-function:cubic-bezier(.4,0,.2,1)}"
       "88%,100%{transform:translate(var(--x),var(--y))}}"
       "@keyframes guide{0%,5%{opacity:.7}14%,80%{opacity:0}90%,100%{opacity:.7}}"
       ".ping{opacity:0;transform-box:fill-box;transform-origin:center;animation:ping 2.4s linear infinite}@keyframes ping{0%{transform:scale(.25);opacity:0}25%{opacity:.8}100%{transform:scale(1.1);opacity:0}}"
       ".blink{animation:blink 1.4s steps(1) infinite}@keyframes blink{50%{opacity:.35}}"
       ".bar{animation:bar .7s ease-in-out infinite alternate}@keyframes bar{from{transform:scaleY(.35)}}"
       ".eye{animation:eye 4s infinite}@keyframes eye{0%,92%,100%{transform:none}96%{transform:scaleY(.1)}}")


# ------------------------------------------------------------------ panels
def svg(name, w, h, title, body, bg):
    used = [c for c in ("part", "guide", "ping", "blink", "bar", "eye") if f'class="{c}"' in body]
    css = f"<style>{CSS}@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}</style>" if used else ""
    defs = "".join(f'<path id="{k}" d="{d}"/>' for k, d in glyphs.items() if d)
    glyphs.clear()
    (ASSETS / name).write_text(
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}" role="img"><title>{escape(title)}</title>{css}'
        f'<defs>{defs}</defs><rect width="{w}" height="{h}" rx="18" fill="{bg}"/>{body}</svg>\n', encoding="utf-8")


def cover(data, mobile):
    a, b = data["name"]
    title = f"{a} {b}. {data['tagline']}"
    if mobile:
        size = 340 / max(measure(a, 1, DISPLAY), measure(b, 1, DISPLAY))
        body = (scene(rover(), 205, 412, 1.2, top=274, bottom=538) + text(28, 30 + size * .75, a, size, DISPLAY) + text(28, 30 + size * 1.75, b, size, DISPLAY))
        for i, line in enumerate(wrap_text(data["tagline"], 20, 340, BOLD)):
            body += text(30, 62 + size * 1.75 + i * 26, line, 20, BOLD)
        svg("cover-m.svg", 400, 548, title, body, COLORS["accent"])
        return
    size = 410 / max(measure(a, 1, DISPLAY), measure(b, 1, DISPLAY))
    body = scene(rover(), 648, 248, 1.5, top=14, bottom=408) + text(44, 176, a, size, DISPLAY) + text(44, 176 + size * 1.02, b, size, DISPLAY)
    for i, line in enumerate(wrap_text(data["tagline"], 25, 310, BOLD)):
        body += text(47, 226 + size * 1.02 + i * 32, line, 25, BOLD)
    svg("cover.svg", 860, 420, title, body, COLORS["accent"])


def tile(p):
    w, h = 412, 400
    size = min(27, 356 / measure(p["name"], 1, DISPLAY))
    body = scene(MODELS[p["model"]](), w / 2, 146, 1.05, top=14, bottom=250) + text(28, 284, p["name"], size, DISPLAY)
    for i, line in enumerate(wrap_text(p["desc"], 16.5, 356)):
        body += text(28, 313 + i * 22, line, 16.5)
    body += text(28, 376, p["made_of"], 14.5, BOLD)
    if p["url"]:
        body += f'<path d="M{w-46} 376l14-14m-11 0h11v11" fill="none" stroke="{INK}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>'
    svg(f"p-{p['slug']}.svg", w, h, f"{p['name']}: {p['desc']}", body, COLORS["paper"])


def vault(i, v):
    body = scene(crate(), 82, 92, .72, top=10, bottom=160) + text(164, 64, v["codename"], min(21, 220 / measure(v["codename"], 1, DISPLAY)), DISPLAY)
    for k, line in enumerate(wrap_text(v["teaser"], 15.5, 220)[:3]):
        body += text(164, 92 + k * 20, line, 15.5)
    svg(f"vault-{i:02d}.svg", 412, 170, f"Private project: {v['codename']}. {v['teaser']}", body, COLORS["paper"])


def item_grid(items, x, y, cols, step_x, art):
    """Labelled bricks in columns. Returns the drawing and the height used."""
    rows, out = -(-len(items) // cols), []
    for i, item in enumerate(items):
        cx, cy = x + (i % cols) * step_x, y + (i // cols) * 50
        out.append(scene(art(i), cx + 30, cy, .8, animate=False) + text(cx + 68, cy + 6, item, 17, BOLD))
    return "".join(out), rows * 50


def also(data, mobile):
    w, cols = (400, 1) if mobile else (860, 3)
    shapes = [(2, 1), (2, 2), (3, 1), (2, 1), (1, 1), (3, 1)]
    grid, used = item_grid(data["also"], 22, 104, cols, 268, lambda i: brick(*shapes[i % 6], WHITE, ghost=True))
    svg(f"also{'-m' if mobile else ''}.svg", w, 92 + used, "Still on the workbench: " + ", ".join(data["also"]),
        text(28, 54, "Still on the workbench", 21 if mobile else 24, DISPLAY) + grid, COLORS["paper"])


def parts(data, mobile):
    w, cols, step = (400, 1, 0) if mobile else (860, 3, 268)
    palette = [COLORS[c] for c in ("white", "dark", "white", "grey", "dark")]
    shapes = [(2, 1), (3, 1), (2, 2), (1, 1), (2, 1), (1, 2), (3, 1), (2, 2), (1, 1)]
    body, y, n = text(28, 56, "What's in the box", 24 if mobile else 28, DISPLAY), 98, 0
    for label, items in (("I build with", data["building"]), ("I write", data["languages"]), ("I'm exploring", data["exploring"])):
        body += text(28, y, label, 18, BODY)
        c, s = (2, 182) if mobile and max(measure(i, 17, BOLD) for i in items) < 105 else (cols, step)
        grid, used = item_grid(items, 22, y + 38, c, s, lambda i: brick(*shapes[(i + n) % 9], palette[(i * 2 + n) % 5]))
        body += grid
        y += used + 48
        n += len(items)
    svg(f"parts{'-m' if mobile else ''}.svg", w, y - 14, skills(data), body, COLORS["accent"])


def button(link):
    w, h = 166, 64
    color = COLORS["accent" if link["primary"] else "paper"]
    body = (f'<rect x="2" y="9" width="{w-4}" height="{h-11}" rx="14" fill="{tint(color, .32)}" stroke="{INK}" stroke-width="2.500"/>'
            f'<rect x="2" y="2" width="{w-4}" height="{h-12}" rx="14" fill="{color}" stroke="{INK}" stroke-width="2.500"/>').replace(".500", ".5")
    svg(f"go-{link['slug']}.svg", w, h, link["label"], body + text(w / 2, 34, link["label"], 18, BOLD, anchor="middle"), "none")


# ------------------------------------------------------------------ README
def skills(data):
    return f"Builds with: {', '.join(data['building'])}. Languages: {', '.join(data['languages'])}. Exploring: {', '.join(data['exploring'])}"


def img(path, alt, width):
    return f'<img src="./assets/{path}" alt="{escape(alt)}" width="{width}">'


def responsive(name, alt):
    return (f'<picture><source media="(max-width: 640px)" srcset="./assets/{name}-m.svg">'
            f'{img(name + ".svg", alt, "100%")}</picture>')


def linked(item, inner):
    return f'<a href="{escape(item["url"])}">{inner}</a>' if item["url"] else inner


def fill(readme, marker, items):
    pattern = re.compile(rf"(<!-- {marker}:start -->).*?(<!-- {marker}:end -->)", re.S)
    if not pattern.search(readme):
        raise SystemExit(f"README.md is missing the '{marker}' markers")
    content = '<p align="center">\n' + "\n".join(items) + "\n</p>\n" if items else ""
    return pattern.sub(lambda m: f"{m[1]}\n{content}{m[2]}", readme)


def main():
    data = json.loads((ROOT / "data/projects.json").read_text(encoding="utf-8"))
    ASSETS.mkdir(exist_ok=True)
    for old in ASSETS.glob("*.svg"):
        old.unlink()
    for mobile in (False, True):
        cover(data, mobile), also(data, mobile), parts(data, mobile)
    for p in data["projects"]:
        tile(p)
    for i, v in enumerate(data["vault"], 1):
        vault(i, v)
    for link in data["links"]:
        button(link)

    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    readme = fill(readme, "cover", [responsive("cover", f"{' '.join(data['name'])}. {data['tagline']}")])
    readme = fill(readme, "projects", [linked(p, img(f"p-{p['slug']}.svg", f"{p['name']}: {p['desc']} {p['made_of']}.", 412)) for p in data["projects"]])
    readme = fill(readme, "vault", [img(f"vault-{i:02d}.svg", f"Private project: {v['codename']}. {v['teaser']}", 412) for i, v in enumerate(data["vault"], 1)])
    readme = fill(readme, "also", [responsive("also", "Still on the workbench: " + ", ".join(data["also"]))])
    readme = fill(readme, "parts", [responsive("parts", skills(data))])
    readme = fill(readme, "links", [linked(l, img(f"go-{l['slug']}.svg", l["label"], 166)) for l in data["links"]])
    (ROOT / "README.md").write_text(readme, encoding="utf-8")


if __name__ == "__main__":
    main()
