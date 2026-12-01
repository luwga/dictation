"""One-time question: paste the result or only copy it?

Shown when an upgrade brings the new option to a machine that has never seen it.
A fresh install is asked inside the setup wizard instead, so the question never
appears twice and never arrives as a silent change of behaviour.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

from . import icons, widgets
from .theme import theme as ui_theme


class PastePrompt:
    def __init__(self, app, on_choice: Callable[[str | None], None]) -> None:
        import dictation as d

        self.d = d
        self.t = d.t
        self.app = app
        self.on_choice = on_choice
        self.top = tk.Toplevel(app.root)
        self.top.title(self.t("paste_prompt_title"))
        self.top.resizable(False, False)
        self.top.attributes("-topmost", True)
        self.top.protocol("WM_DELETE_WINDOW", lambda: self._choose(None))
        self.top.bind("<Escape>", lambda _event: self._choose(None))
        self._set_icon()
        self._build()

    def _set_icon(self) -> None:
        try:
            from PIL import ImageTk

            self._icon = ImageTk.PhotoImage(self.d.tray_icon().resize((32, 32)))
            self.top.iconphoto(False, self._icon)
        except Exception:  # noqa: BLE001
            pass

    def _build(self) -> None:
        palette = ui_theme.palette
        self.top.configure(bg=palette.window)
        holder = tk.Frame(self.top, bg=palette.window)
        holder.pack(fill="both", expand=True, padx=ui_theme.px(26), pady=ui_theme.px(22))
        self.top.minsize(ui_theme.px(520), ui_theme.px(300))

        head = tk.Frame(holder, bg=palette.window)
        head.pack(fill="x")
        icon = tk.Canvas(head, width=ui_theme.px(30), height=ui_theme.px(30), bg=palette.window, highlightthickness=0)
        icons.draw(icon, "dictation", ui_theme.px(15), ui_theme.px(15), size=ui_theme.px(26), color=palette.accent)
        icon.pack(side="left")
        widgets.label(head, self.t("paste_prompt_title"), font="h1", bg=palette.window).pack(
            side="left", padx=(ui_theme.px(8), 0)
        )

        widgets.label(
            holder, self.t("paste_prompt_body"), font="body", color="text_secondary",
            bg=palette.window, wrap=True,
        ).pack(anchor="w", fill="x", pady=(ui_theme.px(12), 0))

        for key, title, description in (
            ("paste", "paste_prompt_paste", "paste_prompt_paste_hint"),
            ("copy", "paste_prompt_copy", "paste_prompt_copy_hint"),
        ):
            body = (
                self.t("paste_prompt_paste_hint")
                if key == "paste"
                else self.t("paste_prompt_copy_hint")
            )
            card = widgets.RadioCard(
                holder, self.t(title), body,
                selected=False,
                command=lambda k=key: self._choose(k),
                bg=palette.window,
            )
            card.pack(fill="x", pady=(ui_theme.px(12), 0))

        widgets.label(
            holder, self.t("paste_prompt_later_hint"), font="caption",
            color="text_tertiary", bg=palette.window, wrap=True,
        ).pack(anchor="w", fill="x", pady=(ui_theme.px(10), 0))

        buttons = tk.Frame(holder, bg=palette.window)
        buttons.pack(fill="x", pady=(ui_theme.px(10), 0))
        widgets.Button(
            buttons, self.t("paste_prompt_copy"), lambda: self._choose("copy"),
            kind="ghost", bg=palette.window,
        ).pack(side="left")
        widgets.Button(
            buttons, self.t("paste_prompt_paste"), lambda: self._choose("paste"),
            kind="primary", bg=palette.window,
        ).pack(side="right")

    def _choose(self, mode: str | None) -> None:
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        self.on_choice(mode)


__all__ = ["PastePrompt"]
