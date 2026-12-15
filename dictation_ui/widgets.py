"""Canvas-drawn controls for Dictation.

Tk's stock widgets look like Windows 7 at best, so the app draws its own
buttons, switches and cards on canvases. Everything here reads colour from
``theme`` and repaints when the theme or scale changes.

Rules that keep it coherent:
  * one radius scale (5 for controls, 10 for cards, 12 for floating shells);
  * hover, pressed, focused and disabled states on every control;
  * every control is reachable by Tab and responds to Enter/Space.

The shared look is a printed form rather than a consumer dashboard: crisp
edges, generous type, near-black ink and one cobalt mark for what matters.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Iterable

from . import icons
from .theme import contrast_ratio, rounded_points, theme

Control = tk.Canvas


def bg_of(widget: tk.Misc, fallback: str | None = None) -> str:
    """The colour behind a widget, so a canvas can blend in."""
    try:
        value = widget.cget("bg")
        if value:
            return str(value)
    except (tk.TclError, AttributeError):
        pass
    return fallback or theme.color("window")


def label(
    parent: tk.Misc,
    text: str,
    *,
    font: str = "body",
    color: str = "text",
    bg: str | None = None,
    wrap: bool = False,
    justify: str = "left",
    anchor: str = "w",
) -> tk.Label:
    widget = tk.Label(
        parent,
        text=text,
        font=theme.font(font),
        fg=theme.color(color),
        bg=bg or bg_of(parent),
        anchor=anchor,
        justify=justify,
        bd=0,
        padx=0,
        pady=0,
    )
    if wrap:
        enable_wrap(widget)
    return widget


def enable_wrap(widget: tk.Label | tk.Message) -> None:
    """Wrap text to the widget's own width.

    Tk wants ``wraplength`` in pixels, which is only known after the first
    layout, so the value follows the widget and is applied when it changes.
    """

    def resize(event: tk.Event) -> None:
        if event.width <= 1:
            return
        current = int(widget.cget("wraplength") or 0)
        if abs(current - event.width) > 2:
            widget.configure(wraplength=event.width)

    widget.bind("<Configure>", resize, add="+")


def heading(parent: tk.Misc, text: str, *, font: str = "h1", bg: str | None = None) -> tk.Label:
    return label(parent, text, font=font, bg=bg)


def caption(parent: tk.Misc, text: str, *, bg: str | None = None, wrap: bool = True) -> tk.Label:
    return label(parent, text, font="caption", color="text_secondary", bg=bg, wrap=wrap)


def divider(parent: tk.Misc, *, color: str = "border", bg: str | None = None) -> tk.Frame:
    line = tk.Frame(parent, bg=theme.color(color), height=1, bd=0, highlightthickness=0)
    line.pack(fill="x")
    return line


class RoundedPlate(tk.Frame):
    """A card: rounded plate drawn on an inner canvas, children stacked inside.

    A Frame (not a Canvas) owns the widget, because only the Frame's height
    request reliably drives the surrounding layout; the canvas paints the plate
    and hosts the children as canvas windows.
    """

    def __init__(
        self,
        parent: tk.Misc,
        *,
        tone: str = "surface",
        radius: int = 10,
        border: str | None = "border",
        padding: int = 16,
        bg: str | None = None,
        gap: int = 10,
    ) -> None:
        self._tone = tone
        self._radius = radius
        self._border = border
        self._padding = theme.px(padding)
        self._gap = theme.px(gap)
        self._children: list[dict] = []
        self._laying_out = False
        self._layout_scheduled = False
        self._layout_pending = False
        self._applied_height = -1
        # Карточка это Frame с канвасом внутри: высота Frame честно управляет
        # раскладкой, чего нельзя сказать о запрошенной высоте канваса.
        super().__init__(parent, bg=bg or bg_of(parent), highlightthickness=0, bd=0)
        # Дети живут на канвасе, но остаются детьми Frame. Распространение
        # размера тогда считает высоту карточки по самому высокому ребёнку и
        # перебивает посчитанную: поэтому высотой управляем только мы.
        self.pack_propagate(False)
        self.canvas = tk.Canvas(self, bg=self.cget("bg"), highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1.0, height=theme.px(1))
        theme.subscribe(self._restyle)
        self.bind("<Destroy>", self._on_destroy, add="+")
        self.bind("<Configure>", self._on_configure, add="+")

    # --- children

    def add(self, widget: tk.Widget, gap: int | None = None, fill: bool = True) -> tk.Widget:
        """Add a child below the previous one.

        ``fill`` stretches it to the card width, which is right for text and
        wrong for a control that has a natural size of its own.
        """
        item = self.canvas.create_window(0, 0, window=widget, anchor="nw")
        self._children.append(
            {
                "widget": widget,
                "id": item,
                "gap": (self._gap if gap is None else theme.px(gap)),
                "fill": fill,
            }
        )
        # Ребёнок меняет высоту после смены ширины (перенос текста), поэтому
        # пересчёт заказывается и от него, а не только от самой карточки.
        widget.bind("<Configure>", lambda _event: self._schedule(), add="+")
        self._schedule()
        return widget

    def _schedule(self) -> None:
        if self._layout_scheduled:
            return
        self._layout_scheduled = True
        try:
            self.after_idle(self._run_scheduled)
        except tk.TclError:
            self._layout_scheduled = False

    def _run_scheduled(self) -> None:
        self._layout_scheduled = False
        self._relayout()

    def clear(self) -> None:
        for entry in self._children:
            try:
                entry["widget"].destroy()
            except tk.TclError:
                pass
            try:
                self.canvas.delete(entry["id"])
            except tk.TclError:
                pass
        self._children.clear()

    def surface(self) -> str:
        return theme.color(self._tone)

    # --- geometry

    def _on_configure(self, _event: tk.Event) -> None:
        self._schedule()

    def _relayout(self) -> None:
        if not self.winfo_exists():
            return
        width = self.winfo_width()
        if width <= 1:
            return
        if self._laying_out:
            self._layout_pending = True
            return
        self._laying_out = True
        try:
            inner = max(1, width - 2 * self._padding)
            # Первый проход: раздать ширину. Высота ребёнка зависит от неё
            # (перенос текста), поэтому мерить до этого прохода бессмысленно.
            for entry in self._children:
                if entry["widget"].winfo_exists():
                    self.canvas.itemconfigure(entry["id"], width=inner if entry["fill"] else 0, height=0)
            self.update_idletasks()
            position = self._padding
            for entry in self._children:
                widget = entry["widget"]
                if not widget.winfo_exists():
                    continue
                height = widget.winfo_reqheight()
                self.canvas.coords(entry["id"], self._padding, position)
                self.canvas.itemconfigure(entry["id"], width=inner if entry["fill"] else 0, height=height)
                position += height + entry["gap"]
            if self._children:
                position -= self._children[-1]["gap"]
            total = max(position + self._padding, theme.px(2))
            if total != self._applied_height:
                self._applied_height = total
                self.configure(height=total)
                self.canvas.place_configure(height=total)
            self._draw(width, total)
        finally:
            self._laying_out = False
        if self._layout_pending:
            self._layout_pending = False
            self._schedule()

    def _draw(self, width: int, height: int) -> None:
        self.canvas.delete("plate")
        radius = theme.px(self._radius)
        points = rounded_points(0.5, 0.5, width - 0.5, height - 0.5, radius)
        outline = theme.color(self._border) if self._border else ""
        self.canvas.create_polygon(
            points,
            fill=theme.color(self._tone),
            outline=outline,
            width=1,
            tags="plate",
        )
        self.canvas.tag_lower("plate")

    def _restyle(self) -> None:
        surface = theme.color(self._tone)
        window = bg_of(self.master)
        try:
            self.configure(bg=window)
            self.canvas.configure(bg=window)
        except tk.TclError:
            return
        for entry in self._children:
            widget = entry["widget"]
            try:
                if isinstance(widget, (tk.Frame, tk.Label, tk.Canvas)):
                    widget.configure(bg=surface)
            except tk.TclError:
                pass
        self._applied_height = -1
        self._relayout()

    def _on_destroy(self, _event: tk.Event) -> None:
        theme.unsubscribe(self._restyle)


class Control(tk.Canvas):
    """Base for interactive canvas controls: states, cursor, keyboard, theme."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        height: int = 36,
        width: int | None = None,
        bg: str | None = None,
        takefocus: bool = True,
        cursor: str = "hand2",
    ) -> None:
        super().__init__(
            parent,
            bg=bg or bg_of(parent),
            highlightthickness=0,
            bd=0,
            height=theme.px(height),
            width=theme.px(width) if width else 1,
            takefocus=1 if takefocus else 0,
            cursor=cursor,
        )
        self._enabled = True
        self._hover = False
        self._pressed = False
        self._focused = False
        self._height = theme.px(height)
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<ButtonPress-1>", self._on_press, add="+")
        self.bind("<ButtonRelease-1>", self._on_release, add="+")
        self.bind("<FocusIn>", self._on_focus_in, add="+")
        self.bind("<FocusOut>", self._on_focus_out, add="+")
        self.bind("<Configure>", lambda _event: self.repaint(), add="+")
        self.bind("<Destroy>", self._on_destroy, add="+")
        theme.subscribe(self._restyle)

    # --- state

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = bool(enabled)
        self.configure(cursor="hand2" if enabled else "arrow")
        self.repaint()

    def enabled(self) -> bool:
        return self._enabled

    def _on_enter(self, _event=None) -> None:
        if not self._enabled:
            return
        self._hover = True
        self.repaint()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self._pressed = False
        self.repaint()

    def _on_press(self, _event=None) -> None:
        if not self._enabled:
            return
        self._pressed = True
        self.repaint()

    def _on_release(self, _event=None) -> None:
        if not self._enabled:
            return
        was = self._pressed
        self._pressed = False
        self.repaint()
        if was:
            self.activate()

    def _on_focus_in(self, _event=None) -> None:
        self._focused = True
        self.repaint()

    def _on_focus_out(self, _event=None) -> None:
        self._focused = False
        self.repaint()

    def activate(self) -> None:
        """Called on click or keyboard activation. Overridden by subclasses."""

    def repaint(self) -> None:
        """Redraw. Overridden by subclasses."""

    def _restyle(self) -> None:
        try:
            self.configure(bg=bg_of(self.master, theme.color("window")))
        except tk.TclError:
            return
        self.repaint()

    def _on_destroy(self, _event: tk.Event) -> None:
        theme.unsubscribe(self._restyle)

    # --- helpers

    def plate(self, x1: float, y1: float, x2: float, y2: float, radius: float, fill: str, outline: str = "", width: int = 1):
        return self.create_polygon(
            rounded_points(x1, y1, x2, y2, theme.px(radius)),
            fill=fill,
            outline=outline,
            width=width,
        )

    def focus_ring(self, x1: float, y1: float, x2: float, y2: float, radius: float) -> None:
        if not self._focused:
            return
        self.create_polygon(
            rounded_points(x1 + 1, y1 + 1, x2 - 1, y2 - 1, theme.px(radius)),
            fill="",
            outline=theme.color("accent"),
            width=theme.px(2),
        )


