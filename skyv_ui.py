# -*- coding: utf-8 -*-
"""Canvas-drawn visual toolkit and animated 2D/3D scenes for skyV.

Only Tkinter Canvas primitives are used, so the app keeps its tiny dependency
list while gaining rounded glass panels, gradients, vector icons, floating
2D shapes and real perspective-projected 3D wireframes.
"""

import math
import random
import tkinter.font as tkfont


# ---------------------------------------------------------------------------
# Colour helpers
# ---------------------------------------------------------------------------
def hex_to_rgb(value):
    value = value.lstrip("#")
    return tuple(int(value[i:i + 2], 16) for i in (0, 2, 4))


def rgb_to_hex(rgb):
    r, g, b = (max(0, min(255, int(round(v)))) for v in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def blend(c1, c2, t):
    t = max(0.0, min(1.0, float(t)))
    a, b = hex_to_rgb(c1), hex_to_rgb(c2)
    return rgb_to_hex((a[i] + (b[i] - a[i]) * t for i in range(3)))


def stops_color(stops, t):
    """Sample a gradient at t in [0, 1] from evenly spaced hex stops."""
    t = max(0.0, min(1.0, float(t)))
    if len(stops) == 1:
        return stops[0]
    pos = t * (len(stops) - 1)
    i = min(int(pos), len(stops) - 2)
    return blend(stops[i], stops[i + 1], pos - i)


# ---------------------------------------------------------------------------
# Rounded rectangles + gradient fills
# ---------------------------------------------------------------------------
def rounded_points(x1, y1, x2, y2, r, steps=6):
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    r = max(0.0, min(float(r), (x2 - x1) / 2.0, (y2 - y1) / 2.0))
    if r <= 0.01:
        return [x1, y1, x2, y1, x2, y2, x1, y2]
    pts = []
    corners = (
        (x1 + r, y1 + r, 180, 270),
        (x2 - r, y1 + r, 270, 360),
        (x2 - r, y2 - r, 0, 90),
        (x1 + r, y2 - r, 90, 180),
    )
    for cx, cy, a0, a1 in corners:
        for i in range(steps + 1):
            ang = math.radians(a0 + (a1 - a0) * i / steps)
            pts.extend((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    return pts


def round_rect(canvas, x1, y1, x2, y2, r=14, tags=(), **kw):
    pts = rounded_points(x1, y1, x2, y2, r)
    if "joinstyle" not in kw:
        kw["joinstyle"] = "round"
    return canvas.create_polygon(pts, tags=tags, **kw)


def gradient_rrect(canvas, x1, y1, x2, y2, r, stops, tags=(), steps=44):
    """Horizontal multi-stop gradient clipped into a rounded rectangle.

    Vertical strips follow the rounded outline (2px strips at the caps) and a
    rounded middle section uses wider strips. Returns the created item ids.
    """
    if x2 <= x1 or y2 <= y1:
        return []
    w = x2 - x1
    r = max(0.0, min(float(r), w / 2.0, (y2 - y1) / 2.0))
    ids = [round_rect(canvas, x1, y1, x2, y2, r, fill=stops_color(stops, 0.5),
                      outline="", tags=tags)]
    spans = []
    cap = 1.5
    x = x1
    while x < x1 + r - 1e-6:
        spans.append((x, min(x + cap, x1 + r)))
        x += cap
    x = x2 - r
    while x < x2 - 1e-6:
        spans.append((x, min(x + cap, x2)))
        x += cap
    mid_a, mid_b = x1 + r, x2 - r
    if mid_b > mid_a:
        n = max(1, int(steps))
        sw = (mid_b - mid_a) / n
        for i in range(n):
            spans.append((mid_a + i * sw, mid_a + (i + 1) * sw))
    for xa, xb in spans:
        xm = (xa + xb) / 2.0
        col = stops_color(stops, (xm - x1) / w)
        ids.append(canvas.create_rectangle(xa, y1, xb + 0.6, y2, fill=col,
                                           outline=col, width=0, tags=tags))
    return ids


def wrap_text(font_obj, text, max_width):
    """Greedy word-wrap for canvas text items."""
    words = str(text or "").split()
    if not words:
        return [""]
    lines, cur = [], words[0]
    for w in words[1:]:
        trial = cur + " " + w
        if font_obj.measure(trial) <= max_width:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    lines.append(cur)
    return lines


def fit_text(font_obj, text, max_width):
    """Truncate text with an ellipsis so it fits max_width pixels."""
    text = " ".join(str(text or "").split())
    if max_width <= 0:
        return ""
    if font_obj.measure(text) <= max_width:
        return text
    ell = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font_obj.measure(text[:mid].rstrip() + ell) <= max_width:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ell


# ---------------------------------------------------------------------------
# Vector icons drawn on a Canvas
# ---------------------------------------------------------------------------
def draw_icon(canvas, name, cx, cy, s, color, width=2.0, tags=()):
    """Draw a crisp line/solid icon in a box of size s centred at (cx, cy)."""
    ids = []

    def line(*pts, **kw):
        flat = []
        for x, y in pts:
            flat.extend((cx + x * s, cy + y * s))
        ids.append(canvas.create_line(
            *flat, fill=color, width=kw.get("w", width),
            capstyle="round", joinstyle="round", tags=tags))

    def oval(dx, dy, rx, ry, fill="", outline=None, w=None):
        ids.append(canvas.create_oval(
            cx + (dx - rx) * s, cy + (dy - ry) * s,
            cx + (dx + rx) * s, cy + (dy + ry) * s,
            fill=fill, outline=color if outline is None else outline,
            width=width if w is None else w, tags=tags))

    def poly(pts, fill="", outline=None, w=None):
        flat = []
        for x, y in pts:
            flat.extend((cx + x * s, cy + y * s))
        ids.append(canvas.create_polygon(
            flat, fill=fill, outline=color if outline is None else outline,
            width=width if w is None else w, joinstyle="round", tags=tags))

    if name == "download":
        line((0, -0.44), (0, 0.10))
        line((-0.26, -0.10), (0, 0.18), (0.26, -0.10))
        line((-0.40, 0.22), (-0.40, 0.40), (0.40, 0.40), (0.40, 0.22))
    elif name == "video":
        oval(0, 0, 0.44, 0.44)
        poly([(-0.15, -0.21), (0.25, 0), (-0.15, 0.21)], fill=color, outline="")
    elif name == "music":
        line((0.08, -0.30), (0.08, 0.24))
        line((0.38, -0.40), (0.38, 0.14))
        line((0.08, -0.30), (0.38, -0.40))
        line((0.08, -0.13), (0.38, -0.23))
        oval(-0.09, 0.25, 0.17, 0.13, fill=color, outline="")
        oval(0.21, 0.15, 0.17, 0.13, fill=color, outline="")
    elif name == "convert":
        line((-0.40, -0.18), (0.36, -0.18))
        line((0.14, -0.37), (0.38, -0.18), (0.14, 0.01))
        line((0.40, 0.18), (-0.36, 0.18))
        line((-0.14, -0.01), (-0.38, 0.18), (-0.14, 0.37))
    elif name == "paste":
        poly([(-0.30, -0.32), (0.30, -0.32), (0.30, 0.42), (-0.30, 0.42)],
             fill="", outline=color)
        poly([(-0.14, -0.45), (0.14, -0.45), (0.14, -0.28), (-0.14, -0.28)],
             fill=color, outline="")
        line((-0.14, 0.00), (0.14, 0.00))
        line((-0.14, 0.18), (0.14, 0.18))
    elif name == "folder":
        poly([(-0.44, -0.30), (-0.10, -0.30), (0.02, -0.18), (0.44, -0.18),
              (0.44, 0.34), (-0.44, 0.34)], fill="", outline=color)
    elif name == "chevron":
        line((-0.30, -0.14), (0, 0.18), (0.30, -0.14))
    elif name == "pause":
        ids.append(canvas.create_rectangle(cx - 0.28 * s, cy - 0.32 * s,
                                           cx - 0.08 * s, cy + 0.32 * s,
                                           fill=color, outline="", tags=tags))
        ids.append(canvas.create_rectangle(cx + 0.08 * s, cy - 0.32 * s,
                                           cx + 0.28 * s, cy + 0.32 * s,
                                           fill=color, outline="", tags=tags))
    elif name == "play":
        poly([(-0.22, -0.34), (0.36, 0), (-0.22, 0.34)], fill=color, outline="")
    elif name == "x":
        line((-0.30, -0.30), (0.30, 0.30))
        line((-0.30, 0.30), (0.30, -0.30))
    elif name == "trash":
        line((-0.34, -0.28), (0.34, -0.28))
        line((-0.12, -0.28), (-0.10, -0.40), (0.10, -0.40), (0.12, -0.28))
        poly([(-0.25, -0.22), (-0.21, 0.38), (0.21, 0.38), (0.25, -0.22)],
             fill="", outline=color)
        line((-0.08, -0.08), (-0.08, 0.24))
        line((0.08, -0.08), (0.08, 0.24))
    elif name == "open":
        line((-0.40, 0.02), (-0.40, 0.38), (0.34, 0.38), (0.34, 0.12))
        line((-0.08, 0.10), (0.36, -0.34))
        line((0.08, -0.38), (0.40, -0.38), (0.40, -0.06))
    elif name == "check":
        line((-0.36, 0.02), (-0.10, 0.28), (0.38, -0.28))
    elif name == "alert":
        poly([(-0.40, 0.36), (0, -0.38), (0.40, 0.36)], fill="", outline=color)
        line((0, -0.12), (0, 0.12))
        oval(0, 0.24, 0.035, 0.035, fill=color, outline="")
    elif name == "clock":
        oval(0, 0, 0.40, 0.40)
        line((0, 0), (0, -0.22))
        line((0, 0), (0.17, 0.08))
    elif name == "queue":
        for yy in (-0.26, 0.0, 0.26):
            oval(-0.32, yy, 0.065, 0.065, fill=color, outline="")
            line((-0.14, yy), (0.40, yy))
    elif name == "globe":
        oval(0, 0, 0.42, 0.42)
        line((-0.42, 0), (0.42, 0))
        oval(0, 0, 0.19, 0.42)
    elif name == "search":
        oval(-0.08, -0.08, 0.30, 0.30)
        line((0.14, 0.14), (0.42, 0.42))
    elif name == "sparkle":
        poly([(0, -0.44), (0.10, -0.10), (0.44, 0), (0.10, 0.10),
              (0, 0.44), (-0.10, 0.10), (-0.44, 0), (-0.10, -0.10)],
             fill=color, outline="")
    elif name == "bolt":
        poly([(0.10, -0.46), (-0.30, 0.06), (-0.04, 0.06), (-0.12, 0.46),
              (0.30, -0.08), (0.04, -0.08)], fill=color, outline="")
    elif name == "shield":
        poly([(-0.34, -0.34), (0, -0.46), (0.34, -0.34), (0.30, 0.10),
              (0, 0.44), (-0.30, 0.10)], fill="", outline=color)
        line((-0.14, 0.0), (-0.03, 0.12), (0.16, -0.10), w=max(1.6, width * 0.85))
    elif name == "ring":
        oval(0, 0, 0.36, 0.36)
    return ids


# ---------------------------------------------------------------------------
# 3D wireframe geometry (perspective projected)
# ---------------------------------------------------------------------------
def _make_shapes():
    shapes = {}

    cube_v = [(x, y, z) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)]
    cube_e = []
    for i, a in enumerate(cube_v):
        for j in range(i + 1, len(cube_v)):
            b = cube_v[j]
            if sum(1 for k in range(3) if a[k] != b[k]) == 1:
                cube_e.append((i, j))
    shapes["cube"] = (cube_v, cube_e, 1.732)

    octa_v = [(1, 0, 0), (-1, 0, 0), (0, 1, 0), (0, -1, 0), (0, 0, 1), (0, 0, -1)]
    octa_e = [(i, j) for i in range(6) for j in range(i + 1, 6)
              if not (octa_v[i][0] == -octa_v[j][0] and octa_v[i][1] == -octa_v[j][1]
                      and octa_v[i][2] == -octa_v[j][2])]
    shapes["octa"] = (octa_v, octa_e, 1.0)

    phi = (1.0 + math.sqrt(5.0)) / 2.0
    ico_v = []
    for a in (-1, 1):
        for b in (-phi, phi):
            ico_v.extend([(0, a, b), (a, b, 0), (b, 0, a)])
    ico_e = []
    for i, a in enumerate(ico_v):
        for j in range(i + 1, len(ico_v)):
            b = ico_v[j]
            if abs(sum((a[k] - b[k]) ** 2 for k in range(3)) - 4.0) < 0.05:
                ico_e.append((i, j))
    shapes["ico"] = (ico_v, ico_e, math.sqrt(1.0 + phi * phi))

    tor_v, tor_e = [], []
    us, vs = 10, 4
    for iu in range(us):
        u = 2.0 * math.pi * iu / us
        for iv in range(vs):
            v = 2.0 * math.pi * iv / vs
            rr = 1.0 + 0.40 * math.cos(v)
            tor_v.append((rr * math.cos(u), 0.40 * math.sin(v), rr * math.sin(u)))
    for iu in range(us):
        for iv in range(vs):
            a = iu * vs + iv
            tor_e.append((a, ((iu + 1) % us) * vs + iv))
            tor_e.append((a, iu * vs + (iv + 1) % vs))
    shapes["torus"] = (tor_v, tor_e, 1.42)
    return shapes


SHAPES = _make_shapes()


# ---------------------------------------------------------------------------
# Animated background scene: gradient, glow blobs, stars, 2D shapes, 3D objects
# ---------------------------------------------------------------------------
class BackgroundScene:
    def __init__(self, canvas, colors):
        self.canvas = canvas
        self.c = colors
        self.w = 0
        self.h = 0
        self.built = False
        self.stars = []
        self.shapes2d = []
        self.objects = []
        self.frame = 0

    def draw_backdrop(self, w, h):
        """Repaint static gradient + soft glow blobs (tag bggrad)."""
        c = self.canvas
        c.delete("bggrad")
        self.w, self.h = w, h
        top = self.c["bg_top"]
        bottom = self.c["bg_bottom"]
        bands = max(24, h // 16)
        for i in range(bands):
            ya = h * i / bands
            yb = h * (i + 1) / bands + 1
            col = blend(top, bottom, i / max(1, bands - 1))
            c.create_rectangle(0, ya, w, yb, fill=col, outline=col, width=0,
                               tags=("bggrad",))
        # soft radial-ish glow blobs built from concentric ovals
        blobs = (
            (w * 0.05, h * 0.02, 330, "#1B4B8F", 9),   # top-left cyan-blue
            (w * 0.96, h * 0.10, 300, "#5B2A8F", 9),   # top-right violet
            (w * 0.46, h * 1.0, 420, "#123C7A", 10),   # bottom blue
            (w * 0.72, h * 0.52, 260, "#4A1D63", 8),   # mid magenta haze
        )
        for cx, cy, rad, tint, rings in blobs:
            for i in range(rings, 0, -1):
                t = i / rings
                rr = rad * t
                col = blend(self.c["bg_mid"], tint, 0.24 * (1.0 - t) ** 1.5)
                c.create_oval(cx - rr, cy - rr * 0.72, cx + rr, cy + rr * 0.72,
                              fill=col, outline="", tags=("bggrad",))
        # bottom-up raised tag order: move gradient items behind glow blobs
        c.tag_lower("bggrad")

    def build(self):
        c = self.canvas
        c.delete("bgfx")
        self.stars, self.shapes2d, self.objects = [], [], []
        self.built = False
        w, h = self.w, self.h
        if w < 50 or h < 50:
            return
        bg = self.c["bg_mid"]
        rnd = random.Random(20261225)

        # --- twinkling stars (mostly visible in margins / header / footer) ---
        for i in range(64):
            x = rnd.uniform(0, w)
            y = rnd.uniform(0, h)
            r = rnd.choice((0.9, 1.1, 1.1, 1.5, 1.9))
            col = blend(bg, rnd.choice(("#FFFFFF", "#A5D8FF", "#C4B5FD")),
                        rnd.uniform(0.35, 0.80))
            it = c.create_oval(x - r, y - r, x + r, y + r, fill=col,
                               outline="", tags=("bgfx",))
            self.stars.append([it, x, y, r, rnd.uniform(0, 6.28),
                               rnd.uniform(0.7, 1.9), col])

        # --- 2D floating geometric shapes ---
        specs = (
            ("ring", 0.115, 0.165, 12, "#38BDF8", 0.35),
            ("diamond", 0.49, 0.088, 9, "#A855F7", -0.55),
            ("ring", 0.86, 0.105, 10, "#EC4899", 0.45),
            ("tri", 0.665, 0.058, 8, "#38BDF8", -0.40),
            ("plus", 0.955, 0.50, 10, "#38BDF8", 0.50),
            ("ring", 0.030, 0.44, 12, "#EC4899", 0.35),
            ("diamond", 0.022, 0.78, 9, "#A855F7", -0.45),
            ("plus", 0.978, 0.82, 8, "#EC4899", 0.50),
            ("tri", 0.505, 0.945, 8, "#38BDF8", 0.40),
            ("ring", 0.425, 0.962, 7, "#A855F7", 0.40),
        )
        for kind, fx, fy, size, color, spin in specs:
            if kind == "ring":
                it = c.create_oval(0, 0, 0, 0, outline=blend(bg, color, 0.55),
                                   width=1.4, tags=("bgfx",))
            else:
                it = c.create_polygon(0, 0, 0, 0, 0, 0, outline=blend(bg, color, 0.55),
                                      fill="", width=1.4, joinstyle="round",
                                      tags=("bgfx",))
            self.shapes2d.append({
                "item": it, "kind": kind, "x": fx * w, "y": fy * h,
                "size": size, "angle": rnd.uniform(0, 6.28), "spin": spin,
                "phase": rnd.uniform(0, 6.28),
            })

        # --- 3D wireframe objects placed in open areas around the panels ---
        defs = (
            ("torus", 0.515, 0.040, 23, ("#4FC3F7", "#7C83FF"), 1.0, (0.45, 0.80, 0.25)),
            ("ico", 0.605, 0.040, 14, ("#F472B6", "#A855F7"), 1.35, (0.55, -0.75, 0.35)),
            ("octa", 0.012, 0.66, 23, ("#38BDF8", "#6366F1"), 1.15, (0.50, 0.65, 0.40)),
            ("cube", 0.988, 0.37, 21, ("#A855F7", "#EC4899"), 1.2, (0.60, 0.55, 0.30)),
            ("torus", 0.50, 0.962, 14, ("#6366F1", "#38BDF8"), 1.1, (0.55, 0.72, -0.35)),
        )
        for name, fx, fy, radius, pal, alpha, speeds in defs:
            verts, edges, extent = SHAPES[name]
            items = []
            ecols = []
            for i, _e in enumerate(edges):
                col = blend(bg, pal[i % 2], alpha * 0.68)
                ecols.append(col)
                items.append(c.create_line(0, 0, 0, 0, fill=col, width=1.35,
                                           capstyle="round", tags=("bgfx",)))
            self.objects.append({
                "name": name, "verts": verts, "edges": edges, "extent": extent,
                "cx": fx * w, "cy": fy * h, "radius": radius, "items": items,
                "ecols": ecols, "rot": [rnd.uniform(0, 6.28) for _ in range(3)],
                "speed": speeds,
            })
        self.built = True
        c.tag_lower("bgfx")
        c.tag_lower("bggrad")
        self.tick(self._now(), force=True)

    @staticmethod
    def _now():
        import time
        return time.perf_counter()

    def tick(self, now, force=False):
        if not self.built:
            return
        self.frame += 1
        c = self.canvas
        t = now
        # stars twinkle (radius only, cheap)
        for i, s in enumerate(self.stars):
            it, x, y, r, ph, sp, col = s
            k = 0.65 + 0.45 * math.sin(t * sp * 1.7 + ph)
            rr = r * k
            c.coords(it, x - rr, y - rr, x + rr, y + rr)
            if self.frame % 5 == i % 5:
                c.itemconfigure(it, fill=blend(self.c["bg_mid"], col, 0.55 + 0.45 * k))
        # 2D shapes drift + spin
        for sh in self.shapes2d:
            cx = sh["x"] + 7.0 * math.sin(t * 0.45 + sh["phase"])
            cy = sh["y"] + 5.0 * math.cos(t * 0.38 + sh["phase"] * 1.3)
            ang = sh["angle"] + t * sh["spin"]
            size = sh["size"]
            if sh["kind"] == "ring":
                rr = size * (0.9 + 0.1 * math.sin(t * 0.9 + sh["phase"]))
                c.coords(sh["item"], cx - rr, cy - rr, cx + rr, cy + rr)
                continue
            if sh["kind"] == "diamond":
                base = [(0, -1), (0.78, 0), (0, 1), (-0.78, 0)]
            elif sh["kind"] == "tri":
                base = [(0, -1), (0.9, 0.72), (-0.9, 0.72)]
            else:  # plus
                base = [(-0.3, -1), (0.3, -1), (0.3, -0.3), (1, -0.3), (1, 0.3),
                        (0.3, 0.3), (0.3, 1), (-0.3, 1), (-0.3, 0.3), (-1, 0.3),
                        (-1, -0.3), (-0.3, -0.3)]
            ca, sa = math.cos(ang), math.sin(ang)
            flat = []
            for px, py in base:
                flat.extend((cx + (px * ca - py * sa) * size,
                             cy + (px * sa + py * ca) * size))
            c.coords(sh["item"], *flat)
        # 3D wireframes
        for o in self.objects:
            rx = o["rot"][0] + t * o["speed"][0]
            ry = o["rot"][1] + t * o["speed"][1]
            rz = o["rot"][2] + t * o["speed"][2]
            cx_, sx_ = math.cos(rx), math.sin(rx)
            cy_, sy_ = math.cos(ry), math.sin(ry)
            cz_, sz_ = math.cos(rz), math.sin(rz)
            D = 5.0
            scale = (o["radius"] / o["extent"]) * 0.80
            proj = []
            for x, y, z in o["verts"]:
                y, z = y * cx_ - z * sx_, y * sx_ + z * cx_
                x, z = x * cy_ + z * sy_, -x * sy_ + z * cy_
                x, y = x * cz_ - y * sz_, x * sz_ + y * cz_
                f = D / (D - z)
                proj.append((o["cx"] + x * scale * f, o["cy"] + y * scale * f))
            for item, (a, b) in zip(o["items"], o["edges"]):
                pa, pb = proj[a], proj[b]
                c.coords(item, pa[0], pa[1], pb[0], pb[1])
            if force and self.frame == 1:
                pass


# ---------------------------------------------------------------------------
# Empty-queue animated scene: 3D gyroscope rings, gem core and orbiting shapes
# ---------------------------------------------------------------------------
class EmptyScene:
    def __init__(self, canvas, colors, w, h):
        self.canvas = canvas
        self.c = colors
        self.w = w
        self.h = h
        self.cx = w * 0.5
        self.cy = max(112.0, min(h * 0.36, h - 200.0))
        self.R = max(44.0, min(70.0, w * 0.12, h * 0.15))
        self.rings = []
        self.core_edges = []
        self.orbits = []
        self.floaters = []
        self.seg = 30
        self._build()

    def _build(self):
        c = self.canvas
        c.delete("emptyart")
        tags = ("emptyart",)
        cx, cy, R = self.cx, self.cy, self.R
        self.frame = 0
        # soft glow disks behind art
        for rr, tint, stip in ((R + 52, "#1E4E9E", "gray12"), (R + 30, "#2D4DB8", "gray12"),
                               (R + 9, "#3C63D6", "gray25")):
            c.create_oval(cx - rr, cy - rr, cx + rr, cy + rr, fill=tint,
                          outline="", stipple=stip, tags=tags)
        # dashed orbit rings (2D)
        self.dash_rings = []
        for rr, col, dash in ((R + 44, "#2B4B8A", (2, 7)), (R + 24, "#24407A", (1, 5))):
            it = c.create_oval(cx - rr, cy - rr * 0.72, cx + rr, cy + rr * 0.72,
                               outline=col, width=1.3, dash=dash, tags=tags)
            self.dash_rings.append((it, rr))
        # 3D gyroscope rings (great circles with their own rotations)
        ring_defs = (
            ("#38BDF8", R, 2.4, (0.55, 0.90, 0.30)),
            ("#A855F7", R * 0.92, 2.1, (-0.70, 0.55, 0.45)),
            ("#EC4899", R * 0.84, 1.9, (0.45, -0.75, 0.55)),
        )
        for k, (col, rad, width, speed) in enumerate(ring_defs):
            pts = [(math.cos(2 * math.pi * i / self.seg), 0.0,
                    math.sin(2 * math.pi * i / self.seg)) for i in range(self.seg)]
            items = []
            for i in range(self.seg):
                items.append(c.create_line(0, 0, 0, 0, fill=col, width=width,
                                           capstyle="round", tags=tags))
            dot = c.create_oval(0, 0, 0, 0, fill="#FFFFFF", outline=col, width=2,
                                tags=tags)
            self.rings.append({"pts": pts, "items": items, "dot": dot, "rad": rad,
                               "rot": [k * 1.1, k * 0.7, 0.2 * k], "speed": speed,
                               "color": col, "seg": self.seg})
        # core 3D gem (icosahedron)
        ico_v, ico_e, extent = SHAPES["ico"]
        core_r = R * 0.34
        for _e in ico_e:
            self.core_edges.append(c.create_line(
                0, 0, 0, 0, fill=blend("#0B1530", "#B9E6FF", 0.78), width=1.6,
                capstyle="round", tags=tags))
        self.core = {"verts": ico_v, "edges": ico_e, "radius": core_r,
                     "rot": [0.3, 0.5, 0.2], "speed": (0.9, 0.7, 0.35)}
        self.core_dot_glow = c.create_oval(cx - core_r * 0.55, cy - core_r * 0.55,
                                           cx + core_r * 0.55, cy + core_r * 0.55,
                                           outline=blend("#0B1530", "#38BDF8", 0.45),
                                           width=1.2, dash=(2, 4), tags=tags)
        self.core_dot = c.create_oval(cx - 4, cy - 4, cx + 4, cy + 4, fill="#E0F2FE",
                                      outline="#7DD3FC", width=1.5, tags=tags)
        # orbiting 2D dots / diamonds
        self.orbit_defs = (
            (R + 44, 0.0, 0.55, 4.2, "#38BDF8", "dot"),
            (R + 30, 2.2, -0.42, 3.4, "#F472B6", "diamond"),
            (R + 36, 4.3, 0.32, 3.8, "#FBBF24", "dot"),
        )
        for rad, ph, spd, size, col, kind in self.orbit_defs:
            if kind == "diamond":
                it = c.create_polygon(0, 0, 0, 0, 0, 0, 0, 0, fill=col, outline="",
                                      tags=tags)
            else:
                it = c.create_oval(0, 0, 0, 0, fill=col, outline="", tags=tags)
            self.orbits.append({"item": it, "rad": rad, "phase": ph, "speed": spd,
                                "size": size, "kind": kind})
        # floating 2D icons/symbols around the art
        f_specs = (
            ("music", -1.25, -0.74, 17, "#F472B6"),
            ("play", 1.20, -0.82, 13, "#38BDF8"),
            ("download", 1.30, 0.58, 15, "#A855F7"),
            ("sparkle", -1.28, 0.62, 13, "#FBBF24"),
            ("ring", -0.72, -1.15, 8, "#38BDF8"),
            ("plus", 0.80, -1.18, 8, "#EC4899"),
            ("diamond", 0.10, 1.16, 8, "#A855F7"),
        )
        for name, fx, fy, size, col in f_specs:
            x0 = cx + fx * R
            y0 = cy + fy * R
            group = []
            if name == "ring":
                group.append(c.create_oval(x0 - size, y0 - size, x0 + size, y0 + size,
                                           outline=col, width=1.6, tags=tags))
            elif name == "plus":
                group.append(c.create_line(x0 - size, y0, x0 + size, y0, fill=col,
                                           width=1.7, capstyle="round", tags=tags))
                group.append(c.create_line(x0, y0 - size, x0, y0 + size, fill=col,
                                           width=1.7, capstyle="round", tags=tags))
            elif name == "diamond":
                group.append(c.create_polygon(x0, y0 - size, x0 + size * 0.75, y0,
                                              x0, y0 + size, x0 - size * 0.75, y0,
                                              outline=col, fill="", width=1.6,
                                              tags=tags))
            else:
                col_dim = blend(self.c["panel"], col, 0.85)
                group.extend(draw_icon(c, name, x0, y0, size, col_dim, width=1.7,
                                       tags=tags))
            self.floaters.append({"items": group, "x": x0, "y": y0,
                                  "phase": (fx + fy) * 2.0, "last_dx": 0.0,
                                  "last_dy": 0.0})
        self.tick(self._now())

    @staticmethod
    def _now():
        import time
        return time.perf_counter()

    def tick(self, now):
        c = self.canvas
        t = now
        self.frame += 1
        cx, cy, R = self.cx, self.cy, self.R
        D = 4.6

        # gyroscope rings
        for ring in self.rings:
            rx = ring["rot"][0] + t * ring["speed"][0]
            ry = ring["rot"][1] + t * ring["speed"][1]
            rz = ring["rot"][2] + t * ring["speed"][2]
            cx_, sx_ = math.cos(rx), math.sin(rx)
            cy_, sy_ = math.cos(ry), math.sin(ry)
            cz_, sz_ = math.cos(rz), math.sin(rz)
            rad = ring["rad"]
            pts = []
            for x, y, z in ring["pts"]:
                y, z = y * cx_ - z * sx_, y * sx_ + z * cx_
                x, z = x * cy_ + z * sy_, -x * sy_ + z * cy_
                x, y = x * cz_ - y * sz_, x * sz_ + y * cz_
                f = D / (D - z * 1.1)
                pts.append((cx + x * rad * f, cy + y * rad * f))
            n = ring["seg"]
            for i, item in enumerate(ring["items"]):
                pa, pb = pts[i], pts[(i + 1) % n]
                c.coords(item, pa[0], pa[1], pb[0], pb[1])
            # bright comet dot on each ring
            di = int((t * 0.55 + ring["rot"][0]) * 7) % n
            dx, dy = pts[di]
            c.coords(ring["dot"], dx - 3.4, dy - 3.4, dx + 3.4, dy + 3.4)

        # core gem
        co = self.core
        rx = co["rot"][0] + t * co["speed"][0]
        ry = co["rot"][1] + t * co["speed"][1]
        rz = co["rot"][2] + t * co["speed"][2]
        cx_, sx_ = math.cos(rx), math.sin(rx)
        cy_, sy_ = math.cos(ry), math.sin(ry)
        cz_, sz_ = math.cos(rz), math.sin(rz)
        scale = (co["radius"] / 1.902) * 0.86
        proj = []
        for x, y, z in co["verts"]:
            y, z = y * cx_ - z * sx_, y * sx_ + z * cx_
            x, z = x * cy_ + z * sy_, -x * sy_ + z * cy_
            x, y = x * cz_ - y * sz_, x * sz_ + y * cz_
            f = D / (D - z)
            proj.append((cx + x * scale * f, cy + y * scale * f))
        for item, (a, b) in zip(self.core_edges, co["edges"]):
            pa, pb = proj[a], proj[b]
            c.coords(item, pa[0], pa[1], pb[0], pb[1])

        # orbiting shapes
        for ob in self.orbits:
            ang = ob["phase"] + t * ob["speed"]
            ox = cx + math.cos(ang) * ob["rad"]
            oy = cy + math.sin(ang) * ob["rad"] * 0.72
            s = ob["size"]
            if ob["kind"] == "diamond":
                c.coords(ob["item"], ox, oy - s, ox + s * 0.72, oy, ox, oy + s,
                         ox - s * 0.72, oy)
            else:
                c.coords(ob["item"], ox - s, oy - s, ox + s, oy + s)
        # gentle bobbing floaters
        for fl in self.floaters:
            dx = 4.0 * math.sin(t * 0.9 + fl["phase"])
            dy = 6.0 * math.cos(t * 0.7 + fl["phase"] * 1.4)
            ddx, ddy = dx - fl["last_dx"], dy - fl["last_dy"]
            if abs(ddx) > 0.01 or abs(ddy) > 0.01:
                for it in fl["items"]:
                    c.move(it, ddx, ddy)
                fl["last_dx"], fl["last_dy"] = dx, dy
