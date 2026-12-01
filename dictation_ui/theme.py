"""Design tokens for the Dictation UI.

One place for colour, type and spacing, so the floating window, the settings
dialog and the setup wizard cannot drift apart. Both themes are checked against
WCAG AA by ``tests/test_ui_theme.py``; the numbers are part of the contract, not
decoration.

The palette is deliberately warm: the product is a quiet assistant that lives in
the tray, not a developer panel. Copper is the single accent, used for the
current state and the primary action, nothing else.
"""

from __future__ import annotations

import ctypes
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass


@dataclass(frozen=True)
class Palette:
    """Colour roles. Every value is a #rrggbb string."""

    name: str
    window: str
    surface: str
    surface_alt: str
    surface_hover: str
    field: str
    border: str
    border_strong: str
    text: str
    text_secondary: str
    text_tertiary: str
    accent: str
    accent_hover: str
    accent_soft: str
    on_accent: str
    success: str
    success_soft: str
    warning: str
    warning_soft: str
    danger: str
    danger_soft: str
    scrollbar: str
    shadow: str


LIGHT = Palette(
    name="light",
    window="#F1EEE9",
    surface="#FFFFFF",
    surface_alt="#F7F4EF",
    surface_hover="#EDE8E0",
    field="#FFFFFF",
    border="#E2DCD3",
    border_strong="#CFC7BB",
    text="#1B1917",
    text_secondary="#57504A",
    text_tertiary="#6F675E",
    accent="#A8431B",
    accent_hover="#8F3714",
    accent_soft="#FAEDE4",
    on_accent="#FFFFFF",
    success="#2C6E43",
    success_soft="#E8F3EC",
    warning="#8A5A00",
    warning_soft="#FBF0D9",
    danger="#A62B20",
    danger_soft="#FBEBE9",
    scrollbar="#D5CEC4",
    shadow="#DCD5CB",
)

DARK = Palette(
    name="dark",
    window="#12100E",
    surface="#1C1917",
    surface_alt="#24201C",
    surface_hover="#2C2722",
    field="#191614",
    border="#322C26",
    border_strong="#463D34",
    text="#F4EFE7",
    text_secondary="#C4BAAE",
    text_tertiary="#A2978A",
    accent="#E8A063",
    accent_hover="#F3B37A",
    accent_soft="#3A2A1C",
    on_accent="#201409",
    success="#8FC79A",
    success_soft="#22301F",
    warning="#E7B965",
    warning_soft="#33280F",
    danger="#F08A78",
    danger_soft="#3A1F1B",
    scrollbar="#3A332C",
    shadow="#0B0907",
)

PALETTES = {palette.name: palette for palette in (LIGHT, DARK)}

# State of the dictation pipeline, mapped to a semantic role. The dot, the
# waveform and the footer all read from this, so a state is one colour
# everywhere and never a per-widget choice.
STATE_ROLE = {
    "boot": "text_tertiary",
    "idle": "text_tertiary",
    "notice": "text_secondary",
    "recording": "accent",
    "finishing": "accent",
    "correcting": "accent",
    "printing": "success",
    "done": "success",
    "editing": "accent",
    "pasting": "accent",
    "error": "danger",
    "warning": "warning",
}

# Point sizes. Tk scales points by the display, so these stay readable on a
# 150% laptop without a second table.
FONT_SIZES = {
    "display": 21,
    "h1": 15,
    "h2": 11,
    "body": 10,
    "body_large": 11,
    "caption": 9,
    "mono": 9,
    "dictation": 14,
}
FONT_BOLD = {"display", "h1", "h2", "body_strong", "caption_strong"}

# Baseline metrics in device independent pixels at 100% scale.
SPACE = {"xs": 4, "sm": 8, "md": 12, "lg": 18, "xl": 26, "xxl": 36}


def relative_luminance(color: str) -> float:
    """WCAG relative luminance of a #rrggbb colour."""
    value = color.lstrip("#")
    channels = [int(value[index : index + 2], 16) / 255 for index in (0, 2, 4)]
    linear = [
        channel / 12.92 if channel <= 0.04045 else ((channel + 0.055) / 1.055) ** 2.4
        for channel in channels
    ]
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def contrast_ratio(foreground: str, background: str) -> float:
    """WCAG contrast ratio between two #rrggbb colours."""
    first = relative_luminance(foreground)
    second = relative_luminance(background)
    lighter, darker = max(first, second), min(first, second)
    return (lighter + 0.05) / (darker + 0.05)


def system_theme_name() -> str:
    """What Windows itself is set to: light or dark.

    Missing key or a non Windows host means light: it is the safer default for a
    first run, and the user can pin a theme in settings.
    """
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize",
        ) as key:
            value, _ = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return "light" if int(value) else "dark"
    except Exception:  # noqa: BLE001
        return "light"


def system_animations_enabled() -> bool:
    """Windows "show animations" switch. Respected unless the user overrides it."""
    try:
        enabled = ctypes.c_int(1)
        # SPI_GETCLIENTAREAANIMATION = 0x1042
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        return bool(enabled.value)
    except Exception:  # noqa: BLE001
        return True


def rounded_points(x1: float, y1: float, x2: float, y2: float, radius: float, steps: int = 8):
    """Points of a rounded rectangle, for Canvas polygons."""
    import math

    radius = max(0.0, min(radius, abs(x2 - x1) / 2, abs(y2 - y1) / 2))
    points: list[tuple[float, float]] = []
    arcs = (
        (x1 + radius, y1 + radius, 180, 270),
        (x2 - radius, y1 + radius, 270, 360),
        (x2 - radius, y2 - radius, 0, 90),
        (x1 + radius, y2 - radius, 90, 180),
    )
    for cx, cy, start, end in arcs:
        for index in range(steps + 1):
            angle = math.radians(start + (end - start) * index / steps)
            points.append((cx + radius * math.cos(angle), cy + radius * math.sin(angle)))
    return points


