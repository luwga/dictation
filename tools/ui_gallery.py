"""Widget gallery: a visual check that the design system renders correctly.

    python -m tools.ui_gallery            opens a window, screenshots to .shots/
    python -m tools.ui_gallery --dark     same, in the dark theme

This is a development tool, not shipped functionality. It exists so a change to
the theme or a control can be looked at instead of imagined.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import tkinter as tk  # noqa: E402

from dictation_ui import icons, widgets  # noqa: E402
from dictation_ui.theme import theme  # noqa: E402


def build(root: tk.Tk) -> None:
    surface = theme.color("surface")
    window = theme.color("window")

    header = widgets.label(root, "Design system", font="display", bg=window)
    header.pack(anchor="w", padx=theme.px(24), pady=(theme.px(20), theme.px(4)))
    widgets.caption(root, "Buttons, switches, cards and state. Both themes, one token set.", bg=window).pack(
        anchor="w", padx=theme.px(24), pady=(0, theme.px(14))
    )

    buttons = widgets.row(root, bg=window)
    buttons.pack(anchor="w", padx=theme.px(24))
    for kind, text in (
        ("primary", "Start dictation"),
        ("secondary", "Settings"),
        ("ghost", "Run setup"),
        ("danger", "Remove model"),
        ("link", "Open logs"),
    ):
        widgets.Button(buttons, text, kind=kind).pack(side="left", padx=(0, theme.px(8)))

    disabled = widgets.Button(buttons, "Disabled", kind="primary")
    disabled.set_enabled(False)
    disabled.pack(side="left")

    card = widgets.RoundedPlate(root, padding=16, bg=window)
    card.pack(fill="x", padx=theme.px(24), pady=theme.px(16))
    card.add(widgets.label(card, "Processing mode", font="h2", bg=surface))
    card.add(
        widgets.caption(
            card,
            "Clean fixes punctuation and recognition errors with SAGE. Natural, Polish and "
            "Developer rewrite the text with Qwen, which needs more video memory.",
            bg=surface,
        )
    )
    card.add(widgets.Segmented(card, [("raw", "Raw"), ("clean", "Clean"), ("natural", "Natural")], "clean", bg=surface))
    card.add(widgets.Switch(card, tk.BooleanVar(value=True), text="AI editing", description="Adds Natural, Polish, Developer", bg=surface))
    card.add(widgets.Switch(card, tk.BooleanVar(value=False), text="Launch at sign in", bg=surface))
    theme_select = widgets.Select(
        card, [("system", "Follow Windows"), ("light", "Light"), ("dark", "Dark")], "system", bg=surface
    )
    card.add(theme_select, fill=False)

    state_row = widgets.row(root, bg=window)
    state_row.pack(anchor="w", padx=theme.px(24))
    waveform = widgets.Waveform(state_row, height=24, bg=window)
    waveform.set_mode("recording")
    for index in range(waveform.BAR_COUNT):
        waveform.push_level(0.3 + 0.5 * ((index * 7) % 11) / 11)
    waveform.pack(side="left", padx=(0, theme.px(16)))
    meter = widgets.LevelMeter(state_row, height=10, bg=window)
    meter.set_level(0.62)
    meter.pack(side="left", fill="x", expand=True)

    progress_row = widgets.row(root, bg=window)
    progress_row.pack(fill="x", padx=theme.px(24), pady=theme.px(10))
    determinate = widgets.ProgressBar(progress_row, height=6, value=0.42, bg=window)
    determinate.pack(fill="x", expand=True)

    badges = widgets.row(root, bg=window)
    badges.pack(anchor="w", padx=theme.px(24), pady=(theme.px(4), theme.px(10)))
    for text, tone in (
        ("Loaded", "success"),
        ("Not downloaded", "neutral"),
        ("3.8 GB", "accent"),
        ("Low memory", "warning"),
    ):
        widgets.Badge(badges, text, tone=tone, bg=window).pack(side="left", padx=(0, theme.px(6)))

    glyphs = widgets.row(root, bg=window)
    glyphs.pack(anchor="w", padx=theme.px(18), pady=(theme.px(4), 0))
    for name in (
        "mic", "gear", "keyboard", "palette", "sliders", "info", "check", "close",
        "edit", "download", "upload", "chevron", "play", "stop", "trash", "folder",
        "monitor", "globe", "warning", "refresh", "external", "copy", "wave", "cpu",
        "headphones", "shield", "speech", "history", "file", "dictation", "mic-off",
        "chevron-left", "chevron-right",
    ):
        canvas = tk.Canvas(glyphs, width=theme.px(30), height=theme.px(30), bg=window, highlightthickness=0)
        icons.draw(canvas, name, theme.px(15), theme.px(15), size=theme.px(17), color=theme.color("text_secondary"))
        canvas.pack(side="left")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Render the Dictation widget gallery")
    parser.add_argument("--dark", action="store_true", help="render in the dark theme")
    parser.add_argument("--scale", type=float, default=1.0, help="interface scale")
    parser.add_argument("--shot", default="", help="screenshot path; empty means interactively")
    args = parser.parse_args(argv)

    root = tk.Tk()
    root.title("Dictation UI kit")
    theme.init(root)
    theme.set_scale(args.scale)
    theme.set_mode("dark" if args.dark else "light")
    root.configure(bg=theme.color("window"))
    build(root)

    if args.shot:
        root.geometry("+80+80")
        root.update()
        time.sleep(0.5)
        root.update()
        from PIL import ImageGrab

        x, y = root.winfo_rootx(), root.winfo_rooty()
        width, height = root.winfo_width(), root.winfo_height()
        out = Path(args.shot)
        out.parent.mkdir(parents=True, exist_ok=True)
        ImageGrab.grab(bbox=(x, y, x + width, y + height), all_screens=True).save(out)
        print(out)
        root.destroy()
        return 0

    root.mainloop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
