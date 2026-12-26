# -*- coding: utf-8 -*-
"""Flat canvas background for skyV.

Phase 2: the main background is a flat theme.BG only -- no animation,
gradient or shapes. This module keeps the small API main.py expects
(BackgroundScene / EmptyScene) as flat no-op painters.
"""

import skyv_theme as theme


def fill_background(canvas):
    canvas.delete("all")
    canvas.configure(bg=theme.BG)
    canvas.create_rectangle(0, 0, canvas.winfo_width() or 1, canvas.winfo_height() or 1,
                            fill=theme.BG, outline="")


class BackgroundScene:
    """Flat theme.BG backdrop. Kept for API compatibility; draws nothing else."""

    def __init__(self, canvas, colors=None):
        self.canvas = canvas
        self.colors = colors or {}

    def draw_backdrop(self, w=None, h=None):
        fill_background(self.canvas)

    def build(self):
        fill_background(self.canvas)

    def tick(self, now=None):
        pass

    def redraw(self):
        fill_background(self.canvas)


class EmptyScene:
    """Flat empty-state placeholder (no shapes)."""

    def __init__(self, canvas, *args, **kwargs):
        self.canvas = canvas
        fill_background(canvas)

    def draw(self, *args, **kwargs):
        fill_background(self.canvas)

    def tick(self, now=None):
        pass
