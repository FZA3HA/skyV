"""skyV theme. Pure Tkinter, no extra packages. Run this file for a preview."""

import ctypes
import tkinter as tk
import tkinter.ttk as ttk

FONT = "Tajawal"

# Exact palettes. No blue / cyan / violet anywhere.
DARK = {
    "BG": "#1C1D20", "PANEL": "#26282C", "FIELD": "#17181A", "LINE": "#3B3E44",
    "TEXT": "#EDEAE3", "MUTED": "#9A9DA3", "ACCENT": "#C08716", "ON_ACCENT": "#1D1608",
    "BTN": "#373A40", "GREEN": "#7FA66A", "RED": "#CF6A5B",
    # derived-only helpers (danger chip), kept in-palette family
    "DANGER_BG": "#3B1D26",
}
LIGHT = {
    "BG": "#E7E8E4", "PANEL": "#FAFAF8", "FIELD": "#FFFFFF", "LINE": "#C9CBC5",
    "TEXT": "#202226", "MUTED": "#62666D", "ACCENT": "#7E4B0A", "ON_ACCENT": "#FFFFFE",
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


def _set_native_titlebar(root):
    """Paint the Windows title bar with theme.BG (caption) / theme.TEXT
    (caption text) so no white/light strip shows above the app."""
    if root is None:
        return
    try:
        hwnd = root.winfo_id()
        try:
            hwnd = ctypes.windll.user32.GetAncestor(hwnd, 2) or hwnd  # GA_ROOT
        except Exception:
            pass
        dwm = ctypes.windll.dwmapi
        dark = ctypes.c_int(1 if _theme_mode == "dark" else 0)
        targets = {hwnd}
        try:
            targets.add(root.winfo_id())
        except Exception:
            pass
        for target in targets:
            # DWMWA_USE_IMMERSIVE_DARK_MODE (20)
            try:
                dwm.DwmSetWindowAttribute(ctypes.c_void_p(target), 20,
                                          ctypes.byref(dark), ctypes.sizeof(dark))
            except Exception:
                pass
            for attr, color in ((34, BG), (35, TEXT)):  # CAPTION_COLOR / TEXT_COLOR (Win11)
                val = ctypes.c_int(_colorref(color))
                try:
                    dwm.DwmSetWindowAttribute(ctypes.c_void_p(target), attr,
                                              ctypes.byref(val), ctypes.sizeof(val))
                except Exception:
                    pass
    except Exception:
        pass


apply_titlebar = _set_native_titlebar


def set_theme(root, mode="dark"):
    """Switch dark/light. Rewrites the live theme.* tokens and ttk styles."""
    global _theme_mode
    _theme_mode = "light" if mode == "light" else "dark"
    palette = LIGHT if _theme_mode == "light" else DARK
    globals().update(palette)
    _set_native_titlebar(root)
    if root is not None:
        try:
            root.after_idle(lambda: _set_native_titlebar(root))
            root.after(200, lambda: _set_native_titlebar(root))
        except Exception:
            pass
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
                 height=44, bg=None, font=None):
        super().__init__(parent, width=width, height=height,
                         bg=PANEL if bg is None else bg,
                         highlightthickness=0, cursor="hand2", takefocus=1)
        self.text = text
        self.command = command
        self.color = ACCENT if color is None else color
        self.font = font or (FONT, 11, "bold")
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
        is_accent = (self.color or "").upper() == ACCENT.upper()
        face = ACCENT if is_accent else PANEL
        fg = ON_ACCENT if is_accent else MUTED
        if self.down:
            face = BTN if not is_accent else face
        self.create_rectangle(1, 1, w - 1, h - 1, fill=face, outline=LINE)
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
