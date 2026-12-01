"""Vector glyphs drawn straight onto a Tk canvas.

Tk has no icon font that matches a custom design system, and bitmaps do not
scale with DPI. Every glyph here is described on a 24x24 grid and drawn with
lines and polygons, so it stays sharp at 100%, 150% and 200%.

Only icons that carry meaning are included. No decorative sparkles.
"""

from __future__ import annotations

import math
import tkinter as tk

from .theme import rounded_points

_PATHS = {}


def _path(name: str):
    def register(function):
        _PATHS[name] = function
        return function

    return register


def draw(
    canvas: tk.Canvas,
    name: str,
    cx: float,
    cy: float,
    *,
    size: float = 16,
    color: str = "#000000",
    width: float | None = None,
    tags: str | tuple = (),
) -> None:
    """Draw glyph ``name`` centred on (cx, cy)."""
    function = _PATHS.get(name)
    if function is None:
        return
    stroke = width if width is not None else max(1.0, round(size / 12))
    scale = size / 24.0
    origin_x = cx - size / 2
    origin_y = cy - size / 2

    def point(x: float, y: float) -> tuple[float, float]:
        return (origin_x + x * scale, origin_y + y * scale)

    def line(points, smooth=False, close=False, stroke_width=None):
        coordinates = []
        for item in points:
            coordinates.extend(point(*item))
        if close:
            coordinates.extend(point(*points[0]))
        canvas.create_line(
            *coordinates,
            fill=color,
            width=stroke_width if stroke_width is not None else stroke,
            capstyle="round",
            joinstyle="round",
            smooth=smooth,
            tags=tags,
        )

    def oval(x1, y1, x2, y2, outline=True, fill=""):
        canvas.create_oval(
            *point(x1, y1), *point(x2, y2),
            outline=color if outline else "",
            fill=fill,
            width=stroke,
            tags=tags,
        )

    def polygon(points, fill=""):
        coordinates = []
        for item in points:
            coordinates.extend(point(*item))
        canvas.create_polygon(
            *coordinates,
            fill=fill,
            outline=color,
            width=stroke,
            joinstyle="round",
            tags=tags,
        )

    def arc(x1, y1, x2, y2, start, extent):
        canvas.create_arc(
            *point(x1, y1), *point(x2, y2),
            start=start,
            extent=extent,
            style="arc",
            outline=color,
            width=stroke,
            tags=tags,
        )

    def rounded(x1, y1, x2, y2, radius, fill=""):
        canvas.create_polygon(
            rounded_points(*point(x1, y1), *point(x2, y2), radius * scale),
            fill=fill,
            outline=color,
            width=stroke,
            tags=tags,
        )

    function(locals())


@_path("mic")
def _mic(k):
    k["rounded"](9, 2, 15, 13.5, 3)
    k["arc"](5.5, 8, 18.5, 18, start=180, extent=180)
    k["line"]([(12, 18), (12, 21.5)])
    k["line"]([(8.5, 21.5), (15.5, 21.5)])


@_path("mic-off")
def _mic_off(k):
    _mic(k)
    k["line"]([(3, 3), (21, 21)])


@_path("gear")
def _gear(k):
    k["oval"](4, 4, 20, 20)
    k["oval"](9.5, 9.5, 14.5, 14.5)
    for index in range(8):
        angle = math.radians(index * 45)
        inner = (12 + 5 * math.cos(angle), 12 + 5 * math.sin(angle))
        outer = (12 + 8.6 * math.cos(angle), 12 + 8.6 * math.sin(angle))
        k["line"]([inner, outer])


@_path("keyboard")
def _keyboard(k):
    k["rounded"](2, 6.5, 22, 17.5, 2.5)
    for x in (5.5, 9.0, 12.5, 16.0, 19.0):
        k["line"]([(x, 10.2), (x, 10.6)])
    k["line"]([(6, 14.4), (18, 14.4)])


@_path("palette")
def _palette(k):
    k["oval"](3, 3, 21, 21)
    for x, y in ((8.5, 9), (14, 7.5), (16, 13), (8.5, 15.5)):
        k["oval"](x - 1.1, y - 1.1, x + 1.1, y + 1.1, fill=k["color"])


@_path("sliders")
def _sliders(k):
    for y, x in ((6.5, 8.5), (12, 15.5), (17.5, 10)):
        k["line"]([(3.5, y), (20.5, y)])
        k["oval"](x - 2.2, y - 2.2, x + 2.2, y + 2.2, fill=k["color"])


@_path("info")
def _info(k):
    k["oval"](2.5, 2.5, 21.5, 21.5)
    k["line"]([(12, 11), (12, 17)])
    k["line"]([(12, 7.4), (12, 7.5)], stroke_width=k["stroke"] * 2.2)


@_path("check")
def _check(k):
    k["line"]([(4.5, 12.5), (9.5, 17.5), (19.5, 6.5)])


@_path("close")
def _close(k):
    k["line"]([(6, 6), (18, 18)])
    k["line"]([(18, 6), (6, 18)])


@_path("edit")
def _edit(k):
    k["line"]([(4.5, 19.5), (6.5, 14), (16.5, 4), (20, 7.5), (10, 17.5)], close=True)
    k["line"]([(6.5, 14), (10, 17.5)])


