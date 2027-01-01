"""skyV theme. Pure Tkinter, no extra packages. Run this file for a preview."""

import ctypes
import tkinter as tk
import tkinter.ttk as ttk

FONT = "Tajawal"

# Palettes. ACCENT matches the logo blue (#0061FB family).
DARK = {
    "BG": "#1C1D20", "PANEL": "#26282C", "FIELD": "#17181A", "LINE": "#3B3E44",
    "TEXT": "#EDEAE3", "MUTED": "#9A9DA3", "ACCENT": "#2F7FFF", "ON_ACCENT": "#FFFFFF",
    "BTN": "#373A40", "GREEN": "#7FA66A", "RED": "#CF6A5B",
    # derived-only helpers (danger chip), kept in-palette family
    "DANGER_BG": "#3B1D26",
}
LIGHT = {
    "BG": "#E7E8E4", "PANEL": "#FAFAF8", "FIELD": "#FFFFFF", "LINE": "#C9CBC5",
    "TEXT": "#202226", "MUTED": "#62666D", "ACCENT": "#0061FB", "ON_ACCENT": "#FFFFFF",
    "BTN": "#DDDFD9", "GREEN": "#3F7A3A", "RED": "#A93C2E",
    "DANGER_BG": "#F6E3DE",
}

# Live tokens. set_theme() rewrites these same names, so theme.BG really
# changes value when the mode changes.
BG = DARK["BG"]; PANEL = DARK["PANEL"]; FIELD = DARK["FIELD"]; LINE = DARK["LINE"]
TEXT = DARK["TEXT"]; MUTED = DARK["MUTED"]; ACCENT = DARK["ACCENT"]
ON_ACCENT = DARK["ON_ACCENT"]; BTN = DARK["BTN"]; GREEN = DARK["GREEN"]; RED = DARK["RED"]
DANGER_BG = DARK["DANGER_BG"]

_theme_mode = "dark"


def get_theme_mode():
    return _theme_mode


def _colorref(hex_color):
    h = hex_color.lstrip("#")
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return r | (g << 8) | (b << 16)  # COLORREF is 0x00BBGGRR


def set_theme(root, mode="dark"):
    """Switch dark/light. Rewrites the live theme.* tokens and ttk styles."""
    global _theme_mode
    _theme_mode = "light" if mode == "light" else "dark"
    palette = LIGHT if _theme_mode == "light" else DARK
    globals().update(palette)
    if root is not None:
        try:
            style = ttk.Style(root)
            try:
                style.theme_use("clam")
            except Exception:
                pass
            style.configure(
                "Dark.TCombobox", fieldbackground=FIELD, background=FIELD,
                foreground=TEXT, arrowcolor=TEXT, bordercolor=LINE,
                lightcolor=LINE, darkcolor=LINE, selectbackground=FIELD,
                selectforeground=TEXT, padding=5)
            style.map(
                "Dark.TCombobox",
                fieldbackground=[("readonly", FIELD), ("disabled", FIELD)],
                foreground=[("readonly", TEXT), ("disabled", MUTED)],
                selectbackground=[("readonly", FIELD), ("!readonly", FIELD)],
                selectforeground=[("readonly", TEXT), ("!readonly", TEXT)],
                background=[("readonly", FIELD), ("active", BTN)],
                arrowcolor=[("readonly", TEXT), ("disabled", MUTED)])
            style.configure(
                "Sky.Vertical.TScrollbar", background=LINE, troughcolor=PANEL,
                bordercolor=PANEL, darkcolor=LINE, lightcolor=LINE,
                arrowcolor=MUTED, gripcount=0)
            style.map("Sky.Vertical.TScrollbar", background=[("active", BTN)])
        except Exception:
            pass
    return _theme_mode


class Button3D(tk.Canvas):
    """Flat button. Accent-filled when its colour is the accent, else a
    PANEL button with muted text. Colours resolve from live theme globals,
    so redraw() after set_theme() recolours it."""

    def __init__(self, parent, text, command=None, color=None, width=140,
                 height=44, bg=None, font=None, flat=False):
        super().__init__(parent, width=width, height=height,
                         bg=PANEL if bg is None else bg,
                         highlightthickness=0, cursor="hand2", takefocus=1)
        self.text = text
        self.command = command
        self.color = ACCENT if color is None else color
        self.font = font or (FONT, 11, "bold")
        self.flat = flat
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

    def redraw(self):
        self.draw()

    def draw(self):
        self.delete("all")
        w = self.winfo_width() if self.winfo_width() > 1 else int(self["width"])
        h = self.winfo_height() if self.winfo_height() > 1 else int(self["height"])
        _col = (self.color or "").upper()
        is_accent = _col == ACCENT.upper()
        is_red = _col == RED.upper()
        face = ACCENT if is_accent else (RED if is_red else PANEL)
        fg = ON_ACCENT if (is_accent or is_red) else MUTED
        if self.flat and not self.hover and not self.down and not is_accent and not is_red:
            # Borderless header icon: glyph only, no box/background.
            self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=self.font)
            return
        if self.flat and not is_accent and not is_red:
            face = BTN
            fg = TEXT if self.hover else MUTED
        if self.down and not is_accent and not is_red:
            face = BTN
        self.create_rectangle(1, 1, w - 1, h - 1, fill=face, outline="" if self.flat else LINE)
        self.create_text(w / 2, h / 2, text=self.text, fill=fg, font=self.font)


def fill_background(canvas, bg=None):
    """Flat background only: no animation, gradient or shapes."""
    canvas.delete("all")
    canvas.configure(bg=BG if bg is None else bg)


if __name__ == "__main__":
    root = tk.Tk()
    root.title("skyV theme preview")
    root.geometry("700x400")
    root.configure(bg=BG)
    label = tk.Label(root, text="skyV Theme\nFlat BG, Dark/Light Toggle",
                     bg=BG, fg=TEXT, font=(FONT, 16, "bold"))
    label.pack(pady=20)

    def toggle_theme():
        set_theme(root, "light" if get_theme_mode() == "dark" else "dark")
        root.configure(bg=BG)
        label.configure(bg=BG, fg=TEXT, font=(FONT, 16, "bold"))
        toggle_btn.configure(bg=BTN, fg=TEXT)
        print("Theme switched to:", get_theme_mode(), "BG:", BG)

    toggle_btn = tk.Button(root, text="Toggle Theme", command=toggle_theme, bg=BTN, fg=TEXT)
    toggle_btn.pack()
    root.mainloop()
