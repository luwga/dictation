"""First run setup wizard.

Six steps, each skippable except the profile choice, and nothing is downloaded
without an explicit click. The wizard reads the machine (VRAM, RAM, disk, CUDA,
microphones) and recommends a configuration, but never blocks the extended one:
it warns instead of forbidding, because the numbers are what matter, not the
card's name.

Progress and state live in ``dictation``; this module only draws and collects
choices.
"""

from __future__ import annotations

import threading
import tkinter as tk
from typing import Callable

from . import icons, widgets
from .theme import rounded_points, theme as ui_theme

STEPS = ("welcome", "hardware", "profile", "microphone", "pasting", "install", "finish")


class SetupWizard:
    """Modal-looking setup window. Not truly modal: the app stays responsive."""

    def __init__(self, app, on_finish: Callable[[], None] | None = None) -> None:
        import dictation as d

        self.d = d
        self.t = d.t
        self.app = app
        self.on_finish = on_finish
        self.step = 0
        self.finished = False
        self._poll_job: str | None = None
        self._hardware: dict | None = None
        self._hardware_thread: threading.Thread | None = None
        self._profile = app.settings.profile if app.settings.profile in d.PROFILES else "basic"
        self._mic_device = app.settings.input_device
        self._mic_result: str | None = None
        self._paste_mode = app.settings.paste_mode if app.settings.paste_mode_asked else "paste"
        self._downloading = False
        self._last_signature = None

        self.top = tk.Toplevel(app.root)
        self.top.title(f"{self.t('app')}  ·  {self.t('wizard_title')}")
        self.top.minsize(ui_theme.px(820), ui_theme.px(580))
        self.top.geometry(f"{ui_theme.px(940)}x{ui_theme.px(690)}")
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self.top._dictation_app = app
        self.top.bind("<Escape>", lambda _event: self.close())
        self._set_icon()
        self._build()
        self.render()
        self._schedule_poll()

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
        self.outer = tk.Frame(self.top, bg=palette.window)
        self.outer.pack(fill="both", expand=True)

        rail = tk.Frame(self.outer, bg=palette.surface, width=ui_theme.px(256))
        rail.pack(side="left", fill="y")
        rail.pack_propagate(False)
        tk.Frame(self.outer, bg=palette.border, width=1).pack(side="left", fill="y")

        brand = tk.Frame(rail, bg=palette.surface)
        brand.pack(fill="x", padx=ui_theme.px(20), pady=(ui_theme.px(24), ui_theme.px(22)))
        icon_canvas = widgets.brand_mark(brand, size=38, bg=palette.surface)
        icon_canvas.pack(side="left")
        name = tk.Frame(brand, bg=palette.surface)
        name.pack(side="left", padx=(ui_theme.px(11), 0))
        widgets.label(name, self.t("app"), font="wordmark", bg=palette.surface).pack(anchor="w")
        widgets.label(
            name, self.t("brand_tagline"), font="caption", color="text_tertiary", bg=palette.surface
        ).pack(anchor="w")

        self.step_items: list[tk.Canvas] = []
        holder = tk.Frame(rail, bg=palette.surface)
        holder.pack(fill="both", expand=True, padx=ui_theme.px(12))
        for index in range(len(STEPS)):
            item = tk.Canvas(holder, height=ui_theme.px(38), bg=palette.surface, highlightthickness=0)
            item.pack(fill="x", pady=ui_theme.px(1))
            item.bind("<Button-1>", lambda _event, i=index: self.go(i) if i <= self.step else None)
            self.step_items.append(item)
        widgets.label(
            rail, f"v{self.d.APP_VERSION}", font="mono", color="text_tertiary", bg=palette.surface
        ).pack(anchor="w", side="bottom", padx=ui_theme.px(24), pady=ui_theme.px(18))

        self.footer = tk.Frame(self.outer, bg=palette.window)
        self.footer.pack(side="right", fill="both", expand=True)
        self.actions = tk.Frame(self.footer, bg=palette.window)
        # The action row is packed before the content and pinned to the bottom,
        # so a long step can never push the Next button out of the window.
        self.actions.pack(side="bottom", fill="x", padx=ui_theme.px(38), pady=(ui_theme.px(12), ui_theme.px(22)))
        self.content = tk.Frame(self.footer, bg=palette.window)
        self.content.pack(fill="both", expand=True, padx=ui_theme.px(38), pady=(ui_theme.px(28), 0))

    def _clear(self, frame: tk.Frame) -> None:
        for child in list(frame.winfo_children()):
            child.destroy()

    # --- navigation

    def go(self, index: int) -> None:
        self.step = max(0, min(len(STEPS) - 1, index))
        self.render()

    def back(self) -> None:
        if self.step > 0:
            self.go(self.step - 1)

    def next(self) -> None:
        if self.step >= len(STEPS) - 1:
            self.finish()
            return
        self._commit_step()
        self.go(self.step + 1)

    def _commit_step(self) -> None:
        """Сохранить выбор текущего шага до перехода дальше."""
        d = self.d
        settings = self.app.settings
        if STEPS[self.step] == "profile":
            if self._profile == "custom":
                settings.profile = "custom"
            else:
                d.apply_profile(settings, self._profile)
            d.remember_mode(settings)
        if STEPS[self.step] == "pasting":
            self.app.set_paste_mode(self._paste_mode)
        if STEPS[self.step] == "microphone" and self._mic_device != settings.input_device:
            if self._mic_device is None:
                settings.input_device = None
                settings.input_device_name = ""
            else:
                d.remember_device(settings, self._mic_device)

    # --- rendering

    def render(self) -> None:
        self._draw_steps()
        self._clear(self.content)
        self._clear(self.actions)
        builder = getattr(self, f"_step_{STEPS[self.step]}")
        builder(self.content)
        self._draw_actions()

    def _draw_steps(self) -> None:
        palette = ui_theme.palette
        for index, item in enumerate(self.step_items):
            item.delete("all")
            width = item.winfo_width() or ui_theme.px(210)
            height = ui_theme.px(38)
            active = index == self.step
            done = index < self.step
            if active:
                item.create_polygon(
                    rounded_points(0, 1, width - ui_theme.px(2), height - 1, ui_theme.px(7)),
                    fill=palette.surface_alt, outline="",
                )
                item.create_rectangle(
                    0, ui_theme.px(8), ui_theme.px(3), height - ui_theme.px(8),
                    fill=palette.accent, outline="",
                )
            circle = ui_theme.px(18)
            cx = ui_theme.px(12) + circle / 2
            cy = height / 2
            if done:
                item.create_oval(cx - circle / 2, cy - circle / 2, cx + circle / 2, cy + circle / 2, fill=palette.accent, outline="")
                icons.draw(item, "check", cx, cy, size=ui_theme.px(10), color=palette.on_accent, width=2)
            elif active:
                item.create_oval(cx - circle / 2, cy - circle / 2, cx + circle / 2, cy + circle / 2, fill=palette.accent, outline="")
                item.create_text(cx, cy, text=str(index + 1), fill=palette.on_accent, font=ui_theme.font("caption"))
            else:
                item.create_oval(cx - circle / 2, cy - circle / 2, cx + circle / 2, cy + circle / 2, fill="", outline=palette.border_strong)
                item.create_text(cx, cy, text=str(index + 1), fill=palette.text_tertiary, font=ui_theme.font("caption"))
            item.create_text(
                ui_theme.px(12) + circle + ui_theme.px(9), cy,
                text=self.t(f"wizard_step_{STEPS[index]}"), anchor="w",
                fill=palette.text if active else (palette.text_secondary if done else palette.text_tertiary),
                font=ui_theme.font("body_strong" if active else "body"),
            )

    def _draw_actions(self) -> None:
        palette = ui_theme.palette
        last = self.step == len(STEPS) - 1
        self.back_button = widgets.Button(
            self.actions, self.t("wizard_back"), self.back, kind="ghost", bg=palette.window
        )
        self.back_button.pack(side="left")
        if self.step > 0:
            self.back_button.set_enabled(True)
        else:
            self.back_button.set_enabled(False)
        self.next_button = widgets.Button(
            self.actions,
            self.t("wizard_finish") if last else self.t("wizard_next"),
            self.finish if last else self.next,
            kind="primary",
            bg=palette.window,
        )
        self.next_button.pack(side="right")
        if self.step < len(STEPS) - 1:
            self.skip_button = widgets.Button(
                self.actions, self.t("wizard_skip"), self.close, kind="ghost", bg=palette.window
            )
            self.skip_button.pack(side="right", padx=(0, ui_theme.px(8)))

    def _title(self, parent: tk.Frame, title: str, subtitle: str = "") -> None:
        widgets.label(
            parent, f"{self.step + 1:02d} / {len(STEPS):02d}", font="mono",
            color="accent", bg=ui_theme.color("window"),
        ).pack(anchor="w", pady=(0, ui_theme.px(7)))
        widgets.label(parent, title, font="display", bg=ui_theme.color("window")).pack(anchor="w")
        if subtitle:
            widgets.label(
                parent, subtitle, font="body", color="text_secondary",
                bg=ui_theme.color("window"), wrap=True,
            ).pack(anchor="w", fill="x", pady=(ui_theme.px(6), 0))

    def _card(self, parent: tk.Frame) -> widgets.RoundedPlate:
        plate = widgets.RoundedPlate(parent, padding=20, bg=ui_theme.color("window"))
        plate.pack(fill="x", pady=(ui_theme.px(18), 0))
        return plate

    def _status_row(self, plate: widgets.RoundedPlate, label: str, value: str, tone: str) -> None:
        line = tk.Frame(plate, bg=plate.surface())
        widgets.label(line, label, font="body", color="text_secondary", bg=plate.surface()).pack(side="left")
        badge = widgets.Badge(line, value, tone=tone, bg=plate.surface())
        badge.pack(side="right")
        plate.add(line)

    # --- step 1: welcome

    def _step_welcome(self, parent: tk.Frame) -> None:
        self._title(parent, self.t("wizard_welcome_title"), self.t("wizard_welcome_subtitle"))
        plate = self._card(parent)
        lines = (
            self.t("wizard_welcome_body"),
            self.t("wizard_welcome_local"),
            self.t("wizard_welcome_hotkey", combo=self.d.format_hotkey(self.d.current_hotkey(self.app.settings))),
        )
        for text in lines:
            plate.add(
                widgets.label(plate, text, font="body", bg=plate.surface(), wrap=True),
                gap=ui_theme.px(9),
            )

    # --- step 2: hardware

    def _step_hardware(self, parent: tk.Frame) -> None:
        palette = ui_theme.palette
        self._title(parent, self.t("wizard_hardware_title"), self.t("wizard_hardware_subtitle"))
        plate = self._card(parent)
        if self._hardware is None:
            plate.add(widgets.label(
                plate, self.t("wizard_checking"), font="body",
                color="text_secondary", bg=plate.surface(),
            ))
            self.hardware_progress = widgets.ProgressBar(plate, height=6, value=None, bg=plate.surface())
            plate.add(self.hardware_progress)
            if self._hardware_thread is None:
                self._hardware_thread = threading.Thread(target=self._detect, name="wizard-detect", daemon=True)
                self._hardware_thread.start()
            return
        data = self._hardware
        caps = data["caps"]
        if caps.get("cuda"):
            self._status_row(
                plate, self.t("wizard_gpu"),
                caps.get("gpu") or "GPU",
                "success",
            )
            self._status_row(
                plate, self.t("wizard_vram"),
                self.t("wizard_vram_value", free=caps.get("vram_free_gb", 0), total=caps.get("vram_total_gb", 0)),
                "success" if caps.get("vram_free_gb", 0) >= 6 else "warning",
            )
        else:
            self._status_row(plate, self.t("wizard_gpu"), self.t("wizard_no_cuda"), "warning")
        self._status_row(
            plate, self.t("wizard_ram"),
            self.t("wizard_gb", value=caps.get("ram_gb", 0)),
            "success" if caps.get("ram_gb", 0) >= 12 else "warning",
        )
        self._status_row(
            plate, self.t("wizard_disk"),
            self.t("wizard_gb", value=data["disk_gb"]),
            "success" if data["disk_gb"] >= 6 else "warning",
        )
        self._status_row(
            plate, self.t("wizard_mics"),
            self.t("wizard_mic_count", count=data["mics"]),
            "success" if data["mics"] else "danger",
        )
        self._status_row(
            plate, self.t("wizard_editor_model"),
            self.t("wizard_installed_gb", size=data["editor_gb"]) if data["editor_gb"] else self.t("wizard_not_installed"),
            "success" if data["editor_gb"] else "neutral",
        )
        note = self.t("wizard_hardware_note")
        plate.add(
            widgets.label(plate, note, font="caption", color="text_secondary", bg=plate.surface(), wrap=True),
            gap=ui_theme.px(14),
        )
        self.hardware_summary = self.t(
            f"prof_reason_{data['suggestion_reason']}"
        )
        widgets.label(
            parent,
            self.t("wizard_recommendation", reason=self.hardware_summary),
            font="body", color="text_secondary", bg=palette.window, wrap=True,
        ).pack(anchor="w", fill="x", pady=(ui_theme.px(14), 0))

    def _detect(self) -> None:
        import dictation as d

        try:
            caps = d.detect_capabilities()
            profile, reason = d.suggest_profile(caps)
            self._suggested = profile
            self._hardware = {
                "caps": caps,
                "disk_gb": d.free_disk_gb(),
                "mics": len(d.input_devices()),
                "editor_gb": d.editor_disk_size(),
                "suggestion": profile,
                "suggestion_reason": reason,
            }
        except Exception as exc:  # noqa: BLE001
            # Проверка не должна оставлять шаг в вечном «проверяю».
            self._hardware = {
                "caps": {},
                "disk_gb": d.free_disk_gb(),
                "mics": 0,
                "editor_gb": 0.0,
                "suggestion": "basic",
                "suggestion_reason": "videocard-missing",
                "error": str(exc),
            }
            self._suggested = "basic"

    # --- step 3: profile

    def _step_profile(self, parent: tk.Frame) -> None:
        palette = ui_theme.palette
        self._title(parent, self.t("wizard_profile_title"), self.t("wizard_profile_subtitle"))
        suggested = getattr(self, "_suggested", "") or ""
        cards = {
            "basic": (self.t("profile_short_basic"), self.t("wizard_profile_basic_body")),
            "extended": (self.t("profile_short_extended"), self.t("wizard_profile_extended_body")),
            "custom": (self.t("profile_short_custom"), self.t("wizard_profile_custom_body")),
        }
        for key, (title, description) in cards.items():
            badge = self.t("wizard_recommended") if key == suggested else ""
            card = widgets.RadioCard(
                parent, title, description, badge=badge,
                selected=self._profile == key,
                command=lambda k=key: self._pick_profile(k),
                bg=palette.window,
            )
            card.pack(fill="x", pady=(ui_theme.px(12) if key == "basic" else 0, ui_theme.px(8)))
        self.profile_hint = widgets.label(
            parent, self._profile_hint(), font="caption", color="text_secondary",
            bg=palette.window, wrap=True,
        )
        self.profile_hint.pack(anchor="w", fill="x", pady=(ui_theme.px(14), 0))

    def _profile_hint(self) -> str:
        if self._profile == "extended":
            return self.t("wizard_profile_hint_extended")
        if self._profile == "custom":
            return self.t("wizard_profile_hint_custom")
        return self.t("wizard_profile_hint_basic")

    def _pick_profile(self, key: str) -> None:
        self._profile = key
        self.render()

    # --- step 4: microphone

    def _step_microphone(self, parent: tk.Frame) -> None:
        import dictation as d

        device_list = d.list_input_devices()
        self._title(parent, self.t("wizard_mic_title"), self.t("wizard_mic_subtitle"))
        plate = self._card(parent)
        if not device_list:
            plate.add(widgets.label(
                plate, self.t("wizard_mic_none"), font="body", color="danger", bg=plate.surface(), wrap=True
            ))
            plate.add(widgets.label(
                plate, self.t("wizard_mic_none_hint"), font="caption", color="text_secondary",
                bg=plate.surface(), wrap=True,
            ))
            return
        options = [("", self.t("settings_mic_default"))] + [(str(index), name) for index, name in device_list]
        current = "" if self._mic_device is None else str(self._mic_device)
        if current not in [value for value, _ in options]:
            current = ""
        self.mic_select = widgets.Select(
            plate, options, current, self._pick_mic, bg=plate.surface(), width=420
        )
        plate.add(self.mic_select, fill=False)
        self.mic_meter = widgets.LevelMeter(plate, height=12, bg=plate.surface())
        plate.add(self.mic_meter)
        self.mic_status = widgets.label(
            plate, self._mic_result or self.t("wizard_mic_hint"), font="caption",
            color="text_secondary", bg=plate.surface(), wrap=True,
        )
        plate.add(self.mic_status)
        self.mic_button = widgets.Button(
            plate, self.t("settings_mic_test"), self._test_mic, kind="secondary", bg=plate.surface()
        )
        plate.add(self.mic_button, fill=False)

    def _pick_mic(self, value: str) -> None:
        self._mic_device = None if value == "" else int(value)
        self._mic_result = None

    def _test_mic(self) -> None:
        if getattr(self, "_mic_busy", False):
            return
        self._mic_busy = True
        self.mic_button.set_enabled(False)
        self.mic_button.set_text(self.t("settings_mic_testing"))
        self.mic_status.configure(text=self.t("wizard_mic_listen"), fg=ui_theme.color("text_secondary"))
        collected: list[float] = []
        errors: list[str] = []
        device = self._mic_device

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

        thread = threading.Thread(target=work, name="wizard-mic", daemon=True)
        self._mic_thread = thread
        thread.start()

        def poll() -> None:
            if not self.top.winfo_exists() or not self.mic_status.winfo_exists():
                return
            self.mic_meter.set_level(min(1.0, max(collected, default=0.0) * 8))
            if thread.is_alive():
                self.top.after(70, poll)
                return
            self._mic_busy = False
            self.mic_button.set_enabled(True)
            self.mic_button.set_text(self.t("settings_mic_test"))
            if errors:
                self._mic_result = self.t("settings_mic_test_error", error=errors[0][:120])
                self.mic_status.configure(text=self._mic_result, fg=ui_theme.color("danger"))
            elif max(collected, default=0.0) > 0.01:
                self._mic_result = self.t("settings_mic_test_heard")
                self.mic_status.configure(text=self._mic_result, fg=ui_theme.color("success"))
            else:
                self._mic_result = self.t("settings_mic_test_silent")
                self.mic_status.configure(text=self._mic_result, fg=ui_theme.color("warning"))

        self.top.after(70, poll)

    # --- step 5: pasting

    def _step_pasting(self, parent: tk.Frame) -> None:
        palette = ui_theme.palette
        self._title(parent, self.t("wizard_pasting_title"), self.t("wizard_pasting_subtitle"))
        for key, title, description in (
            ("paste", "wizard_pasting_paste", "wizard_pasting_paste_body"),
            ("copy", "wizard_pasting_copy", "wizard_pasting_copy_body"),
        ):
            body = (
                self.t("wizard_pasting_paste_body")
                if key == "paste"
                else self.t("wizard_pasting_copy_body")
            )
            title_text = (
                self.t("wizard_pasting_paste") if key == "paste" else self.t("wizard_pasting_copy")
            )
            card = widgets.RadioCard(
                parent, title_text, body,
                badge=self.t("wizard_recommended") if key == "paste" else "",
                selected=self._paste_mode == key,
                command=lambda k=key: self._pick_paste_mode(k),
                bg=palette.window,
            )
            card.pack(fill="x", pady=(ui_theme.px(12) if key == "paste" else 0, ui_theme.px(8)))
        widgets.label(
            parent, self.t("wizard_pasting_note"), font="caption", color="text_secondary",
            bg=palette.window, wrap=True,
        ).pack(anchor="w", fill="x", pady=(ui_theme.px(12), 0))

    def _pick_paste_mode(self, key: str) -> None:
        self._paste_mode = key
        self.render()

    # --- step 6: components

    def _step_install(self, parent: tk.Frame) -> None:
        import dictation as d

        palette = ui_theme.palette
        self._title(parent, self.t("wizard_install_title"), self.t("wizard_install_subtitle"))
        plate = self._card(parent)
        asr_ready = self.app.engine.asr is not None
        corrector_ready = self.app.engine.corrector is not None
        self._status_row(
            plate, self.t("wizard_component_asr"),
            self.t("wizard_component_ready") if asr_ready else self.t("wizard_component_loading"),
            "success" if asr_ready else "warning",
        )
        self._status_row(
            plate, self.t("wizard_component_corrector"),
            self.t("wizard_component_ready") if corrector_ready else self.t("wizard_component_loading"),
            "success" if corrector_ready else "warning",
        )
        plate.add(widgets.label(
            plate, self.t("wizard_component_auto_note"), font="caption",
            color="text_secondary", bg=plate.surface(), wrap=True,
        ), gap=ui_theme.px(12))

        widgets.label(
            parent, self.t("wizard_install_optional"), font="h2", bg=palette.window
        ).pack(anchor="w", pady=(ui_theme.px(18), ui_theme.px(6)))
        widgets.label(
            parent, self.t("wizard_install_optional_hint"), font="caption",
            color="text_secondary", bg=palette.window, wrap=True,
        ).pack(anchor="w", fill="x")

        plate = widgets.RoundedPlate(parent, padding=20, bg=palette.window)
        plate.pack(fill="x", pady=(ui_theme.px(10), 0))
        installed = d.editor_available()
        self._status_row(
            plate, self.t("wizard_component_editor"),
            self.t("wizard_installed_gb", size=d.editor_disk_size()) if installed else self.t("wizard_not_installed"),
            "success" if installed else "neutral",
        )
        plate.add(widgets.label(
            plate, self.t("wizard_editor_note"), font="caption", color="text_secondary",
            bg=plate.surface(), wrap=True,
        ), gap=ui_theme.px(12))
        self.wizard_progress = widgets.ProgressBar(plate, height=6, value=0.0, bg=plate.surface())
        plate.add(self.wizard_progress)
        buttons = tk.Frame(plate, bg=plate.surface())
        plate.add(buttons)
        self.download_button = widgets.Button(
            buttons, self.t("settings_download"), self._download_editor, kind="secondary",
            icon="download", bg=plate.surface(),
        )
        self.download_button.pack(side="left")
        self.cancel_button = widgets.Button(
            buttons, self.t("settings_cancel_download"), self._cancel_download, kind="ghost",
            bg=plate.surface(),
        )
        if not self.app._downloading:
            self.cancel_button.pack_forget()
        else:
            self.cancel_button.pack(side="left", padx=(ui_theme.px(8), 0))
        if installed:
            self.download_button.set_enabled(False)

    def _download_editor(self) -> None:
        self.app.start_editor_download()
        self.render()

    def _cancel_download(self) -> None:
        self.app.cancel_editor_download()
        self.render()

    # --- step 6: finish

    def _step_finish(self, parent: tk.Frame) -> None:
        import dictation as d

        palette = ui_theme.palette
        settings = self.app.settings
        self._title(parent, self.t("wizard_finish_title"), self.t("wizard_finish_subtitle"))
        plate = self._card(parent)
        profile_label = {
            "basic": self.t("profile_basic"),
            "extended": self.t("profile_extended"),
            "custom": self.t("profile_custom"),
        }.get(settings.profile, settings.profile)
        self._status_row(plate, self.t("wizard_summary_profile"), profile_label, "accent")
        self._status_row(plate, self.t("wizard_summary_mode"), self.t(f"mode_{settings.mode}").split(" — ")[0], "accent")
        self._status_row(
            plate, self.t("wizard_summary_editor"),
            self.t("wizard_installed_gb", size=d.editor_disk_size()) if d.editor_available() else self.t("wizard_not_installed"),
            "success" if d.editor_available() else "neutral",
        )
        device_name = settings.input_device_name or self.t("settings_mic_default")
        self._status_row(plate, self.t("wizard_summary_mic"), device_name, "accent")
        combo = d.format_hotkey(d.current_hotkey(settings))
        widgets.label(
            parent, self.t("wizard_finish_hotkey", combo=combo), font="h2",
            bg=palette.window, wrap=True,
        ).pack(anchor="w", fill="x", pady=(ui_theme.px(18), 0))
        widgets.label(
            parent, self.t("wizard_finish_hint"), font="body", color="text_secondary",
            bg=palette.window, wrap=True,
        ).pack(anchor="w", fill="x", pady=(ui_theme.px(6), 0))

    # --- polling

    def _schedule_poll(self) -> None:
        def tick() -> None:
            if not self.top.winfo_exists():
                return
            self._poll_job = None
            # Шаги 2 и 5 показывают живое состояние. Перерисовываем только когда
            # оно изменилось, иначе кнопки под курсором пересоздаются зря.
            step = STEPS[self.step]
            signature = self._signature(step)
            if signature is not None and signature != self._last_signature:
                self._last_signature = signature
                self.render()
            self._poll_job = self.top.after(900, tick)

        self._poll_job = self.top.after(600, tick)

    def _signature(self, step: str):
        import dictation as d

        if step == "hardware":
            return (self._hardware is None, bool(self._hardware))
        if step == "install":
            return (
                self.app.engine.asr is not None,
                self.app.engine.corrector is not None,
                d.editor_available(),
                self.app._downloading,
                int(self.app._download_percent // 5),
            )
        return None

    # --- lifecycle

    def finish(self) -> None:
        settings = self.app.settings
        settings.onboarding_done = True
        # Профиль уже применён при переходе; сохраняем всё, что могли изменить.
        self.d.remember_mode(settings)
        self.finished = True
        self._close_window()
        try:
            self.app.apply_settings()
        except Exception:  # noqa: BLE001
            pass
        if self.on_finish is not None:
            self.on_finish()
        # Показываем главное окно: дальше человеку нужна одна клавиша.
        try:
            self.app.show()
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        """Закрытие без прохода: помечаем мастер просмотренным, чтобы не всплывал."""
        if not self.finished:
            self.app.settings.onboarding_done = True
            self.d.remember_mode(self.app.settings)
            self.finished = True
        self._close_window()
        if self.on_finish is not None:
            self.on_finish()

    def _close_window(self) -> None:
        if self._poll_job is not None:
            try:
                self.top.after_cancel(self._poll_job)
            except (tk.TclError, ValueError):
                pass
            self._poll_job = None
        self.app._wizard = None
        try:
            self.top.destroy()
        except tk.TclError:
            pass


__all__ = ["SetupWizard", "STEPS"]
