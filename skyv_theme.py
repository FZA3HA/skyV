"""skyV 2D/3D theme. Pure Tkinter, no extra packages. Run this file for a preview."""
import math
import random
import tkinter as tk

BG, PANEL, FIELD, LINE = "#080D1C", "#111A33", "#0B1226", "#263659"
TEXT, MUTED = "#EEF4FF", "#8796BA"
BLUE, CYAN, VIOLET, GREEN, RED = "#3D7BFF", "#3FE0FF", "#8B5CF6", "#2FD58A", "#FF5C72"
FONT = "Tajawal"


def mix(a, b, t):
    """Blend two #RRGGBB colours, t from 0 to 1."""
    return "#" + "".join(
        f"{int(int(a[i:i+2], 16) + (int(b[i:i+2], 16) - int(a[i:i+2], 16)) * t):02x}"
        for i in (1, 3, 5))


def rounded(c, x1, y1, x2, y2, r, **kw):
    r = max(0, min(r, (x2 - x1) / 2, (y2 - y1) / 2))
    p = (x1+r, y1, x2-r, y1, x2, y1, x2, y1+r, x2, y2-r, x2, y2,
         x2-r, y2, x1+r, y2, x1, y2, x1, y2-r, x1, y1+r, x1, y1)
    return c.create_polygon(p, smooth=True, **kw)


class Button3D(tk.Canvas):
    """Raised button that sinks when pressed. Also used for segmented choices."""

    def __init__(self, parent, text, command=None, color=BLUE, width=140,
                 height=44, bg=PANEL, font=(FONT, 11, "bold")):
        super().__init__(parent, width=width, height=height, bg=bg,
                         highlightthickness=0, cursor="hand2", takefocus=1)
        self.text, self.command, self.color, self.font = text, command, color, font
        self.hover = self.down = False
        for seq, fn in (("<Configure>", lambda e: self.draw()),
                        ("<Enter>", lambda e: self._set(hover=True)),
                        ("<Leave>", lambda e: self._set(hover=False, down=False)),
                        ("<ButtonPress-1>", lambda e: self._set(down=True)),
                        ("<ButtonRelease-1>", self._release),
                        ("<FocusIn>", lambda e: self.draw()),
                        ("<FocusOut>", lambda e: self.draw()),
                        ("<Return>", lambda e: self._run()),
                        ("<space>", lambda e: self._run())):
            self.bind(seq, fn)

    def _set(self, **kw):
        self.__dict__.update(kw)
        self.draw()

    def _run(self):
        if self.command:
            self.command()

    def _release(self, e):
        fire = self.down and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height()
        self._set(down=False)
        if fire:
            self._run()

    def set_text(self, text):
        self._set(text=text)

    def set_color(self, color):
        self._set(color=color)

    def draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 1 else int(self["width"])
        h = self.winfo_height() if self.winfo_height() > 1 else int(self["height"])
        y = 4 if self.down else 0
        face = mix(self.color, "#FFFFFF", .12) if self.hover else self.color
        rounded(self, 2, 6, w-2, h-1, 12, fill=mix(self.color, "#000000", .55))
        rounded(self, 2, 1+y, w-2, h-6+y, 12, fill=face,
                outline=CYAN if self.focus_get() is self else mix(face, "#FFFFFF", .25))
        self.create_line(14, 4+y, w-14, 4+y, fill=mix(face, "#FFFFFF", .4))
        self.create_text(w/2, (h-5)/2+y, text=self.text, fill=TEXT, font=self.font)


class Progress3D(tk.Canvas):
    """Glossy tube progress bar. set(percent, state)."""
    COLORS = {"active": BLUE, "done": GREEN, "error": RED, "paused": VIOLET}

    def __init__(self, parent, bg=PANEL, height=14):
        super().__init__(parent, height=height, bg=bg, highlightthickness=0)
        self.percent, self.state = 0, "active"
        self.bind("<Configure>", lambda e: self.draw())

    def set(self, percent, state="active"):
        self.percent, self.state = max(0, min(100, percent or 0)), state
        self.draw()

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), int(self["height"])
        rounded(self, 0, 0, w, h, h/2, fill=FIELD, outline=LINE)
        if self.percent <= 0:
            return
        c = self.COLORS.get(self.state, BLUE)
        end = max(h, w * self.percent / 100)
        rounded(self, 1, 1, end, h-1, h/2, fill=mix(c, "#000000", .25))
        rounded(self, 3, 2, end-2, h/2, h/4, fill=mix(c, "#FFFFFF", .3))