class Theme:
    """Mutable theme state shared by every window.

    Widgets ask for a role name, never a hex value, and listen to ``subscribe``
    so a theme switch repaints the whole app without a restart.
    """

    def __init__(self) -> None:
        self.mode = "system"
        self.scale_factor = 1.0
        self.animations = True
        self._root: tk.Misc | None = None
        self._fonts: dict[str, tkfont.Font] = {}
        self._version = 0
        self._listeners: list = []

    # --- lifecycle

    def init(self, root: tk.Misc) -> None:
        """Bind to the Tk root and apply the current scale. Idempotent."""
        self._root = root
        self._fonts.clear()
        self._apply_scaling()

    def set_mode(self, mode: str) -> None:
        """Pin light or dark, or follow Windows with "system"."""
        self.mode = mode if mode in ("system", "light", "dark") else "system"
        self._notify()

    def palette_name(self) -> str:
        if self.mode == "system":
            return system_theme_name()
        return self.mode

    @property
    def palette(self) -> Palette:
        return PALETTES[self.palette_name()]

    def color(self, role: str) -> str:
        """Colour for a role. Accepts raw hex too, so callers can pass either."""
        if not role:
            return self.palette.text
        if role.startswith("#"):
            return role
        return getattr(self.palette, role, self.palette.text)

    def state_color(self, state: str) -> str:
        return self.color(STATE_ROLE.get(state, "text_tertiary"))

    # --- scale

    def set_scale(self, factor: float) -> None:
        self.scale_factor = max(0.8, min(2.0, float(factor or 1.0)))
        self._fonts.clear()
        self._apply_scaling()
        self._notify()

    def _apply_scaling(self) -> None:
        root = self._root
        if root is None:
            return
        try:
            base = float(root.winfo_fpixels("1i")) / 72.0
        except tk.TclError:
            base = 1.3333
        # Tk's own DPI handling already produced ``base``; the user factor is
        # applied on top of it so 125% Windows scaling and 125% in app agree.
        try:
            root.tk.call("tk", "scaling", base * self.scale_factor)
        except tk.TclError:
            pass

    def px(self, value: float) -> int:
        """Design pixels to real pixels, honouring the user scale."""
        return max(1, int(round(value * self.scale_factor)))

    def space(self, key: str) -> int:
        return self.px(SPACE.get(key, SPACE["md"]))

    # --- fonts

    def family(self) -> str:
        """Segoe UI Variable on Windows 11, plain Segoe UI everywhere else."""
        if self._root is not None:
            try:
                available = set(tkfont.families(self._root))
            except tk.TclError:
                available = set()
            for name in ("Segoe UI Variable Text", "Segoe UI"):
                if name in available:
                    return name
        return "Segoe UI"

    def mono_family(self) -> str:
        if self._root is not None:
            try:
                available = set(tkfont.families(self._root))
            except tk.TclError:
                available = set()
            for name in ("Cascadia Mono", "Consolas", "Courier New"):
                if name in available:
                    return name
        return "Courier New"

    def font(self, name: str = "body") -> tkfont.Font:
        """Named font. Bold variants share the name plus ``_strong``."""
        key = name
        if key in self._fonts:
            return self._fonts[key]
        weight = "bold" if name in FONT_BOLD else "normal"
        base = FONT_SIZES.get(name, FONT_SIZES["body"])
        family = self.mono_family() if name == "mono" else self.family()
        font = tkfont.Font(root=self._root, family=family, size=base, weight=weight)
        self._fonts[key] = font
        return font

    def line_height(self, name: str = "body") -> int:
        return self.font(name).metrics("linespace")

    # --- motion

    def duration(self, milliseconds: int) -> int:
        """Animation length, or 0 when the user (or Windows) asked for less motion."""
        return milliseconds if self.animations else 0

    # --- listeners

    def subscribe(self, callback) -> None:
        self._listeners.append(callback)

    def unsubscribe(self, callback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def _notify(self) -> None:
        self._version += 1
        for callback in list(self._listeners):
            try:
                callback()
            except tk.TclError:
                self._listeners.remove(callback)


theme = Theme()


def configure_from_settings(settings) -> None:
    """Apply the appearance section of ``settings`` and remember defaults.

    Kept in one function so the settings window, the wizard and startup cannot
    disagree about what "follow Windows" means.
    """
    theme.set_mode(getattr(settings, "theme", "system") or "system")
    factor = getattr(settings, "ui_scale", 1.0) or 1.0
    if isinstance(factor, str):
        try:
            factor = float(factor)
        except ValueError:
            factor = 1.0
    theme.set_scale(factor)
    animations = getattr(settings, "animations", "auto")
    if animations == "off":
        theme.animations = False
    elif animations == "on":
        theme.animations = True
    else:
        theme.animations = system_animations_enabled()


def ui_language(settings) -> str:
    """Interface language: explicit choice, otherwise the dictation language."""
    choice = getattr(settings, "ui_lang", "auto")
    if choice in ("ru", "en"):
        return choice
    return "ru" if getattr(settings, "lang", "ru") == "ru" else "en"


__all__ = [
    "DARK",
    "FONT_SIZES",
    "LIGHT",
    "PALETTES",
    "Palette",
    "SPACE",
    "STATE_ROLE",
    "Theme",
    "configure_from_settings",
    "contrast_ratio",
    "relative_luminance",
    "rounded_points",
    "system_animations_enabled",
    "system_theme_name",
    "theme",
    "ui_language",
]