@_path("download")
def _download(k):
    k["line"]([(12, 3.5), (12, 14.5)])
    k["line"]([(7, 10), (12, 15), (17, 10)])
    k["line"]([(4.5, 18), (4.5, 20), (19.5, 20), (19.5, 18)])


@_path("upload")
def _upload(k):
    k["line"]([(12, 20), (12, 9.5)])
    k["line"]([(7, 14), (12, 9), (17, 14)])
    k["line"]([(4.5, 5), (4.5, 3.5), (19.5, 3.5), (19.5, 5)])


@_path("chevron")
def _chevron(k):
    k["line"]([(8.5, 10), (12.5, 14), (16.5, 10)])


@_path("chevron-left")
def _chevron_left(k):
    k["line"]([(14.5, 6.5), (9, 12), (14.5, 17.5)])


@_path("chevron-right")
def _chevron_right(k):
    k["line"]([(9.5, 6.5), (15, 12), (9.5, 17.5)])


@_path("play")
def _play(k):
    k["polygon"]([(8, 5), (19, 12), (8, 19)], fill=k["color"])


@_path("stop")
def _stop(k):
    k["rounded"](6.5, 6.5, 17.5, 17.5, 2, fill=k["color"])


@_path("trash")
def _trash(k):
    k["line"]([(4, 7), (20, 7)])
    k["line"]([(9.5, 4.5), (14.5, 4.5)])
    k["line"]([(6.5, 7), (7.5, 20), (16.5, 20), (17.5, 7)])
    k["line"]([(10.5, 10.5), (10.5, 16.5)])
    k["line"]([(13.5, 10.5), (13.5, 16.5)])


@_path("folder")
def _folder(k):
    k["line"]([(3, 19), (3, 5.5), (9.5, 5.5), (11.5, 8), (21, 8), (21, 19)], close=True)


@_path("monitor")
def _monitor(k):
    k["rounded"](2.5, 4, 21.5, 16.5, 2)
    k["line"]([(8.5, 20.5), (15.5, 20.5)])
    k["line"]([(12, 16.5), (12, 20.5)])


@_path("globe")
def _globe(k):
    k["oval"](2.5, 2.5, 21.5, 21.5)
    k["line"]([(2.5, 12), (21.5, 12)])
    k["oval"](8, 2.5, 16, 21.5)


@_path("warning")
def _warning(k):
    k["line"]([(12, 3.5), (22, 20.5), (2, 20.5)], close=True)
    k["line"]([(12, 9), (12, 14.5)])
    k["line"]([(12, 17.2), (12, 17.3)], stroke_width=k["stroke"] * 2.2)


@_path("refresh")
def _refresh(k):
    k["arc"](4, 4, 20, 20, start=40, extent=280)
    k["line"]([(17.5, 4), (18.5, 9), (13.5, 9.5)])


@_path("external")
def _external(k):
    k["line"]([(13, 4.5), (19.5, 4.5), (19.5, 11)])
    k["line"]([(19.5, 4.5), (11, 13)])
    k["line"]([(17, 15), (17, 20), (4, 20), (4, 7), (9, 7)])


@_path("copy")
def _copy(k):
    k["rounded"](8.5, 8.5, 20, 20, 2)
    k["line"]([(5.5, 15.5), (4, 15.5), (4, 4), (15.5, 4), (15.5, 5.5)])


@_path("wave")
def _wave(k):
    for x, top in ((4, 10), (7.5, 7), (11, 4), (14.5, 7), (18, 9), (21, 11)):
        k["line"]([(x, top), (x, 24 - top)])


@_path("cpu")
def _cpu(k):
    k["rounded"](6, 6, 18, 18, 1.5)
    k["rounded"](9.5, 9.5, 14.5, 14.5, 1)
    for x in (9.5, 12, 14.5):
        k["line"]([(x, 2.5), (x, 6)])
        k["line"]([(x, 18), (x, 21.5)])
    for y in (9.5, 12, 14.5):
        k["line"]([(2.5, y), (6, y)])
        k["line"]([(18, y), (21.5, y)])


@_path("headphones")
def _headphones(k):
    k["arc"](4, 3, 20, 19, start=0, extent=180)
    k["rounded"](3.5, 11, 7.5, 19, 2)
    k["rounded"](16.5, 11, 20.5, 19, 2)


@_path("shield")
def _shield(k):
    k["line"]([(12, 3), (20, 6), (20, 12), (12, 21), (4, 12), (4, 6)], close=True)
    k["line"]([(8.5, 12), (11, 14.5), (15.5, 9.5)])


@_path("speech")
def _speech(k):
    k["rounded"](3, 4, 21, 16, 3)
    k["line"]([(7.5, 16), (7.5, 21), (12.5, 16)])


@_path("history")
def _history(k):
    k["arc"](3, 3, 21, 21, start=140, extent=280)
    k["line"]([(3, 3.5), (3, 8.5), (8, 8.5)])
    k["line"]([(12, 7.5), (12, 12.5), (15.5, 14.5)])


@_path("file")
def _file(k):
    k["line"]([(6, 3), (14, 3), (19, 8), (19, 21), (6, 21)], close=True)
    k["line"]([(14, 3), (14, 8), (19, 8)])


@_path("dictation")
def _dictation(k):
    k["rounded"](3, 3, 21, 21, 4)
    for x, top in ((8, 9), (12, 6.5), (16, 9)):
        k["line"]([(x, top), (x, 24 - top)])


__all__ = ["draw", "_PATHS"]