class Scene3D(tk.Canvas):
    """Rotating wireframe crystal with an orbit ring; optional floor grid and text."""

    def __init__(self, parent, floor=True, title="", subtitle="", bg=PANEL, **kw):
        super().__init__(parent, bg=bg, highlightthickness=0, **kw)
        self.bg, self.floor, self.title, self.subtitle = bg, floor, title, subtitle
        g = (1 + 5 ** .5) / 2
        self.points = [p for a in (-1, 1) for b in (-g, g)
                       for p in ((0, a, b), (a, b, 0), (b, 0, a))]
        self.edges = [(i, j) for i in range(12) for j in range(i+1, 12)
                      if abs(math.dist(self.points[i], self.points[j]) - 2) < .01]
        self.stars = [(random.random(), random.random(), random.random()) for _ in range(35)]
        self.t = 0.0
        self._job = self.after(40, self._tick)
        self.bind("<Destroy>", lambda e: self.after_cancel(self._job))

    def set_text(self, title, subtitle=""):
        self.title, self.subtitle = title, subtitle

    def _tick(self):
        if self.winfo_viewable():   # no drawing while hidden
            self.t += .025
            self.draw()
        self._job = self.after(40, self._tick)

    def draw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        cx, cy = w / 2, h * (.40 if self.title else .5)
        size = min(w, h) * (.11 if self.title else .2)
        for x, y, z in self.stars:
            sy = (y - self.t * .02 * (.3 + z)) % 1 * h
            self.create_oval(x*w, sy, x*w+1+z*2, sy+1+z*2, outline="",
                             fill=mix(self.bg, CYAN, .15 + z * .4))
        if self.floor:
            top = h * .72
            for i in range(8):
                k = ((i + self.t) % 8) / 8
                y = top + (h - top) * k * k
                self.create_line(0, y, w, y, fill=mix(self.bg, BLUE, .1 + k * .4))
            for i in range(-8, 9):
                self.create_line(cx + i*w*.025, top, cx + i*w*.16, h,
                                 fill=mix(self.bg, BLUE, .25))
        a, b = self.t, self.t * .6
        proj = []
        for x, y, z in self.points:
            x, z = x*math.cos(a) - z*math.sin(a), x*math.sin(a) + z*math.cos(a)
            y, z = y*math.cos(b) - z*math.sin(b), y*math.sin(b) + z*math.cos(b)
            f = 5 / (5 + z)
            proj.append((cx + x*size*f, cy + y*size*f, z))
        for i, j in sorted(self.edges, key=lambda e: -(proj[e[0]][2] + proj[e[1]][2])):
            (x1, y1, z1), (x2, y2, z2) = proj[i], proj[j]
            near = max(0, min(1, .5 - (z1 + z2) / 8))
            self.create_line(x1, y1, x2, y2, width=1 + near * 2,
                             fill=mix(self.bg, mix(VIOLET, CYAN, near), .3 + near * .7))
        rx, ry = size * 2.7, size * .75
        self.create_oval(cx-rx, cy-ry, cx+rx, cy+ry, outline=mix(self.bg, VIOLET, .5))
        ox, oy = cx + rx*math.cos(a*1.8), cy + ry*math.sin(a*1.8)
        self.create_oval(ox-4, oy-4, ox+4, oy+4, fill=CYAN, outline="")
        if self.title:
            self.create_text(cx, cy + size*2.8, text=self.title, fill=TEXT, font=(FONT, 16, "bold"))
            self.create_text(cx, cy + size*2.8 + 30, text=self.subtitle, fill=MUTED, font=(FONT, 11))


def card3d(parent, accent=BLUE, bg=PANEL):
    """Returns (outer, body). Pack outer, put widgets in body, recolour outer.accent."""
    outer = tk.Frame(parent, bg="#040711", padx=0, pady=0)
    face = tk.Frame(outer, bg=bg, highlightthickness=1, highlightbackground=LINE)
    face.pack(fill="both", expand=True, padx=(0, 3), pady=(0, 5))
    outer.accent = tk.Frame(face, bg=accent, width=4)
    outer.accent.pack(side="right", fill="y")
    body = tk.Frame(face, bg=bg, padx=12, pady=10)
    body.pack(side="left", fill="both", expand=True)
    return outer, body


if __name__ == "__main__":
    root = tk.Tk()
    root.title("skyV theme preview")
    root.geometry("700x640")
    root.configure(bg=BG)
    Scene3D(root, title="القائمة فاضية", subtitle="الصق رابط واضغط إضافة",
            height=400).pack(fill="both", expand=True, padx=16, pady=16)
    outer, body = card3d(root)
    outer.pack(fill="x", padx=16)
    bar = Progress3D(body)
    bar.pack(fill="x")
    bar.after(200, lambda: bar.set(63))
    Button3D(root, "＋ إضافة إلى قائمة الانتظار", height=56, bg=BG).pack(fill="x", padx=16, pady=14)
    root.mainloop()
