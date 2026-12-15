"""Settings window: a rail, a page per concern, and no dead controls.

Everything shown here changes real behaviour. Options that were considered and
dropped (a "degree of rewriting" slider for Natural, for example) are absent on
purpose: the prompts behind those modes were measured as they are, and a slider
that does not move a measured number would be decoration.

The window writes through ``dictation`` (the application module) and calls back
into the app for anything that has to repaint or reload immediately.
"""

from __future__ import annotations

import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Callable

from . import icons, widgets
from .theme import rounded_points, theme as ui_theme

NAV_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("nav_group_app", ("general", "microphone", "pasting", "hotkeys", "appearance")),
    ("nav_group_processing", ("ai", "modes")),
    ("nav_group_system", ("advanced",)),
)

NAV_ITEMS: dict[str, tuple[str, str]] = {
    "general": ("monitor", "nav_general"),
    "microphone": ("mic", "nav_microphone"),
    "pasting": ("speech", "nav_pasting"),
    "hotkeys": ("keyboard", "nav_hotkeys"),
    "appearance": ("palette", "nav_appearance"),
    "ai": ("cpu", "nav_ai"),
    "modes": ("sliders", "nav_modes"),
    "advanced": ("gear", "nav_advanced"),
}


class NavItem(tk.Canvas):
    """One row of the left rail. Selected state is shape and weight, not just tint."""

    def __init__(self, parent: tk.Misc, key: str, icon: str, text: str, command: Callable[[str], None]) -> None:
        self.key = key
        self._icon = icon
        self._text = text
        self._command = command
        self._selected = False
        self._hover = False
        self._height = ui_theme.px(38)
        super().__init__(
            parent,
            height=self._height,
            bg=ui_theme.color("surface"),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
            takefocus=1,
        )
        self.bind("<Button-1>", lambda _event: self._command(self.key))
        self.bind("<Enter>", self._on_enter, add="+")
        self.bind("<Leave>", self._on_leave, add="+")
        self.bind("<FocusIn>", lambda _e: self.repaint(), add="+")
        self.bind("<FocusOut>", lambda _e: self.repaint(), add="+")
        self.bind("<Return>", lambda _e: self._command(self.key), add="+")
        self.bind("<space>", lambda _e: self._command(self.key), add="+")
        self.bind("<Configure>", lambda _e: self.repaint(), add="+")
        ui_theme.subscribe(self._restyle)
        self.bind("<Destroy>", lambda _e: ui_theme.unsubscribe(self._restyle), add="+")
        self.repaint()

    def set_selected(self, selected: bool) -> None:
        self._selected = selected
        self.repaint()

    def _on_enter(self, _event=None) -> None:
        self._hover = True
        self.repaint()

    def _on_leave(self, _event=None) -> None:
        self._hover = False
        self.repaint()

    def _restyle(self) -> None:
        self.configure(bg=ui_theme.color("surface"))
        self.repaint()

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = ui_theme.px(180)
        height = self._height
        palette = ui_theme.palette
        if self._selected:
            self.create_polygon(
                rounded_points(0, 1, width - ui_theme.px(2), height - 1, ui_theme.px(7)),
                fill=palette.surface_alt, outline="",
            )
            self.create_rectangle(
                0, ui_theme.px(8), ui_theme.px(3), height - ui_theme.px(8),
                fill=palette.accent, outline="",
            )
        elif self._hover:
            self.create_polygon(
                rounded_points(0, 1, width - ui_theme.px(2), height - 1, ui_theme.px(7)),
                fill=palette.surface_hover, outline="",
            )
        color = palette.accent if self._selected else palette.text_secondary
        icons.draw(self, self._icon, ui_theme.px(22), height / 2, size=ui_theme.px(18), color=color)
        self.create_text(
            ui_theme.px(42), height / 2, text=self._text, anchor="w",
            fill=palette.text if self._selected else palette.text_secondary,
            font=ui_theme.font("body_strong" if self._selected else "body"),
        )
        if self.focus_get() is self:
            self.create_polygon(
                rounded_points(1, 1, width - ui_theme.px(2) - 1, height - 1, ui_theme.px(7)),
                fill="", outline=palette.accent, width=1,
            )


class HotkeyField(tk.Canvas):
    """Captures a key combination and reports why one is rejected."""

    def __init__(
        self,
        parent: tk.Misc,
        label: str,
        on_capture: Callable[[tuple[frozenset[str], int] | None], None],
        *,
        bg: str | None = None,
        hint: str = "",
    ) -> None:
        self._on_capture = on_capture
        self._value = label
        self._listening = False
        self._hint = hint
        self._hint_tone = "text_secondary"
        super().__init__(
            parent,
            height=ui_theme.px(40),
            width=ui_theme.px(240),
            bg=bg or ui_theme.color("surface"),
            highlightthickness=0,
            bd=0,
            cursor="hand2",
        )
        self.bind("<Button-1>", lambda _event: self.start_listening())
        self.bind("<Return>", lambda _e: self.start_listening())
        self.bind("<space>", lambda _e: self.start_listening())
        self.bind("<KeyPress>", self._on_key)
        self.bind("<FocusIn>", lambda _e: self.repaint())
        self.bind("<FocusOut>", lambda _e: self.stop_listening())
        self.bind("<Configure>", lambda _e: self.repaint())
        self.configure(takefocus=1)
        self.repaint()

    def set_value(self, label: str, hint: str = "", tone: str = "text_secondary") -> None:
        self._value = label
        self._hint = hint
        self._hint_tone = tone
        self.repaint()

    def start_listening(self) -> None:
        self._listening = True
        self.focus_set()
        # Пока идёт захват, горячая клавиша не должна запускать диктовку.
        self._set_capture_guard(True)
        self.repaint()

    def stop_listening(self) -> None:
        if self._listening:
            self._listening = False
        self._set_capture_guard(False)
        self.repaint()

    def _set_capture_guard(self, active: bool) -> None:
        window = self.winfo_toplevel()
        app = getattr(window, "_dictation_app", None)
        if app is not None:
            app.capturing_hotkey = active

    def _on_key(self, event: tk.Event) -> str:
        import dictation as d

        if not self._listening:
            return "break"
        self.stop_listening()
        if event.keysym in {"Escape"}:
            self.repaint()
            return "break"
        modifiers: set[str] = set()
        if event.state & 0x4:
            modifiers.add("ctrl")
        if event.state & 0x20000 or event.state & 0x8:
            # Windows reports Alt as 0x20000 in Tk; 0x8 is the X11 bit.
            modifiers.add("alt")
        if event.state & 0x1:
            modifiers.add("shift")
        key = event.keysym.lower()
        aliases = {"return": "enter", "prior": "pageup", "next": "pagedown", "escape": "esc"}
        key = aliases.get(key, key)
        if key in {"control_l", "control_r", "alt_l", "alt_r", "shift_l", "shift_r", "win_l", "win_r", "super_l"}:
            self._listening = True
            self.repaint()
            return "break"
        code = d.VK_NAMES.get(key)
        if code is None and len(key) == 1 and key.isalnum():
            code = ord(key.upper())
        self._on_capture((frozenset(modifiers), code) if code is not None else None)
        return "break"

    def repaint(self) -> None:
        self.delete("all")
        width = self.winfo_width()
        if width <= 1:
            width = ui_theme.px(240)
        height = int(self.cget("height"))
        palette = ui_theme.palette
        fill = palette.accent_soft if self._listening else palette.field
        border = palette.accent if self._listening or self.focus_get() is self else palette.border_strong
        self.create_polygon(
            rounded_points(0.5, 0.5, width - 0.5, height - 0.5, ui_theme.px(6)),
            fill=fill, outline=border, width=ui_theme.px(2) if self._listening else 1,
        )
        text = self._value
        color = palette.text
        if self._listening:
            text = self._hint or "…"
            color = palette.accent
        self.create_text(
            ui_theme.px(12), height / 2 - (ui_theme.px(8) if self._hint and not self._listening else 0),
            text=text, anchor="w", fill=color, font=ui_theme.font("body"),
        )
        if self._hint and not self._listening:
            self.create_text(
                ui_theme.px(12), height / 2 + ui_theme.px(8), text=self._hint, anchor="w",
                fill=ui_theme.color(self._hint_tone), font=ui_theme.font("caption"),
            )