class Button(Control):
    """Text button. Kinds: primary, secondary, ghost, danger, link."""

    KINDS = ("primary", "secondary", "ghost", "danger", "link")

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        command: Callable[[], None] | None = None,
        *,
        kind: str = "secondary",
        icon: str | None = None,
        width: int | None = None,
        height: int = 34,
        padx: int = 14,
        bg: str | None = None,
    ) -> None:
        self._text = text
        self._command = command
        self._kind = kind if kind in self.KINDS else "secondary"
        self._icon = icon
        self._padx = theme.px(padx)
        self._explicit_width = width is not None
        natural = self._natural_width()
        super().__init__(parent, height=height, width=width or natural, bg=bg)
        if width is not None:
            self.configure(width=theme.px(width))
        self.bind("<Return>", lambda _e: self.activate(), add="+")
        self.bind("<space>", lambda _e: self.activate(), add="+")
        self.repaint()

    def _natural_width(self) -> int:
        text_width = theme.font("body_strong").measure(self._text) if self._text else 0
        icon_width = theme.px(18) if self._icon else 0
        gap = theme.px(7) if self._icon and self._text else 0
        return int(text_width + icon_width + gap + 2 * self._padx)

    def set_text(self, text: str) -> None:
        self._text = text
        if not self._explicit_width:
            self.configure(width=self._natural_width())
        self.repaint()

    def text(self) -> str:
        return self._text

    def set_enabled(self, enabled: bool) -> None:
        super().set_enabled(enabled)
        if not enabled:
            self.configure(takefocus=0)
        else:
            self.configure(takefocus=1)

    def activate(self) -> None:
        if self._command is not None and self._enabled:
            self._command()

    def _colors(self) -> tuple[str, str, str]:
        palette = theme.palette
        hover = self._hover
        if not self._enabled:
            return palette.surface_alt, palette.text_tertiary, palette.border
        if self._kind == "primary":
            return (palette.accent_hover if hover else palette.accent), palette.on_accent, ""
        if self._kind == "danger":
            # Destructive actions read as text and outline first; only the
            # hover state goes fully solid, so a mis-click is unlikely.
            if hover:
                return palette.danger, palette.on_accent, ""
            return palette.danger_soft, palette.danger, palette.danger
        if self._kind == "ghost":
            return (palette.surface_hover if hover else self._canvas_bg()), palette.text, ""
        if self._kind == "link":
            return self._canvas_bg(), palette.accent, ""
        return (
            palette.surface_hover if hover else palette.surface_alt,
            palette.text,
            palette.border_strong,
        )

    def _canvas_bg(self) -> str:
        try:
            return str(self.cget("bg"))
        except tk.TclError:
            return theme.color("window")

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = int(self.cget("width"))
        height = self._height
        fill, fg, outline = self._colors()
        radius = 5
        if self._kind != "link":
            self.plate(0.5, 0.5, width - 0.5, height - 0.5, radius, fill, outline)
        if self._kind == "link":
            self.create_text(
                width / 2, height / 2, text=self._text, fill=fg,
                font=theme.font("body_strong"), anchor="center",
            )
            self.focus_ring(0, 0, width, height, radius)
            return
        if self._pressed:
            self.plate(0.5, 0.5, width - 0.5, height - 0.5, radius, theme.color("surface_hover") if self._kind != "primary" else theme.palette.accent_hover, "")
        text_width = theme.font("body_strong").measure(self._text) if self._text else 0
        icon_width = theme.px(16) if self._icon else 0
        gap = theme.px(7) if self._icon and self._text else 0
        total = icon_width + gap + text_width
        start = (width - total) / 2
        if self._icon:
            icons.draw(
                self, self._icon,
                start + icon_width / 2, height / 2,
                size=theme.px(16), color=fg,
            )
        if self._text:
            self.create_text(
                start + icon_width + gap, height / 2,
                text=self._text, fill=fg, font=theme.font("body_strong"), anchor="w",
            )
        self.focus_ring(0.5, 0.5, width - 0.5, height - 0.5, radius)


class IconButton(Control):
    """Square ghost button with a single glyph. Needs ``tooltip`` for meaning."""

    def __init__(
        self,
        parent: tk.Misc,
        icon: str,
        command: Callable[[], None] | None = None,
        *,
        size: int = 30,
        tooltip: str = "",
        bg: str | None = None,
    ) -> None:
        self._icon = icon
        self._command = command
        self._tooltip = tooltip
        self._size = theme.px(size)
        super().__init__(parent, height=size, width=size, bg=bg)
        self.bind("<Return>", lambda _e: self.activate(), add="+")
        self.bind("<space>", lambda _e: self.activate(), add="+")
        self.repaint()

    def activate(self) -> None:
        if self._command is not None and self._enabled:
            self._command()

    def set_icon(self, name: str) -> None:
        self._icon = name
        self.repaint()

    def repaint(self) -> None:
        self.delete("all")
        size = self._size
        if self._hover and self._enabled:
            self.plate(0.5, 0.5, size - 0.5, size - 0.5, 5, theme.color("surface_alt"))
        if self._pressed:
            self.plate(0.5, 0.5, size - 0.5, size - 0.5, 5, theme.color("surface_hover"))
        color = theme.color("text") if self._enabled else theme.color("text_tertiary")
        if self._hover and self._enabled:
            color = theme.color("accent")
        icons.draw(self, self._icon, size / 2, size / 2, size=theme.px(16), color=color)
        self.focus_ring(0.5, 0.5, size - 0.5, size - 0.5, 5)