class SettingsWindow:
    """The settings dialog. Instant apply: there is no OK button to forget."""

    def __init__(self, app, page: str | None = None) -> None:
        import dictation as d

        self.d = d
        self.t = d.t
        self.app = app
        self.page = page or "general"
        self._refreshers: list[Callable[[], None]] = []
        self._mic_running = False

        self.top = tk.Toplevel(app.root)
        self.top.title(f"{self.t('app')}  ·  {self.t('settings_title')}")
        self.top.minsize(ui_theme.px(820), ui_theme.px(560))
        self.top.geometry(f"{ui_theme.px(1000)}x{ui_theme.px(700)}")
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.top.bind("<Escape>", lambda _event: self.close())
        # Ссылка на приложение нужна полю захвата горячей клавиши.
        self.top._dictation_app = app
        self._set_icon()
        self._build()
        self.show_page(self.page)

        theme_listener = self._on_theme_change
        ui_theme.subscribe(theme_listener)
        self._theme_listener = theme_listener
        self.top.bind("<Destroy>", lambda _event: ui_theme.unsubscribe(theme_listener), add="+")

    def _on_theme_change(self) -> None:
        """Тема сменилась: перестроить окно, но не внутри клика по контролу."""
        if getattr(self, "_restyle_pending", False):
            return
        self._restyle_pending = True

        def run() -> None:
            self._restyle_pending = False
            try:
                if self.top.winfo_exists():
                    self._restyle_all()
            except tk.TclError:
                pass

        try:
            self.top.after_idle(run)
        except tk.TclError:
            pass

    # --- scaffolding

    def _set_icon(self) -> None:
        try:
            from PIL import ImageTk

            image = self.d.tray_icon().resize((32, 32))
            self._icon = ImageTk.PhotoImage(image)
            self.top.iconphoto(False, self._icon)
        except Exception:  # noqa: BLE001
            pass

    def _build(self) -> None:
        palette = ui_theme.palette
        self.top.configure(bg=palette.window)
        outer = tk.Frame(self.top, bg=palette.window)
        outer.pack(fill="both", expand=True)

        # левый рельс навигации
        rail = tk.Frame(outer, bg=palette.surface, width=ui_theme.px(244))
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        tk.Frame(outer, bg=palette.border, width=1).pack(side="left", fill="y")

        brand = tk.Frame(rail, bg=palette.surface)
        brand.pack(fill="x", padx=ui_theme.px(18), pady=(ui_theme.px(22), ui_theme.px(12)))
        icon_canvas = widgets.brand_mark(brand, size=38, bg=palette.surface)
        icon_canvas.pack(side="left")
        name = tk.Frame(brand, bg=palette.surface)
        name.pack(side="left", padx=(ui_theme.px(11), 0))
        widgets.label(name, self.t("app"), font="wordmark", bg=palette.surface).pack(anchor="w")
        widgets.label(
            name, self.t("brand_tagline"), font="caption", color="text_tertiary", bg=palette.surface
        ).pack(anchor="w")

        nav_holder = tk.Frame(rail, bg=palette.surface)
        nav_holder.pack(fill="both", expand=True, padx=ui_theme.px(12), pady=(ui_theme.px(8), 0))
        self.nav: dict[str, NavItem] = {}
        for group_key, keys in NAV_GROUPS:
            widgets.label(
                nav_holder, self.t(group_key).upper(), font="mono", color="text_tertiary", bg=palette.surface
            ).pack(anchor="w", padx=ui_theme.px(10), pady=(ui_theme.px(16), ui_theme.px(5)))
            for key in keys:
                icon, label_key = NAV_ITEMS[key]
                item = NavItem(nav_holder, key, icon, self.t(label_key), self.show_page)
                item.pack(fill="x", pady=1)
                self.nav[key] = item

        rail_footer = tk.Frame(rail, bg=palette.surface)
        rail_footer.pack(fill="x", side="bottom", padx=ui_theme.px(16), pady=ui_theme.px(16))
        widgets.label(
            rail_footer, f"v{self.d.APP_VERSION}", font="mono", color="text_tertiary", bg=palette.surface
        ).pack(anchor="w", padx=ui_theme.px(2), pady=(0, ui_theme.px(8)))
        widgets.Button(
            rail_footer, self.t("settings_close"), self.close, kind="secondary",
            height=36, bg=palette.surface,
        ).pack(fill="x")

        # правая часть: заголовок страницы и прокручиваемое содержимое
        body = tk.Frame(outer, bg=palette.window)
        body.pack(side="left", fill="both", expand=True)
        self.page_header = tk.Frame(body, bg=palette.window)
        self.page_header.pack(fill="x", padx=ui_theme.px(38), pady=(ui_theme.px(28), 0))
        header_line = tk.Frame(self.page_header, bg=palette.window)
        header_line.pack(fill="x")
        title_block = tk.Frame(header_line, bg=palette.window)
        title_block.pack(side="left", fill="x", expand=True)
        widgets.label(
            title_block, self.t("settings_header_kicker").upper(), font="mono",
            color="accent", bg=palette.window,
        ).pack(anchor="w")
        self.page_title = widgets.label(title_block, "", font="display", bg=palette.window)
        self.page_title.pack(anchor="w", pady=(ui_theme.px(5), 0))
        autosave = tk.Frame(header_line, bg=palette.window)
        autosave.pack(side="right", anchor="n", pady=(ui_theme.px(8), 0))
        indicator = tk.Canvas(
            autosave, width=ui_theme.px(8), height=ui_theme.px(8), bg=palette.window, highlightthickness=0
        )
        indicator.create_oval(0, 0, ui_theme.px(7), ui_theme.px(7), fill=palette.success, outline="")
        indicator.pack(side="left", padx=(0, ui_theme.px(6)))
        widgets.label(
            autosave, self.t("settings_autosave"), font="caption", color="text_tertiary", bg=palette.window
        ).pack(side="left")
        self.page_subtitle = widgets.label(
            self.page_header, "", font="body", color="text_secondary", bg=palette.window, wrap=True
        )
        self.page_subtitle.pack(anchor="w", fill="x", pady=(ui_theme.px(10), 0))

        self.scroll = widgets.ScrollArea(body, bg=palette.window)
        self.scroll.pack(fill="both", expand=True, padx=(ui_theme.px(38), ui_theme.px(22)), pady=(ui_theme.px(12), ui_theme.px(22)))
        self.body = self.scroll.body

    def _clear_body(self) -> None:
        for child in list(self.body.winfo_children()):
            child.destroy()
        self.body.configure(bg=ui_theme.color("window"))

    # --- navigation

    def show_page(self, page: str) -> None:
        if page not in NAV_ITEMS:
            page = "general"
        self.page = page
        for key, item in self.nav.items():
            item.set_selected(key == page)
        self._refreshers.clear()
        self._clear_body()
        builder = getattr(self, f"_page_{page}")
        self.page_title.configure(text=self.t(f"nav_{page}"))
        self.page_subtitle.configure(text=self.t(f"nav_{page}_hint"))
        builder(self.body)
        self.scroll.scroll_to_top()
        self.refresh()

    def _restyle_all(self) -> None:
        current = self.page
        for child in list(self.top.winfo_children()):
            child.destroy()
        self._build()
        self.show_page(current)

    # --- small builders

    def _card(self, parent: tk.Misc, title: str = "", description: str = "") -> widgets.RoundedPlate:
        palette = ui_theme.palette
        plate = widgets.RoundedPlate(parent, padding=20, bg=palette.window)
        plate.pack(fill="x", pady=(0, ui_theme.px(16)))
        if title:
            plate.add(widgets.label(plate, title, font="h2", bg=plate.surface()))
        if description:
            plate.add(widgets.caption(plate, description, bg=plate.surface()))
        return plate

    def _gap(self, plate: widgets.RoundedPlate, height: int = 10) -> None:
        spacer = tk.Frame(plate, bg=plate.surface(), height=ui_theme.px(height))
        plate.add(spacer, gap=0)

    def _switch(
        self,
        plate: widgets.RoundedPlate,
        text: str,
        variable: tk.BooleanVar,
        command: Callable[[], None],
        description: str = "",
    ) -> widgets.Switch:
        control = widgets.Switch(plate, variable, command=command, text=text, description=description, bg=plate.surface())
        plate.add(control)
        return control

    def _row(self, plate: widgets.RoundedPlate, specs: list[tuple[str, object, str]]) -> tk.Frame:
        """Кнопки в строку. Кнопки создаются с родителем-строкой, иначе pack
        кладёт их поверх карточки, а строка остаётся высотой в пиксель."""
        frame = tk.Frame(plate, bg=plate.surface())
        for index, (label, callback, kind) in enumerate(specs):
            widget = widgets.Button(frame, label, callback, kind=kind, bg=plate.surface())
            widget.pack(side="left", padx=(0 if index == 0 else ui_theme.px(8), 0))
        plate.add(frame)
        return frame

    def _select(
        self,
        plate: widgets.RoundedPlate,
        options: list[tuple[str, str]],
        value: str,
        command: Callable[[str], None],
        width: int = 260,
    ) -> widgets.Select:
        control = widgets.Select(plate, options, value, command, bg=plate.surface(), width=width)
        plate.add(control, fill=False)
        return control

    def _note(self, plate: widgets.RoundedPlate, text: str, color: str = "text_tertiary") -> tk.Label:
        note = widgets.label(plate, text, font="caption", color=color, bg=plate.surface(), wrap=True)
        plate.add(note)
        return note

    # --- pages

    def _page_general(self, parent: tk.Misc) -> None:
        d = self.d
        settings = self.app.settings

        card = self._card(parent, self.t("settings_behaviour"), self.t("settings_behaviour_hint"))
        self._gap(card, 4)
        self._switch(
            card, self.t("settings_autostart"), tk.BooleanVar(value=d.autostart_enabled()),
            self._toggle_autostart, self.t("settings_autostart_hint"),
        )
        self._switch(
            card, self.t("settings_show_on_start"), tk.BooleanVar(value=settings.show_window_on_start),
            self._toggle_show_on_start, self.t("settings_show_on_start_hint"),
        )
        self._switch(
            card, self.t("settings_history"), tk.BooleanVar(value=settings.save_sessions),
            self._toggle_history, self.t("settings_history_hint"),
        )

        card = self._card(parent, self.t("settings_default_mode"), self.t("settings_default_mode_hint"))
        shown = d.visible_modes(settings)
        self._gap(card, 2)
        self._select(
            card,
            [(mode, d.MODE_SHORT[mode]) for mode in shown],
            settings.mode,
            self._pick_mode,
            width=200,
        )
        current_mode = settings.mode if settings.mode in d.MODES else "clean"
        self._note(card, self.t(f"mode_desc_{current_mode}"))
        if len(shown) < len(d.MODES):
            self._note(card, self.t("settings_modes_hidden_hint"))

        card = self._card(parent, self.t("settings_language"), self.t("settings_language_hint"))
        self._gap(card, 2)
        card.add(widgets.label(card, self.t("settings_ui_language"), font="body", bg=card.surface()))
        self._select(
            card,
            [
                ("auto", self.t("settings_lang_auto")),
                ("ru", "Русский"),
                ("en", "English"),
            ],
            settings.ui_lang,
            self._pick_ui_language,
            width=220,
        )
        card.add(widgets.label(card, self.t("settings_dictation_language"), font="body", bg=card.surface()))
        self._select(
            card,
            [("ru", "Русский + English (GigaAM)"), ("en", "English (GigaAM)"), ("multi", "Multi (Whisper)")],
            settings.lang,
            self._pick_dictation_language,
            width=320,
        )
        self._note(card, self.t("settings_language_restart_hint"), "warning")

        card = self._card(parent, self.t("settings_setup"))
        self._row(card, [(self.t("settings_run_wizard"), self._run_wizard, "secondary")])

    def _page_microphone(self, parent: tk.Misc) -> None:
        d = self.d
        settings = self.app.settings
        devices = d.list_input_devices()

        if not devices:
            card = self._card(parent, self.t("settings_no_microphone"), self.t("settings_no_microphone_hint"))
            self._row(card, [(self.t("action_refresh"), self._restyle_all, "secondary")])
        else:
            card = self._card(parent, self.t("settings_microphone"), self.t("settings_microphone_hint"))
            options = [("", self.t("settings_mic_default"))] + [(str(index), name) for index, name in devices]
            current = "" if settings.input_device is None else str(settings.input_device)
            if current not in [value for value, _ in options]:
                current = ""
            self._select(card, options, current, self._pick_microphone, width=380)
            self._gap(card, 8)

            self._note(card, self.t("settings_mic_live_hint"))
            self.mic_meter = widgets.LevelMeter(card, height=12, width=300, bg=card.surface())
            card.add(self.mic_meter, fill=False)
            self.mic_result = widgets.label(card, "", font="caption", color="text_secondary", bg=card.surface())
            card.add(self.mic_result)
            self.mic_button = widgets.Button(
                card, self.t("settings_mic_test"), self._start_mic_test, kind="secondary", bg=card.surface()
            )
            card.add(self.mic_button, fill=False)

        card = self._card(parent, self.t("settings_mic_behaviour"))
        self._note(
            card,
            self.t("settings_mic_missing_hint"),
            "text_secondary",
        )

    def _page_ai(self, parent: tk.Misc) -> None:
        d = self.d
        settings = self.app.settings
        caps = d.detect_capabilities()

        card = self._card(parent, self.t("settings_ai_title"), self.t("settings_ai_hint"))
        self._switch(
            card, self.t("settings_ai"), tk.BooleanVar(value=settings.llm_enabled),
            self._toggle_llm, self.t("settings_ai_switch_hint"),
        )

        self._gap(card, 6)
        status_row = tk.Frame(card, bg=card.surface())
        self.ai_badge = widgets.Badge(status_row, "", tone="neutral", bg=card.surface())
        self.ai_badge.pack(side="left")
        self.ai_status = widgets.label(status_row, "", font="body", color="text_secondary", bg=card.surface())
        self.ai_status.pack(side="left", padx=(ui_theme.px(8), 0))
        card.add(status_row)

        self.ai_progress = widgets.ProgressBar(card, height=6, value=0.0, bg=card.surface())
        card.add(self.ai_progress)
        self.ai_detail = widgets.label(card, "", font="caption", color="text_tertiary", bg=card.surface(), wrap=True)
        card.add(self.ai_detail)

        self.ai_actions = tk.Frame(card, bg=card.surface())
        card.add(self.ai_actions)

        device = caps.get("gpu") or self.t("settings_no_gpu")
        if caps.get("cuda"):
            vram = self.t("settings_device", device=device, free=caps.get("vram_free_gb", 0))
        else:
            vram = self.t("settings_device_cpu")
        self._note(card, vram)

        card = self._card(parent, self.t("settings_profile"), self.t("settings_profile_hint"))
        self._seg = widgets.Segmented(
            card,
            [
                ("basic", self.t("profile_short_basic")),
                ("extended", self.t("profile_short_extended")),
                ("custom", self.t("profile_short_custom")),
            ],
            settings.profile,
            self._pick_profile,
            bg=card.surface(),
        )
        card.add(self._seg)
        self.profile_note = widgets.label(card, "", font="caption", color="text_secondary", bg=card.surface(), wrap=True)
        card.add(self.profile_note)

        card = self._card(parent, self.t("settings_memory"), self.t("settings_memory_hint"))
        self._select(
            card,
            [
                ("0", self.t("settings_autounload_never")),
                ("5", self.t("settings_autounload_min", minutes=5)),
                ("15", self.t("settings_autounload_min", minutes=15)),
                ("30", self.t("settings_autounload_min", minutes=30)),
            ],
            str(int(settings.auto_unload_minutes)),
            self._pick_autounload,
            width=180,
        )

        self._refreshers.append(self._refresh_ai)
    def _page_pasting(self, parent: tk.Misc) -> None:
        settings = self.app.settings

        card = self._card(parent, self.t("settings_paste_title"), self.t("settings_paste_hint"))
        self._seg_paste = widgets.Segmented(
            card,
            [
                ("paste", self.t("settings_paste_paste")),
                ("copy", self.t("settings_paste_copy")),
            ],
            settings.paste_mode,
            self._pick_paste_mode,
            bg=card.surface(),
        )
        card.add(self._seg_paste)
        state = self.t("settings_paste_state_on") if settings.paste_mode == "paste" else self.t("settings_paste_state_off")
        self._note(card, state, "text_secondary")

        card = self._card(parent, self.t("settings_paste_how"), self.t("settings_paste_how_hint"))
        self._note(card, self.t("settings_paste_how_target"), "text_secondary")
        self._note(card, self.t("settings_paste_how_focus"), "text_secondary")
        self._note(card, self.t("settings_paste_how_clipboard"), "text_secondary")

        card = self._card(parent, self.t("settings_paste_test"), self.t("settings_paste_test_hint"))
        self._row(card, [(self.t("settings_paste_test_button"), self._start_paste_test, "secondary")])
        self._note(card, self.t("settings_paste_test_note"), "text_tertiary")

    def _pick_paste_mode(self, value: str) -> None:
        self.app.set_paste_mode(value)
        self._restyle_all()

    def _start_paste_test(self) -> None:
        """Проверка вставки в собственном тестовом окне.

        Настоящий SendInput и настоящий буфер: если механизм сломан, это видно
        сразу, не дожидаясь первой диктовки в чужом приложении.
        """
        import winpaste

        palette = ui_theme.palette
        dialog = tk.Toplevel(self.top)
        dialog.title(self.t("settings_paste_test_title"))
        dialog.geometry(f"{ui_theme.px(560)}x{ui_theme.px(300)}")
        dialog.configure(bg=palette.window)
        holder = tk.Frame(dialog, bg=palette.window)
        holder.pack(fill="both", expand=True, padx=ui_theme.px(20), pady=ui_theme.px(18))
        widgets.label(
            holder, self.t("settings_paste_test_message"), font="body", color="text_secondary",
            bg=palette.window, wrap=True,
        ).pack(anchor="w", fill="x")
        field = tk.Text(
            holder, height=4, font=ui_theme.font("body"), bg=palette.field, fg=palette.text,
            bd=0, highlightthickness=1, highlightbackground=palette.border_strong,
            padx=ui_theme.px(8), pady=ui_theme.px(6), wrap="word",
        )
        field.pack(fill="both", expand=True, pady=(ui_theme.px(10), ui_theme.px(8)))
        result = widgets.label(holder, "", font="caption", bg=palette.window, wrap=True)
        result.pack(anchor="w", fill="x")
        buttons = tk.Frame(holder, bg=palette.window)
        buttons.pack(fill="x", pady=(ui_theme.px(8), 0))
        widgets.Button(buttons, self.t("settings_close"), dialog.destroy, kind="secondary", bg=palette.window).pack(
            side="right"
        )
        field.focus_set()

        payload = self.t("settings_paste_test_payload")

        def worker() -> None:
            snapshot = winpaste.snapshot_clipboard()
            restored = False
            try:
                winpaste.set_clipboard_text(payload)
                time.sleep(0.05)
                winpaste.send_ctrl_v()
                time.sleep(0.25)
            finally:
                restored = winpaste.restore_clipboard(snapshot)
            self._paste_test_result = (payload, restored)

        def start() -> None:
            field.delete("1.0", "end")
            field.focus_set()
            result.configure(text=self.t("settings_paste_test_wait"), fg=ui_theme.color("text_secondary"))
            thread = threading.Thread(target=worker, name="paste-test", daemon=True)
            thread.start()
            self.top.after(120, lambda: check(thread, payload, field, result))

        def check(thread, payload_text, field_widget, result_widget) -> None:
            if not field_widget.winfo_exists():
                return
            if thread.is_alive():
                self.top.after(120, lambda: check(thread, payload_text, field_widget, result_widget))
                return
            got = field_widget.get("1.0", "end-1c").strip()
            restored = getattr(self, "_paste_test_result", (payload_text, False))[1]
            if got == payload_text.strip():
                message = self.t("settings_paste_test_ok")
                if not restored:
                    message += " " + self.t("settings_paste_test_restore_failed")
                result_widget.configure(text=message, fg=ui_theme.color("success" if restored else "warning"))
            else:
                result_widget.configure(text=self.t("settings_paste_test_failed"), fg=ui_theme.color("danger"))

        self.top.after(700, start)

    def _page_modes(self, parent: tk.Misc) -> None:
        d = self.d
        settings = self.app.settings

        card = self._card(parent, self.t("settings_modes"), self.t("settings_modes_hint"))
        self.mode_vars: dict[str, tk.BooleanVar] = {}
        for mode in d.LLM_MODES:
            variable = tk.BooleanVar(value=mode in settings.visible_modes)
            self.mode_vars[mode] = variable
            self._switch(
                card, self.t(f"mode_{mode}"), variable, self._toggle_visible_mode,
                self.t(f"mode_desc_{mode}"),
            )
        self._note(card, self.t("settings_modes_raw_note"))

        card = self._card(parent, self.t("settings_clean_options"), self.t("settings_clean_options_hint"))
        self._switch(
            card, self.t("settings_clean_glossary"), tk.BooleanVar(value=settings.clean_use_glossary),
            self._toggle_glossary, self.t("settings_clean_glossary_hint"),
        )
        self._switch(
            card, self.t("settings_corrector"), tk.BooleanVar(value=settings.corrector_enabled),
            self._toggle_corrector, self.t("settings_corrector_hint"),
        )

        if settings.lang != "ru":
            card = self._card(parent, self.t("settings_lang_note"))
            self._note(card, self.t("settings_lang_note_hint"), "warning")

        card = self._card(parent, self.t("settings_modes_legend"), self.t("settings_modes_legend_hint"))
        for mode in d.MODES:
            text = self.t(f"mode_{mode}")
            name, _, description = text.partition(" — ")
            line = tk.Frame(card, bg=card.surface())
            widgets.label(line, name, font="body_strong", bg=card.surface()).pack(side="left", anchor="n")
            widgets.label(
                line, description or "", font="caption", color="text_secondary",
                bg=card.surface(), wrap=True,
            ).pack(side="left", anchor="n", padx=(ui_theme.px(8), 0), fill="x", expand=True)
            card.add(line)

    def _page_hotkeys(self, parent: tk.Misc) -> None:
        d = self.d
        settings = self.app.settings

        card = self._card(parent, self.t("settings_hotkey"), self.t("settings_hotkey_hint"))
        self.hotkey_field = HotkeyField(
            card,
            d.format_hotkey(d.current_hotkey(settings)),
            self._capture_hotkey,
            bg=card.surface(),
            hint=self.t("settings_hotkey_press"),
        )
        card.add(self.hotkey_field, fill=False)
        self.hotkey_note = widgets.label(card, "", font="caption", color="text_secondary", bg=card.surface(), wrap=True)
        card.add(self.hotkey_note)
        self._row(card, [
            (self.t("settings_hotkey_reset"), self._reset_hotkey, "ghost"),
            (self.t("settings_hotkey_test"), self._test_hotkey, "secondary"),
        ])
        self._note(card, self.t("settings_hotkey_conflict_hint"))

    def _page_appearance(self, parent: tk.Misc) -> None:
        settings = self.app.settings

        card = self._card(parent, self.t("settings_theme"), self.t("settings_theme_hint"))
        self._seg_theme = widgets.Segmented(
            card,
            [
                ("system", self.t("settings_theme_system")),
                ("light", self.t("settings_theme_light")),
                ("dark", self.t("settings_theme_dark")),
            ],
            settings.theme,
            self._pick_theme,
            bg=card.surface(),
        )
        card.add(self._seg_theme)

        card = self._card(parent, self.t("settings_scale"), self.t("settings_scale_hint"))
        self._seg_scale = widgets.Segmented(
            card,
            [("0.9", "90%"), ("1.0", "100%"), ("1.1", "110%"), ("1.25", "125%"), ("1.5", "150%")],
            self._scale_value(settings.ui_scale),
            self._pick_scale,
            bg=card.surface(),
        )
        card.add(self._seg_scale)
        self._note(card, self.t("settings_scale_note"))

        card = self._card(parent, self.t("settings_motion"), self.t("settings_motion_hint"))
        self._select(
            card,
            [
                ("auto", self.t("settings_motion_auto")),
                ("on", self.t("settings_motion_on")),
                ("off", self.t("settings_motion_off")),
            ],
            settings.animations,
            self._pick_motion,
            width=240,
        )

    def _page_advanced(self, parent: tk.Misc) -> None:
        d = self.d
        settings = self.app.settings

        card = self._card(parent, self.t("settings_diagnostics"), self.t("settings_diagnostics_hint"))
        self._row(card, [
            (self.t("settings_diag_save"), self._save_diagnostics, "secondary"),
            (self.t("settings_diag_copy"), self._copy_diagnostics, "ghost"),
            (self.t("settings_open_logs"), self._open_logs, "ghost"),
        ])
        paths = tk.Frame(card, bg=card.surface())
        for label, path in (
            (self.t("settings_path_settings"), d.USER_SETTINGS_FILE),
            (self.t("settings_path_logs"), d.LOG_DIR),
            (self.t("settings_path_models"), d.MODEL_CACHE),
        ):
            line = tk.Frame(paths, bg=card.surface())
            widgets.label(line, label, font="caption", color="text_tertiary", bg=card.surface()).pack(side="left")
            widgets.label(line, str(path), font="mono", color="text_secondary", bg=card.surface()).pack(
                side="left", padx=(ui_theme.px(8), 0)
            )
            line.pack(anchor="w", pady=1)
        card.add(paths)

        card = self._card(parent, self.t("settings_about"), self.t("settings_about_hint"))
        version_row = tk.Frame(card, bg=card.surface())
        widgets.Badge(version_row, f"v{d.APP_VERSION}", tone="accent", bg=card.surface()).pack(side="left")
        widgets.label(
            version_row, self.t("settings_about_version", version=d.APP_VERSION), font="body",
            color="text_secondary", bg=card.surface(),
        ).pack(side="left", padx=(ui_theme.px(8), 0))
        card.add(version_row)
        self._row(card, [
            (self.t("settings_open_releases"), lambda: self._open_url(d.PRODUCT_URL + "/releases"), "ghost"),
            (self.t("settings_open_readme"), lambda: self._open_url(d.PRODUCT_URL + "#readme"), "ghost"),
        ])

        card = self._card(parent, self.t("settings_reset"), self.t("settings_reset_hint"))
        self._row(card, [
            (self.t("settings_reset_button"), self._reset_settings, "danger"),
            (self.t("settings_remove_model"), self._remove_editor, "danger"),
        ])
        self._note(card, self.t("settings_reset_note"))

    # --- live refresh

    def refresh(self) -> None:
        for refresher in self._refreshers:
            try:
                refresher()
            except tk.TclError:
                return

    def _refresh_ai(self) -> None:
        d = self.d
        if not hasattr(self, "ai_badge") or not self.ai_badge.winfo_exists():
            return
        settings = self.app.settings
        state, error = self.app.engine.editor_status()
        if not d.editor_available():
            state = "missing"
        size = d.editor_disk_size()
        labels = {
            "missing": (self.t("settings_model_missing"), "neutral"),
            "unloaded": (self.t("settings_model_unloaded"), "accent"),
            "loading": (self.t("settings_model_loading"), "warning"),
            "ready": (self.t("settings_model_ready"), "success"),
            "error": (self.t("settings_model_error", error=(error or "?")[:80]), "danger"),
        }
        text, tone = labels.get(state, labels["missing"])
        self.ai_badge.set_text(text, tone)
        if state in ("missing", "unloaded"):
            self.ai_status.configure(text=f"{size:.1f} GB")
        else:
            self.ai_status.configure(text="")

        downloading = self.app._downloading
        percent = self.app._download_percent
        if downloading:
            self.ai_progress.set_value(max(0.01, percent / 100))
        elif state == "loading":
            self.ai_progress.set_value(None)
        else:
            self.ai_progress.set_value(0.0)

        detail = []
        if state == "ready":
            detail.append(self.t("settings_model_loaded_hint"))
        elif state == "missing":
            detail.append(self.t("settings_model_missing_hint"))
        if not settings.llm_enabled:
            detail.append(self.t("settings_model_disabled_hint"))
        if d.editor_available():
            detail.append({
                "trusted": self.t("settings_model_verified_sha"),
                "local": self.t("settings_model_verified_local"),
            }.get(d.editor_verification(), self.t("settings_model_verified_size")))
        self.ai_detail.configure(text=" ".join(detail))

        for child in list(self.ai_actions.winfo_children()):
            child.destroy()
        surface = ui_theme.color("surface")
        buttons = []
        if downloading:
            buttons.append(
                widgets.Button(
                    self.ai_actions, self.t("settings_cancel_download"), self._cancel_download,
                    kind="secondary", bg=surface,
                )
            )
        else:
            if state in ("missing", "error"):
                buttons.append(
                    widgets.Button(
                        self.ai_actions, self.t("settings_download"), self._download_editor,
                        kind="primary", bg=surface, icon="download",
                    )
                )
            if state in ("unloaded", "error"):
                buttons.append(
                    widgets.Button(
                        self.ai_actions, self.t("settings_load"), self._load_editor,
                        kind="secondary", bg=surface,
                    )
                )
            if state == "ready":
                buttons.append(
                    widgets.Button(
                        self.ai_actions, self.t("settings_unload"), self._unload_editor,
                        kind="secondary", bg=surface,
                    )
                )
            if d.editor_available() and d.editor_verification() != "trusted":
                buttons.append(
                    widgets.Button(
                        self.ai_actions, self.t("settings_model_verify_action"), self._verify_model,
                        kind="ghost", bg=surface,
                    )
                )
        for button in buttons:
            button.pack(side="left", padx=(0, ui_theme.px(8)))

        profile = settings.profile
        note = {
            "basic": self.t("profile_basic"),
            "extended": self.t("profile_extended"),
            "custom": self.t("profile_custom_hint"),
        }.get(profile, "")
        self.profile_note.configure(text=note)

    # --- general actions

    def _toggle_autostart(self) -> None:
        settings = self.app.settings
        wanted = not self.d.autostart_enabled()
        if wanted and not self.d.set_autostart(True):
            messagebox.showerror(
                self.t("app"), self.t("settings_autostart_failed"), parent=self.top
            )
            self._restyle_all()
            return
        if not wanted:
            self.d.set_autostart(False)
        settings.launch_at_startup = wanted
        self.d.remember_mode(settings)
        self._restyle_all()

    def _toggle_show_on_start(self) -> None:
        settings = self.app.settings
        settings.show_window_on_start = not settings.show_window_on_start
        self.d.remember_mode(settings)

    def _toggle_history(self) -> None:
        settings = self.app.settings
        settings.save_sessions = not settings.save_sessions
        self.d.remember_mode(settings)

    def _pick_mode(self, value: str) -> None:
        self.app.set_mode(value)
        self.d.remember_mode(self.app.settings)

    def _pick_ui_language(self, value: str) -> None:
        settings = self.app.settings
        settings.ui_lang = value
        self.d.remember_mode(settings)
        self.d.apply_ui_language(settings)
        self.app.rebuild_tray()
        self.app.refresh_mode_label()
        self._restyle_all()

    def _pick_dictation_language(self, value: str) -> None:
        settings = self.app.settings
        settings.lang = value
        self.d.remember_mode(settings)
        self._restyle_all()

    def _run_wizard(self) -> None:
        self.close()
        self.app.open_wizard()

    # --- microphone actions

    def _pick_microphone(self, value: str) -> None:
        if value == "":
            self.app.settings.input_device = None
            self.app.settings.input_device_name = ""
            values = self.d.load_user_settings()
            values.pop("input_device", None)
            values.pop("input_device_name", None)
            self.d.save_user_settings(values)
            self.app.notify(self.t("settings_mic_system"))
            return
        self.d.pick_device(self.app, int(value))

    def _start_mic_test(self) -> None:
        import dictation as d

        if self._mic_running:
            return
        self._mic_running = True
        self.mic_button.set_enabled(False)
        self.mic_button.set_text(self.t("settings_mic_testing"))
        self.mic_result.configure(text=self.t("settings_mic_testing_hint"), fg=ui_theme.color("text_secondary"))
        self.mic_meter.reset()
        collected: list[float] = []
        errors: list[str] = []
        device = self.app.settings.input_device

        def work() -> None:
            import sounddevice as sd

            try:
                info = sd.query_devices(device) if device is not None else sd.query_devices(kind="input")
                rate = int(info.get("default_samplerate") or 16000)
                block = 1024
                with sd.InputStream(device=device, channels=1, samplerate=rate, dtype="float32") as stream:
                    for _ in range(max(4, int(rate * 1.4 / block))):
                        data, _overflow = stream.read(block)
                        collected.append(float(abs(data).mean()))
            except Exception as exc:  # noqa: BLE001
                errors.append(str(exc))

        thread = threading.Thread(target=work, name="mic-test", daemon=True)
        thread.start()

        def poll() -> None:
            if not self.mic_result.winfo_exists():
                return
            peak = max(collected, default=0.0)
            # Тихая комната около 0.002, речь 0.02-0.15: множитель подобран так,
            # чтобы индикатор заполнялся на обычной громкости.
            self.mic_meter.set_level(min(1.0, peak * 8))
            if thread.is_alive():
                self.top.after(70, poll)
                return
            if errors:
                self._finish_mic_test(False, errors[0])
            else:
                self._finish_mic_test(max(collected, default=0.0) > 0.01, "")

        self.top.after(70, poll)

    def _finish_mic_test(self, heard: bool, error: str) -> None:
        self._mic_running = False
        if not self.mic_button.winfo_exists():
            return
        self.mic_button.set_enabled(True)
        self.mic_button.set_text(self.t("settings_mic_test"))
        if error:
            self.mic_result.configure(text=self.t("settings_mic_test_error", error=error[:120]))
        elif heard:
            self.mic_result.configure(text=self.t("settings_mic_test_heard"), fg=ui_theme.color("success"))
        else:
            self.mic_result.configure(text=self.t("settings_mic_test_silent"), fg=ui_theme.color("warning"))

    # --- ai actions

    def _toggle_llm(self) -> None:
        self.app.settings.profile = "custom"
        self.app.toggle_llm()
        self.d.remember_mode(self.app.settings)
        self.refresh()

    def _pick_profile(self, value: str) -> None:
        settings = self.app.settings
        if value == "custom":
            settings.profile = "custom"
        else:
            self.d.apply_profile(settings, value)
        self.app.apply_settings()
        self.d.remember_mode(settings)
        self._restyle_all()

    def _pick_autounload(self, value: str) -> None:
        self.app.settings.auto_unload_minutes = int(value)
        self.d.remember_mode(self.app.settings)

    def _download_editor(self) -> None:
        self.app.start_editor_download()
        self.refresh()

    def _cancel_download(self) -> None:
        self.app.cancel_editor_download()
        self.refresh()

    def _load_editor(self) -> None:
        def work() -> None:
            self.app.engine.ensure_editor(force=True)
            self.app.events.put(self.d.Event("editor_progress", "", {"percent": 0}))

        threading.Thread(target=work, name="editor-load", daemon=True).start()

    def _unload_editor(self) -> None:
        self.app.unload_editor_action()
        self.refresh()

    def _verify_model(self) -> None:
        """Пересчёт контрольных сумм: долго, поэтому в фоне."""
        self.ai_detail.configure(text=self.t("settings_model_verifying"))

        def work() -> None:
            try:
                result = self.d.verify_editor_files(write=True)
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "verified": False, "problems": [str(exc)]}
            self.app.events.put(self.d.Event("editor_verified", "", result))

        threading.Thread(target=work, name="model-verify", daemon=True).start()

    # --- modes actions

    def _toggle_visible_mode(self) -> None:
        settings = self.app.settings
        picked = [mode for mode, variable in self.mode_vars.items() if variable.get()]
        settings.visible_modes = tuple(
            mode for mode in self.d.MODES if mode in ("raw", "clean") or mode in picked
        )
        settings.profile = "custom"
        self.app.apply_settings()
        self.d.remember_mode(settings)

    def _toggle_glossary(self) -> None:
        settings = self.app.settings
        settings.clean_use_glossary = not settings.clean_use_glossary
        self.d.remember_mode(settings)

    def _toggle_corrector(self) -> None:
        settings = self.app.settings
        enabled = not settings.corrector_enabled
        settings.corrector_enabled = enabled
        self.d.remember_mode(settings)
        # Загружать SAGE прямо сейчас незачем: движок сделает это перед первой
        # диктовкой, а выключение освобождает память сразу.
        self.app.engine.set_corrector_enabled(enabled)

    # --- hotkey actions

    def _capture_hotkey(self, spec) -> None:
        d = self.d
        if spec is None:
            self.hotkey_field.set_value(self.t("settings_hotkey_invalid"), self.t("hotkey_invalid"), "danger")
            return
        problem = d.hotkey_problem(spec)
        label = d.format_hotkey(spec)
        if problem:
            self.hotkey_field.set_value(label, problem, "danger")
            return
        settings = self.app.settings
        if d.change_hotkey(settings, spec):
            self.hotkey_field.set_value(label)
            self.hotkey_note.configure(text=self.t("settings_hotkey_applied", combo=label))
            self.app.restart_hotkey()
            self.app.refresh_mode_label()
        else:
            self.hotkey_field.set_value(label, self.t("hotkey_invalid"), "danger")

    def _reset_hotkey(self) -> None:
        d = self.d
        spec = d.parse_hotkey(d.DEFAULT_HOTKEY)
        if spec is not None:
            self._capture_hotkey(spec)

    def _test_hotkey(self) -> None:
        """Показать окно и подсказать, что делать: комбинация работает глобально."""
        self.app.show()
        self.app.notify(self.t("settings_hotkey_test_hint"))

    # --- appearance actions

    def _scale_value(self, value: float) -> str:
        return f"{float(value):.2f}".rstrip("0").rstrip(".")

    def _pick_theme(self, value: str) -> None:
        settings = self.app.settings
        settings.theme = value
        self.d.remember_mode(settings)
        ui_theme.set_mode(value)
        self.app._apply_theme()
        # Перестройку окна назначит подписка на смену темы.

    def _pick_scale(self, value: str) -> None:
        settings = self.app.settings
        settings.ui_scale = float(value)
        self.d.remember_mode(settings)
        self.top.minsize(ui_theme.px(760), ui_theme.px(520))
        ui_theme.set_scale(float(value))
        self.app._rebuild_for_scale()

    def _pick_motion(self, value: str) -> None:
        from .theme import system_animations_enabled

        settings = self.app.settings
        settings.animations = value
        self.d.remember_mode(settings)
        if value == "off":
            ui_theme.animations = False
        elif value == "on":
            ui_theme.animations = True
        else:
            ui_theme.animations = system_animations_enabled()

    # --- advanced actions

    def _diagnostics_text(self) -> str:
        report = self.d.collect_diagnostics(
            self.app.settings,
            self.app.engine.editor_status(),
            self.app._recent_errors,
        )
        return self.d.format_diagnostics(report)

    def _save_diagnostics(self) -> None:
        path = filedialog.asksaveasfilename(
            parent=self.top,
            title=self.t("settings_diag_save"),
            defaultextension=".txt",
            initialfile="dictation-report.txt",
            filetypes=[("Text", "*.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            from pathlib import Path

            Path(path).write_text(self._diagnostics_text(), encoding="utf-8")
            self.app.notify(self.t("settings_diag_saved", path=path), show_window=False)
        except OSError as exc:
            messagebox.showerror(self.t("app"), str(exc), parent=self.top)

    def _copy_diagnostics(self) -> None:
        text = self._diagnostics_text()
        self.top.clipboard_clear()
        self.top.clipboard_append(text)
        self.app.notify(self.t("settings_diag_copied"), show_window=False)

    def _open_logs(self) -> None:
        import os
        import subprocess

        path = self.d.LOG_DIR
        path.mkdir(parents=True, exist_ok=True)
        subprocess.Popen(["explorer", str(path)])

    def _open_url(self, url: str) -> None:
        import webbrowser

        webbrowser.open(url)

    def _reset_settings(self) -> None:
        if not messagebox.askyesno(
            self.t("settings_reset"),
            self.t("settings_reset_confirm"),
            parent=self.top,
        ):
            return
        try:
            self.d.USER_SETTINGS_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        self.d.remember_mode(self.app.settings)
        self.app.notify(self.t("settings_reset_done"), show_window=False)
        self._restyle_all()

    def _remove_editor(self) -> None:
        if not messagebox.askyesno(
            self.t("settings_remove_model"),
            self.t("settings_remove_model_confirm"),
            parent=self.top,
        ):
            return
        import shutil

        removed = False
        for path in (self.d.EDITOR_DIR, *self.d.EDITOR_ALT_DIRS):
            if path.exists():
                try:
                    shutil.rmtree(path)
                    removed = True
                except OSError as exc:
                    messagebox.showerror(self.t("app"), str(exc), parent=self.top)
        if removed:
            self.app.engine.unload_editor(force=True)
            self.app.settings.llm_enabled = False
            if self.app.settings.mode in self.d.LLM_MODES:
                self.app.settings.mode = "clean"
            self.app.apply_settings()
            self.d.remember_mode(self.app.settings)
            self.app.notify(self.t("settings_remove_model_done"), show_window=False)
            self._restyle_all()

    # --- lifecycle

    def close(self) -> None:
        self.app._settings_window = None
        try:
            self.top.destroy()
        except tk.TclError:
            pass


__all__ = ["SettingsWindow", "NavItem", "HotkeyField"]