class Switch(Control):
    """Windows 11 style toggle with an optional two line label.

    The whole row is clickable and focusable: a 20px track alone is too small a
    target for a mouse and impossible for keyboard users.
    """

    def __init__(
        self,
        parent: tk.Misc,
        variable: tk.BooleanVar,
        command: Callable[[], None] | None = None,
        *,
        text: str = "",
        description: str = "",
        bg: str | None = None,
        width: int | None = None,
    ) -> None:
        self.variable = variable
        self._command = command
        self._text = text
        self._description = description
        self._track_w = theme.px(42)
        self._track_h = theme.px(22)
        self._knob = self._track_h - theme.px(6)
        self._position = 1.0 if variable.get() else 0.0
        self._animation: str | None = None
        text_height = 0
        if text:
            text_height += theme.line_height("body")
        if description:
            text_height += theme.line_height("caption") + theme.px(2)
        height = max(self._track_h, text_height) + theme.px(6)
        super().__init__(parent, height=height, width=width, bg=bg)
        self.bind("<Return>", lambda _e: self.activate(), add="+")
        self.bind("<space>", lambda _e: self.activate(), add="+")
        variable.trace_add("write", lambda *_: self._sync())
        self.repaint()

    def _sync(self) -> None:
        target = 1.0 if self.variable.get() else 0.0
        if abs(target - self._position) < 0.01:
            return
        self._animate(target)

    def _set_position(self, value: float) -> None:
        self._position = value
        self.repaint()

    def _animate(self, target: float) -> None:
        if self._animation is not None:
            try:
                self.after_cancel(self._animation)
            except (tk.TclError, ValueError):
                pass
            self._animation = None
        steps = 6
        start = self._position

        def tick(index: int = 1) -> None:
            progress = index / steps
            eased = 1 - (1 - progress) ** 2
            self._set_position(start + (target - start) * eased)
            if index < steps:
                self._animation = self.after(theme.duration(140) // steps or 1, tick, index + 1)
            else:
                self._animation = None

        if theme.duration(140) == 0:
            self._set_position(target)
        else:
            tick()

    def activate(self) -> None:
        if not self._enabled:
            return
        self.variable.set(not self.variable.get())
        if self._command is not None:
            self._command()

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = theme.px(360)
        height = int(self.cget("height"))
        track_x2 = width - theme.px(2)
        track_x1 = track_x2 - self._track_w
        track_y1 = (height - self._track_h) / 2
        track_y2 = track_y1 + self._track_h
        on = self._position > 0.5
        if not self._enabled:
            track_fill = theme.color("surface_alt")
            knob_fill = theme.color("text_tertiary")
        elif on:
            track_fill = theme.color("accent")
            knob_fill = theme.color("on_accent")
        else:
            # Выключенный трек должен быть заметен на карточке: 3:1 к фону.
            track_fill = theme.color("text_tertiary")
            knob_fill = theme.color("surface")
        if self._hover and self._enabled:
            track_fill = theme.color("accent_hover") if on else theme.color("text_secondary")
        self.plate(track_x1, track_y1, track_x2, track_y2, self._track_h / 2, track_fill)
        travel = self._track_w - self._knob - theme.px(6)
        cx = track_x1 + theme.px(3) + self._knob / 2 + travel * self._position
        cy = (track_y1 + track_y2) / 2
        r = self._knob / 2
        self.create_oval(cx - r, cy - r, cx + r, cy + r, fill=knob_fill, outline="")
        text_width = width - self._track_w - theme.px(14)
        if self._text:
            desc_offset = theme.line_height("caption") + theme.px(2) if self._description else 0
            self.create_text(
                theme.px(2), height / 2 - desc_offset / 2,
                text=self._text, fill=theme.color("text"), font=theme.font("body"), anchor="w",
            )
        if self._description:
            self.create_text(
                theme.px(2), height / 2 + theme.line_height("caption") / 2 + theme.px(1),
                text=self._description, fill=theme.color("text_secondary"),
                font=theme.font("caption"), anchor="w", width=max(theme.px(120), text_width),
            )
        self.focus_ring(0, 0, width, height, 6)


class Segmented(Control):
    """Segmented control for two to five mutually exclusive options."""

    def __init__(
        self,
        parent: tk.Misc,
        options: Iterable[tuple[str, str]],
        value: str,
        on_change: Callable[[str], None] | None = None,
        *,
        height: int = 34,
        width: int | None = None,
        bg: str | None = None,
    ) -> None:
        self._choices = list(options)
        self._value = value
        self._on_change = on_change
        self._pad = theme.px(12)
        natural = sum(self._segment_width(label) for _, label in self._choices) + theme.px(6)
        super().__init__(parent, height=height, width=width or natural, bg=bg)
        if width:
            self.configure(width=theme.px(width))
        self.bind("<Left>", lambda _e: self._step(-1), add="+")
        self.bind("<Right>", lambda _e: self._step(1), add="+")
        self.bind("<Return>", lambda _e: self._step(1), add="+")
        self.bind("<space>", lambda _e: self._step(1), add="+")
        self.repaint()

    def _segment_width(self, text: str) -> int:
        return int(theme.font("body").measure(text) + 2 * self._pad)

    def set_value(self, value: str, notify: bool = False) -> None:
        if value not in [option for option, _ in self._choices]:
            return
        changed = value != self._value
        self._value = value
        self.repaint()
        if changed and notify and self._on_change is not None:
            self._on_change(value)

    def value(self) -> str:
        return self._value

    def _step(self, direction: int) -> None:
        if not self._enabled:
            return
        values = [option for option, _ in self._choices]
        try:
            index = values.index(self._value)
        except ValueError:
            index = 0
        index = (index + direction) % len(values)
        self.set_value(values[index], notify=True)

    def _pointer_value(self, x: float) -> str | None:
        width = self.winfo_width()
        count = len(self._choices)
        if not count:
            return None
        segment = (width - theme.px(6)) / count
        index = int((x - theme.px(3)) // segment)
        index = max(0, min(count - 1, index))
        return self._choices[index][0]

    def _on_press(self, event=None) -> None:
        if not self._enabled:
            return
        target = self._pointer_value(event.x) if event is not None else None
        if target is not None:
            self.set_value(target, notify=True)
        super()._on_press(event)

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = int(self.cget("width")) or theme.px(300)
        height = int(self.cget("height"))
        radius = 7
        self.plate(0.5, 0.5, width - 0.5, height - 0.5, radius, theme.color("surface_alt"), theme.color("border"))
        count = max(1, len(self._choices))
        segment = (width - theme.px(6)) / count
        for index, (value, text) in enumerate(self._choices):
            x1 = theme.px(3) + index * segment
            selected = value == self._value
            if selected:
                self.plate(
                    x1 + 2, theme.px(3) + 1, x1 + segment - 2, height - theme.px(3) - 1,
                    5, theme.color("accent"), "",
                )
                color = theme.color("on_accent")
            else:
                color = theme.color("text_secondary")
            if not self._enabled:
                color = theme.color("text_tertiary")
            self.create_text(
                x1 + segment / 2, height / 2, text=text, fill=color,
                font=theme.font("body_strong"), anchor="center",
            )
        self.focus_ring(0.5, 0.5, width - 0.5, height - 0.5, radius)


class Select(Control):
    """Dropdown. Tk's option menu cannot be themed, so this one owns its menu."""

    def __init__(
        self,
        parent: tk.Misc,
        options: Iterable[tuple[str, str]],
        value: str,
        on_change: Callable[[str], None] | None = None,
        *,
        width: int = 240,
        height: int = 34,
        bg: str | None = None,
    ) -> None:
        self._choices = list(options)
        self._value = value
        self._on_change = on_change
        self._menu: tk.Toplevel | None = None
        self._hover_index = -1
        super().__init__(parent, height=height, width=width, bg=bg)
        self.configure(width=theme.px(width))
        self._refresh_width()
        self.bind("<Return>", lambda _e: self.open_menu(), add="+")
        self.bind("<space>", lambda _e: self.open_menu(), add="+")
        self.bind("<Escape>", lambda _e: self.close_menu(), add="+")
        self.repaint()

    def _label_for(self, value: str) -> str:
        for option, text in self._choices:
            if option == value:
                return text
        return self._choices[0][1] if self._choices else ""

    def options(self) -> list[tuple[str, str]]:
        return list(self._choices)

    def set_options(self, options: Iterable[tuple[str, str]], value: str | None = None) -> None:
        self._choices = list(options)
        values = [option for option, _ in self._choices]
        if value in values:
            self._value = value
        elif self._value not in values:
            self._value = values[0] if values else ""
        self._refresh_width()
        self.repaint()

    def _refresh_width(self) -> None:
        widest = max([theme.font("body").measure(text) for _, text in self._choices] or [theme.px(80)])
        self.configure(width=int(widest + theme.px(46)))

    def value(self) -> str:
        return self._value

    def set_value(self, value: str, notify: bool = False) -> None:
        if value == self._value:
            return
        self._value = value
        self.repaint()
        if notify and self._on_change is not None:
            self._on_change(value)

    def activate(self) -> None:
        self.open_menu()

    def open_menu(self) -> None:
        if not self._enabled:
            return
        if self._menu is not None:
            self.close_menu()
            return
        palette = theme.palette
        menu = tk.Toplevel(self)
        menu.overrideredirect(True)
        menu.attributes("-topmost", True)
        self._menu = menu
        rows = len(self._choices)
        row_h = theme.px(32)
        pad = theme.px(6)
        width = max(self.winfo_width(), theme.px(160))
        height = rows * row_h + 2 * pad
        x = self.winfo_rootx()
        y = self.winfo_rooty() + self.winfo_height() + theme.px(4)
        screen_h = self.winfo_screenheight()
        if y + height > screen_h - theme.px(20):
            y = self.winfo_rooty() - height - theme.px(4)
        menu.geometry(f"{width}x{height}+{x}+{y}")
        canvas = tk.Canvas(menu, bg=palette.window, highlightthickness=0, bd=0)
        canvas.pack(fill="both", expand=True)
        canvas.create_polygon(
            rounded_points(0.5, 0.5, width - 0.5, height - 0.5, theme.px(8)),
            fill=palette.surface, outline=palette.border_strong, width=1,
        )
        for index, (value, text) in enumerate(self._choices):
            top = pad + index * row_h
            item = canvas.create_text(
                theme.px(12), top + row_h / 2, text=text, anchor="w",
                fill=palette.accent if value == self._value else palette.text,
                font=theme.font("body"),
            )
            band = canvas.create_rectangle(
                theme.px(3), top, width - theme.px(3), top + row_h,
                fill="", outline="",
            )
            canvas.tag_lower(band, item)
            canvas.tag_bind(band, "<Enter>", lambda _e, i=index: self._hover_row(canvas, i))
            canvas.tag_bind(band, "<Leave>", lambda _e: self._hover_row(canvas, -1))
            canvas.tag_bind(band, "<ButtonRelease-1>", lambda _e, v=value: self._pick(v))
            if value == self._value:
                canvas.create_oval(
                    width - theme.px(18), top + row_h / 2 - theme.px(3),
                    width - theme.px(12), top + row_h / 2 + theme.px(3),
                    fill=palette.accent, outline="",
                )
        menu.bind("<Escape>", lambda _e: self.close_menu())
        menu.bind("<FocusOut>", lambda _e: self.close_menu())
        menu.bind("<Button-1>", lambda _e: self.close_menu())
        canvas.bind("<Button-1>", lambda _e: self.close_menu())
        try:
            menu.focus_force()
        except tk.TclError:
            pass

    def _hover_row(self, canvas: tk.Canvas, index: int) -> None:
        if self._menu is None or not self._menu.winfo_exists():
            return
        self._hover_index = index
        row_h = theme.px(32)
        pad = theme.px(6)
        width = self._menu.winfo_width()
        canvas.delete("hover")
        if index >= 0:
            top = pad + index * row_h
            canvas.create_rectangle(
                theme.px(3), top, width - theme.px(3), top + row_h,
                fill=theme.color("surface_hover"), outline="", tags="hover",
            )
            canvas.tag_lower("hover")

    def _pick(self, value: str) -> None:
        self.close_menu()
        self.set_value(value, notify=True)
        self.focus_set()

    def close_menu(self) -> None:
        if self._menu is not None:
            try:
                self._menu.destroy()
            except tk.TclError:
                pass
            self._menu = None

    def _on_destroy(self, _event: tk.Event) -> None:
        self.close_menu()
        super()._on_destroy(_event)

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = int(self.cget("width"))
        height = int(self.cget("height"))
        fill = theme.color("surface") if self._enabled else theme.color("surface_alt")
        if self._hover and self._enabled:
            fill = theme.color("surface_hover")
        border = theme.color("accent") if self._menu is not None else theme.color("border_strong")
        self.plate(0.5, 0.5, width - 0.5, height - 0.5, 6, fill, border)
        color = theme.color("text") if self._enabled else theme.color("text_tertiary")
        self.create_text(
            theme.px(12), height / 2, text=self._label_for(self._value),
            fill=color, font=theme.font("body"), anchor="w",
        )
        icons.draw(self, "chevron", width - theme.px(18), height / 2, size=theme.px(14), color=color)
        self.focus_ring(0.5, 0.5, width - 0.5, height - 0.5, 6)


class ScrollArea(tk.Frame):
    """Vertical scroller with a slim drawn scrollbar.

    The wheel works anywhere inside, the thumb appears on hover, and content is
    laid out in ``self.body`` with its width following the viewport.
    """

    def __init__(self, parent: tk.Misc, *, bg: str | None = None) -> None:
        self._bg = bg or bg_of(parent)
        super().__init__(parent, bg=self._bg, bd=0, highlightthickness=0)
        self.canvas = tk.Canvas(self, bg=self._bg, highlightthickness=0, bd=0)
        self.canvas.pack(side="left", fill="both", expand=True)
        self.bar = tk.Canvas(self, bg=self._bg, highlightthickness=0, bd=0, width=theme.px(10))
        self.bar.pack(side="right", fill="y")
        self.body = tk.Frame(self.canvas, bg=self._bg)
        self._window = self.canvas.create_window(0, 0, window=self.body, anchor="nw")
        self._thumb: int | None = None
        self._thumb_hover = False
        self._drag_start: tuple[float, float] | None = None
        self.canvas.bind("<Configure>", self._on_canvas_configure, add="+")
        self.body.bind("<Configure>", self._on_body_configure, add="+")
        self.bar.bind("<Enter>", lambda _e: self._set_thumb_hover(True), add="+")
        self.bar.bind("<Leave>", lambda _e: self._set_thumb_hover(False), add="+")
        self.bar.bind("<Button-1>", self._on_bar_press, add="+")
        self.bar.bind("<B1-Motion>", self._on_bar_drag, add="+")
        self.bar.bind("<ButtonRelease-1>", lambda _e: setattr(self, "_drag_start", None), add="+")
        self.bind("<Enter>", lambda _e: self._bind_wheel(True), add="+")
        self.bind("<Leave>", lambda _e: self._bind_wheel(False), add="+")
        self.canvas.bind("<MouseWheel>", self._on_wheel, add="+")
        for sequence in ("<Up>", "<Down>", "<Prior>", "<Next>"):
            self.canvas.bind(sequence, self._on_key, add="+")
        self.canvas.configure(takefocus=0)

    # --- wiring

    def _bind_wheel(self, active: bool) -> None:
        if active:
            self.canvas.bind_all("<MouseWheel>", self._on_wheel)
        else:
            self.canvas.unbind_all("<MouseWheel>")

    def _on_wheel(self, event: tk.Event) -> str:
        self._scroll_by(-1 * (event.delta // 120) * theme.px(60))
        return "break"

    def _on_key(self, event: tk.Event) -> str:
        step = {"Up": -1, "Down": 1, "Prior": -1, "Next": 1}.get(event.keysym, 0)
        self._scroll_by(step * theme.px(120), page=event.keysym in ("Prior", "Next"))
        return "break"

    def _on_canvas_configure(self, event: tk.Event) -> None:
        self.canvas.itemconfigure(self._window, width=event.width)
        self._refresh_bar()

    def _on_body_configure(self, _event: tk.Event) -> None:
        self.canvas.configure(scrollregion=self.canvas.bbox("all"))
        self._refresh_bar()

    # --- scrolling

    def _scroll_by(self, delta: float, page: bool = False) -> None:
        if page:
            delta = delta * 2
        region = self.canvas.cget("scrollregion").split()
        if len(region) != 4:
            return
        total = float(region[3]) - float(region[1])
        view = self.canvas.winfo_height()
        if total <= view:
            return
        first = self.canvas.canvasy(0)
        new_first = max(0.0, min(total - view, first + delta))
        if abs(new_first - first) > 0.5:
            self.canvas.yview_moveto(new_first / total)
        self._refresh_bar()

    def scroll_to_top(self) -> None:
        self.canvas.yview_moveto(0)
        self._refresh_bar()

    def scroll_to(self, widget: tk.Widget) -> None:
        try:
            self.canvas.yview_moveto(max(0, widget.winfo_y()) / max(1, self.body.winfo_height()))
        except tk.TclError:
            pass

    def _set_thumb_hover(self, hover: bool) -> None:
        self._thumb_hover = hover
        self._refresh_bar()

    def _refresh_bar(self) -> None:
        self.bar.delete("all")
        self.bar.configure(bg=self._bg)
        height = self.bar.winfo_height()
        width = self.bar.winfo_width()
        region = self.canvas.cget("scrollregion").split()
        if len(region) != 4 or height <= 1:
            return
        total = float(region[3]) - float(region[1])
        view = self.canvas.winfo_height()
        if total <= view + 1:
            return
        first = self.canvas.canvasy(0)
        thumb_h = max(theme.px(28), height * view / total)
        top = (height - thumb_h) * (first / max(1.0, total - view))
        color = theme.color("text_tertiary") if self._thumb_hover else theme.color("scrollbar")
        self._thumb = self.bar.create_polygon(
            rounded_points(width - theme.px(7), top + 2, width - theme.px(2), top + thumb_h - 2, theme.px(3)),
            fill=color, outline="",
        )

    def _on_bar_press(self, event: tk.Event) -> None:
        self._drag_start = (event.y, self.canvas.canvasy(0))
        self._set_thumb_hover(True)

    def _on_bar_drag(self, event: tk.Event) -> None:
        if self._drag_start is None:
            return
        start_y, start_first = self._drag_start
        height = max(1, self.bar.winfo_height())
        region = self.canvas.cget("scrollregion").split()
        if len(region) != 4:
            return
        total = float(region[3]) - float(region[1])
        view = self.canvas.winfo_height()
        delta = (event.y - start_y) / height * total
        new_first = max(0.0, min(total - view, start_first + delta))
        self.canvas.yview_moveto(new_first / max(1.0, total))
        self._refresh_bar()

    def destroy(self) -> None:
        try:
            self.canvas.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
        super().destroy()


class ProgressBar(Control):
    """Determinate or indeterminate progress. Height 6 by default."""

    def __init__(
        self,
        parent: tk.Misc,
        *,
        height: int = 6,
        value: float | None = 0.0,
        bg: str | None = None,
    ) -> None:
        self._value = value
        self._phase = 0.0
        self._timer: str | None = None
        super().__init__(parent, height=height, width=120, bg=bg, takefocus=False, cursor="arrow")
        self.repaint()
        if value is None:
            self._start_indeterminate()

    def set_value(self, value: float | None) -> None:
        self._value = value
        if value is None:
            self._start_indeterminate()
        else:
            self._stop_indeterminate()
        self.repaint()

    def _start_indeterminate(self) -> None:
        if self._timer is not None:
            return

        def tick() -> None:
            self._phase = (self._phase + 0.035) % 1.0
            self.repaint()
            self._timer = self.after(theme.duration(40) or 40, tick)

        if theme.duration(40) == 0:
            self._phase = 0.5
            self.repaint()
            return
        tick()

    def _stop_indeterminate(self) -> None:
        if self._timer is not None:
            try:
                self.after_cancel(self._timer)
            except (tk.TclError, ValueError):
                pass
            self._timer = None

    def _on_destroy(self, _event: tk.Event) -> None:
        self._stop_indeterminate()
        super()._on_destroy(_event)

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            return
        if self._value is not None and float(self._value) <= 0.0:
            # Нулевой прогресс не рисуем: пустая полоса выглядит как разделитель.
            return
        height = int(self.cget("height"))
        radius = height / 2
        self.plate(0, 0, width, height, radius, theme.color("border"))
        if self._value is None:
            segment = width * 0.3
            start = -segment + (width + segment) * self._phase
            x1 = max(0, start)
            x2 = min(width, start + segment)
            if x2 > x1:
                self.plate(x1, 0, x2, height, radius, theme.color("accent"))
        else:
            value = max(0.0, min(1.0, float(self._value)))
            filled = width * value
            if filled > 1:
                self.plate(0, 0, filled, height, radius, theme.color("accent"))


class LevelMeter(Control):
    """Live input level for microphone testing: bar plus peak marker."""

    def __init__(self, parent: tk.Misc, *, height: int = 10, width: int = 280, bg: str | None = None) -> None:
        self._level = 0.0
        self._peak = 0.0
        super().__init__(parent, height=height, width=width, bg=bg, takefocus=False, cursor="arrow")

    def set_level(self, level: float) -> None:
        self._level = max(0.0, min(1.0, level))
        self._peak = max(self._level, self._peak * 0.97)
        self.repaint()

    def reset(self) -> None:
        self._level = self._peak = 0.0
        self.repaint()

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            return
        height = int(self.cget("height"))
        radius = height / 2
        self.plate(0, 0, width, height, radius, theme.color("border"))
        if self._level > 0.01:
            color = "success" if self._level < 0.8 else "warning"
            self.plate(0, 0, width * self._level, height, radius, theme.color(color))
        if self._peak > 0.01:
            x = width * self._peak
            self.create_line(x, 0, x, height, fill=theme.color("text_tertiary"), width=1)


class Waveform(Control):
    """The product's one visual motif: a calm line that comes alive in use.

    Idle it is a flat hairline; while recording it draws the input level; while
    processing it flows. It exists to answer "is it hearing me?" without text.
    """

    BAR_COUNT = 56

    def __init__(self, parent: tk.Misc, *, height: int = 22, bg: str | None = None) -> None:
        self._levels: list[float] = [0.0] * self.BAR_COUNT
        self._mode = "idle"
        self._timer: str | None = None
        self._phase = 0.0
        super().__init__(parent, height=height, width=200, bg=bg, takefocus=False, cursor="arrow")
        self.repaint()

    def set_mode(self, mode: str) -> None:
        """mode: idle, recording, working, error."""
        if mode == self._mode:
            return
        self._mode = mode
        if mode in ("working",):
            self._start_loop()
        else:
            self._stop_loop()
        self.repaint()

    def push_level(self, level: float) -> None:
        if self._mode != "recording":
            return
        history = self._levels[1:]
        history.append(max(0.04, min(1.0, level)))
        self._levels = history
        self.repaint()

    def _start_loop(self) -> None:
        if self._timer is not None:
            return

        def tick() -> None:
            self._phase = (self._phase + 0.09) % 6.283
            self.repaint()
            self._timer = self.after(theme.duration(60) or 60, tick)

        if theme.duration(60) == 0:
            return
        tick()

    def _stop_loop(self) -> None:
        if self._timer is not None:
            try:
                self.after_cancel(self._timer)
            except (tk.TclError, ValueError):
                pass
            self._timer = None

    def _on_destroy(self, _event: tk.Event) -> None:
        self._stop_loop()
        super()._on_destroy(_event)

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            return
        height = int(self.cget("height"))
        # Шаг баров считается от ширины: одинаковая плотность на любом
        # масштабе и в любом размере окна.
        count = self.BAR_COUNT
        slot = width / count
        bar_w = max(1.5, min(theme.px(4), slot * 0.58))
        mid = height / 2
        import math

        if self._mode in ("idle", "error"):
            # В покое — тонкая наборная линейка с короткой синей засечкой.
            # Она напоминает о курсоре, но не мигает и не требует внимания.
            color = theme.color("border_strong") if self._mode == "idle" else theme.color("danger")
            self.create_line(0, mid, width, mid, fill=color, width=1)
            if self._mode == "idle":
                self.create_line(0, mid, theme.px(34), mid, fill=theme.color("accent"), width=theme.px(2))
            return
        for index in range(count):
            x = index * slot + (slot - bar_w) / 2
            if self._mode == "recording":
                # Плавное затухание к краям превращает случайные уровни
                # микрофона в осмысленную звуковую дорожку.
                edge = min(1.0, (index + 2) / 6, (count - index) / 6)
                energy = self._levels[index] * edge
                bar = max(theme.px(2), (height - theme.px(4)) * energy)
                color = theme.color("accent")
            else:  # working
                wave = (math.sin(self._phase + index * 0.38) + 1) / 2
                edge = min(1.0, (index + 2) / 8, (count - index) / 8)
                bar = max(theme.px(2), (height - theme.px(6)) * (0.18 + 0.62 * wave ** 2) * edge)
                color = theme.color("accent")
            self.create_polygon(
                rounded_points(x, mid - bar / 2, x + bar_w, mid + bar / 2, bar_w / 2),
                fill=color, outline="",
            )


class StatusDot(Control):
    """Block cursor used as a state mark. It pulses only while listening."""

    def __init__(self, parent: tk.Misc, *, size: int = 10, bg: str | None = None) -> None:
        self._color = theme.color("text_tertiary")
        self._pulse = False
        self._timer: str | None = None
        self._phase = 0.0
        super().__init__(parent, height=size, width=size, bg=bg, takefocus=False, cursor="arrow")

    def set_color(self, color: str) -> None:
        self._color = color
        self.repaint()

    def set_pulse(self, pulse: bool) -> None:
        self._pulse = pulse
        if pulse:
            self._start()
        else:
            self._stop()
        self.repaint()

    def _start(self) -> None:
        if self._timer is not None:
            return

        def tick() -> None:
            self._phase = (self._phase + 0.12) % 6.283
            self.repaint()
            self._timer = self.after(theme.duration(70) or 70, tick)

        if theme.duration(70) == 0:
            return
        tick()

    def _stop(self) -> None:
        if self._timer is not None:
            try:
                self.after_cancel(self._timer)
            except (tk.TclError, ValueError):
                pass
            self._timer = None

    def _on_destroy(self, _event: tk.Event) -> None:
        self._stop()
        super()._on_destroy(_event)

    def repaint(self) -> None:
        import math

        self.delete("all")
        width = self.winfo_width()
        size = min(width, int(self.cget("height")))
        if size <= 1:
            return
        cx = cy = size / 2
        plate = max(theme.px(2), size - theme.px(3))
        x1 = cx - plate / 2
        y1 = cy - plate / 2
        x2 = cx + plate / 2
        y2 = cy + plate / 2
        if self._pulse:
            halo = (math.sin(self._phase) + 1) / 2
            grow = theme.px(2) + theme.px(2) * halo
            self.create_polygon(
                rounded_points(x1 - grow, y1 - grow, x2 + grow, y2 + grow, theme.px(3)),
                fill="", outline=self._color, width=1,
            )
        self.create_polygon(
            rounded_points(x1, y1, x2, y2, theme.px(2)),
            fill=self._color, outline="",
        )


class RadioCard(tk.Frame):
    """Large selectable card, used by the wizard to pick a configuration."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        description: str,
        *,
        badge: str = "",
        selected: bool = False,
        command: Callable[[], None] | None = None,
        bg: str | None = None,
    ) -> None:
        self._bg = bg or bg_of(parent)
        super().__init__(parent, bg=self._bg, bd=0, highlightthickness=0)
        self._selected = selected
        self._command = command
        self._canvas = tk.Canvas(self, bg=self._bg, highlightthickness=0, bd=0)
        self._canvas.pack(fill="both", expand=True)
        self.width = theme.px(520)
        self.height = theme.px(116)
        self._canvas.configure(width=self.width, height=self.height)
        self._canvas.bind("<Button-1>", lambda _e: self.invoke())
        self._canvas.bind("<Enter>", self._on_enter)
        self._canvas.bind("<Leave>", self._on_leave)
        self._canvas.bind("<Configure>", self._on_configure, add="+")
        self._hover = False
        self._title = title
        self._description = description
        self._badge = badge
        self._canvas.configure(takefocus=1, cursor="hand2")
        self._canvas.bind("<Return>", lambda _e: self.invoke())
        self._canvas.bind("<space>", lambda _e: self.invoke())
        self._canvas.bind("<FocusIn>", lambda _e: self.repaint())
        self._canvas.bind("<FocusOut>", lambda _e: self.repaint())
        self.repaint()

    def select(self, value: bool) -> None:
        self._selected = value
        self.repaint()

    def invoke(self) -> None:
        if self._command is not None:
            self._command()

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self.repaint()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self.repaint()

    def _on_configure(self, event: tk.Event) -> None:
        self.width = event.width
        self.height = event.height
        self.repaint()

    def repaint(self) -> None:
        canvas = self._canvas
        canvas.delete("all")
        width, height = max(2, self.width), max(2, self.height)
        fill = theme.color("surface")
        outline = theme.color("accent") if self._selected else theme.color("border")
        if self._hover and not self._selected:
            outline = theme.color("border_strong")
            fill = theme.color("surface_alt")
        canvas.create_polygon(
            rounded_points(1, 1, width - 1, height - 1, theme.px(10)),
            fill=fill, outline=outline, width=theme.px(2) if self._selected else 1,
        )
        pad = theme.px(14)
        # Место под галочку резервируется заранее, иначе она ложится на текст.
        title_width = width - 2 * pad - (theme.px(22) if self._selected else 0)
        title = canvas.create_text(
            pad, pad, text=self._title, anchor="nw", fill=theme.color("text"),
            font=theme.font("h2"), width=title_width,
        )
        title_box = canvas.bbox(title) or (0, 0, 0, pad)
        desc_top = title_box[3] + theme.px(6)
        canvas.create_text(
            pad, desc_top, text=self._description, anchor="nw",
            fill=theme.color("text_secondary"), font=theme.font("caption"),
            width=width - 2 * pad,
        )
        if self._badge:
            badge_h = theme.px(22)
            y = height - pad - badge_h
            text_width = theme.font("caption").measure(self._badge)
            canvas.create_polygon(
                rounded_points(pad, y, pad + text_width + theme.px(16), y + badge_h, badge_h / 2),
                fill=theme.color("accent_soft"), outline="",
            )
            canvas.create_text(
                pad + theme.px(8), y + badge_h / 2, text=self._badge, anchor="w",
                fill=theme.color("accent"), font=theme.font("caption"),
            )
        if self._selected:
            r = theme.px(10)
            cx = width - pad - r
            cy = pad + r
            canvas.create_oval(cx - r, cy - r, cx + r, cy + r, fill=theme.color("accent"), outline="")
            icons.draw(canvas, "check", cx, cy, size=theme.px(12), color=theme.color("on_accent"), width=2)


class Badge(Control):
    """Small state label. Used only where it carries real status."""

    def __init__(
        self,
        parent: tk.Misc,
        text: str,
        *,
        tone: str = "neutral",
        bg: str | None = None,
    ) -> None:
        self._text = text
        self._tone = tone
        width = theme.font("caption_strong").measure(text) + theme.px(18)
        super().__init__(parent, height=24, width=width, bg=bg, takefocus=False, cursor="arrow")
        self.configure(width=int(width))

    def text(self) -> str:
        return self._text

    def set_text(self, text: str, tone: str | None = None) -> None:
        self._text = text
        if tone:
            self._tone = tone
        self.configure(width=int(theme.font("caption_strong").measure(text) + theme.px(18)))
        self.repaint()

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = int(self.cget("width"))
        height = int(self.cget("height"))
        tones = {
            "neutral": ("surface_alt", "text_secondary"),
            "accent": ("accent_soft", "accent"),
            "success": ("success_soft", "success"),
            "warning": ("warning_soft", "warning"),
            "danger": ("danger_soft", "danger"),
        }
        fill_role, fg_role = tones.get(self._tone, tones["neutral"])
        self.plate(0, 0, width, height, 5, theme.color(fill_role))
        self.create_text(
            width / 2, height / 2, text=self._text, fill=theme.color(fg_role),
            font=theme.font("caption_strong"), anchor="center",
        )


def brand_mark(parent: tk.Misc, *, size: int = 36, bg: str | None = None) -> tk.Canvas:
    """The pilcrow on a cobalt tile: Dictation's one recognisable mark.

    A paragraph sign is the right emblem for spoken text that becomes written
    text. It is drawn from the same theme tokens as every other control, so it
    stays crisp at any scale and in either theme.
    """
    surface = bg or bg_of(parent)
    side = theme.px(size)
    canvas = tk.Canvas(parent, width=side, height=side, bg=surface, highlightthickness=0, bd=0)
    inset = theme.px(1)
    canvas.create_polygon(
        rounded_points(inset, inset, side - inset, side - inset, theme.px(9)),
        fill=theme.color("accent"), outline="",
    )
    canvas.create_text(
        side / 2, side / 2 - theme.px(1), text="¶",
        fill=theme.color("on_accent"), font=theme.font("mark"), anchor="center",
    )
    return canvas


def row(parent: tk.Misc, *, bg: str | None = None, gap: int = 8, expand: bool = False) -> tk.Frame:
    """Horizontal group with a background that matches its parent."""
    frame = tk.Frame(parent, bg=bg or bg_of(parent), bd=0, highlightthickness=0)
    frame._gap = theme.px(gap)  # type: ignore[attr-defined]
    frame._expand = expand  # type: ignore[attr-defined]
    return frame


def pack_row(items: Iterable[tk.Widget], gap: int = 8, side: str = "left") -> None:
    """Pack widgets in a row with consistent gaps."""
    for widget in items:
        widget.pack(side=side, padx=(0, theme.px(gap)))


__all__ = [
    "Badge",
    "Button",
    "Control",
    "IconButton",
    "LevelMeter",
    "ProgressBar",
    "RadioCard",
    "RoundedPlate",
    "ScrollArea",
    "Segmented",
    "Select",
    "StatusDot",
    "Switch",
    "Waveform",
    "bg_of",
    "brand_mark",
    "caption",
    "contrast_ratio",
    "divider",
    "enable_wrap",
    "heading",
    "label",
    "pack_row",
    "row",
    "theme",
]
