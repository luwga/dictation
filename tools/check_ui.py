"""Проверка интерфейса: окно, настройки, мастер, темы и горячая клавиша.

Модели не загружаются: `Engine.load` и `detect_capabilities` подменяются
заглушками, чтобы проверка шла секунды и не занимала видеопамять. Окна
создаются по-настоящему, поэтому проверяется именно отрисовка Tk, а не
намерения в коде.

    python -m tools.check_ui
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import dictation as d  # noqa: E402
from dictation_ui.theme import theme as ui_theme  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    results.append((name, bool(ok), extra))


def pump(root, seconds: float = 0.25) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        root.update()
        time.sleep(0.01)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    d.set_language("ru")
    d.Engine.load = lambda self: self._emit("ready", "cuda")
    d.detect_capabilities = lambda: {
        "cuda": True,
        "gpu": "Test GPU",
        "vram_total_gb": 8.0,
        "vram_free_gb": 6.0,
        "gpu_util": 0,
        "ram_gb": 32.0,
    }

    settings = d.Settings()
    settings.mode = "clean"
    app = d.App(settings)
    pump(app.root, 0.5)

    # --- окно диктовки
    check("стартовое состояние idle", app.state == "idle", app.state)
    check("подпись режима Clean", app.mode_label.cget("text") == "· CLEAN", app.mode_label.cget("text"))
    check(
        "горячая клавиша показана из настроек",
        app.hotkey_label.cget("text") == "Ctrl+Alt+D",
        app.hotkey_label.cget("text"),
    )

    app.actions.put("mode:natural")
    pump(app.root, 0.2)
    check("режим переключился на natural", settings.mode == "natural", settings.mode)
    check("подпись обновилась", app.mode_label.cget("text") == "· NATURAL", app.mode_label.cget("text"))

    app.actions.put("llm_toggle")
    pump(app.root, 0.2)
    check("нейросеть выключилась", settings.llm_enabled is False, str(settings.llm_enabled))
    check("режим откатился на Clean", settings.mode == "clean", settings.mode)
    app.actions.put("llm_toggle")
    pump(app.root, 0.2)

    # --- события редактора
    app.events.put(d.Event("editor_loading", "Загружаю модель редактирования"))
    pump(app.root, 0.2)
    check("во время загрузки видна загрузка", "Загружаю" in app.state_label.cget("text"),
          app.state_label.cget("text"))
    check("флаг занятости выставлен", app._editor_busy is True)

    app.events.put(d.Event("editor_ready", "Модель редактирования готова"))
    pump(app.root, 0.2)
    check("после загрузки флаг снят", app._editor_busy is False)

    app.events.put(d.Event("editor_error", "Модели редактирования нет"))
    pump(app.root, 0.2)
    check("ошибка модели показана, окно живо", app.state in {"notice", "idle", "done"}, app.state)

    # --- состояния окна: подвал и кнопки
    app.text.delete("1.0", "end")
    app.text.insert("1.0", "проверка текста", "final")
    app._last_text = "проверка текста"
    app._set_state("done", d.t("done"))
    pump(app.root, 0.2)
    labels = [button.text() for button in app._footer_buttons]
    check("в состоянии готово есть кнопки", set(labels) == {d.t("action_copy"), d.t("action_edit")}, str(labels))
    check("подвал не дублирует шапку", app.footer_text.cget("text") == d.t("footer_done"),
          app.footer_text.cget("text"))

    app._set_state("error", "нет микрофона")
    pump(app.root, 0.2)
    labels = [button.text() for button in app._footer_buttons]
    check("в ошибке предлагается повтор", d.t("action_retry") in labels, str(labels))
    check("подвал ошибки красный", app.footer_text.cget("fg") == ui_theme.color("danger"),
          app.footer_text.cget("fg"))
    app._set_state("idle", d.t("ready"))

    # --- путь диктовки: черновик, правка, перепечатка
    app._set_state("idle", d.t("ready"))
    app.text.delete("1.0", "end")
    app.events.put(d.Event("started"))
    pump(app.root, 0.2)
    check("началась запись", app.state == "recording", app.state)
    app.events.put(d.Event("append", "привет"))
    pump(app.root, 0.3)
    check("черновик напечатан", "привет" in app.text.get("1.0", "end"), app.text.get("1.0", "end").strip())
    app.events.put(d.Event("raw_done"))
    pump(app.root, 0.3)
    check("идёт правка", app.state == "correcting", app.state)
    app.events.put(d.Event("final", "Привет.", {"mode": "clean", "changed": True, "fallback": False}))
    pump(app.root, 1.0)
    check("перепечатка закончилась", app.state == "done", app.state)
    check("итоговый текст в окне", app.text.get("1.0", "end-1c").strip() == "Привет.",
          app.text.get("1.0", "end-1c").strip())
    try:
        check("текст ушёл в буфер", app.root.clipboard_get() == "Привет.", app.root.clipboard_get())
    except Exception as exc:  # noqa: BLE001
        check("текст ушёл в буфер", False, str(exc))

    app.edit_last_text()
    pump(app.root, 0.2)
    check("включилась правка", app.state == "editing", app.state)
    app.text.delete("1.0", "end")
    app.text.insert("1.0", "Привет, мир.")
    app.finish_edit()
    pump(app.root, 0.8)
    check("правка перепечатана", app.text.get("1.0", "end-1c").strip() == "Привет, мир.",
          app.text.get("1.0", "end-1c").strip())

    # --- вставка: настройка, страница и разовый вопрос
    app.settings.paste_mode_asked = False
    app.ask_paste_mode()
    pump(app.root, 0.5)
    prompt = app._paste_prompt
    check("вопрос о вставке открылся", prompt is not None and prompt.top.winfo_exists())
    if prompt is not None:
        prompt._choose("paste")
        pump(app.root, 0.3)
    check("выбор вставки сохранён", app.settings.paste_mode == "paste", app.settings.paste_mode)
    check("вопрос больше не повторится", app.settings.paste_mode_asked is True)

    app.open_settings_window("pasting")
    pump(app.root, 0.5)
    window = app._settings_window
    check("страница вставки открылась", window is not None and window.page == "pasting")
    if window is not None:
        segmented = getattr(window, "_seg_paste", None)
        check("на странице вставки есть переключатель", segmented is not None)
        if segmented is not None:
            check("переключатель показывает текущий режим", segmented.value() == "paste", segmented.value())
        window._pick_paste_mode("copy")
        pump(app.root, 0.4)
        check("режим копирования применяется", app.settings.paste_mode == "copy", app.settings.paste_mode)
        window._pick_paste_mode("paste")
        pump(app.root, 0.4)

    # доставка текста: в режиме копирования цель не запоминается
    import winpaste

    clipboard_saved = winpaste.snapshot_clipboard()
    app.settings.paste_mode = "copy"
    app._remember_paste_target()
    check("в режиме копирования цель не запоминается", app._paste_target is None)
    app.settings.paste_mode = "paste"
    app._copy_result("проверка", "switched")
    pump(app.root, 0.3)
    check("безопасная причина объяснена в подвале",
          "переключились" in app.footer_text.cget("text"), app.footer_text.cget("text"))
    check("после отказа текст в буфере", winpaste.clipboard_text() == "проверка", winpaste.clipboard_text())
    winpaste.restore_clipboard(clipboard_saved)
    lost = winpaste.PasteOutcome(
        True, clipboard_restored=True, lost_formats=[winpaste.CF_BITMAP], target_title="Word",
    )
    app.events.put(d.Event("pasted", "проверка", {"outcome": lost}))
    pump(app.root, 0.2)
    check("потерянный формат буфера показан честно",
          app.footer_text.cget("text") == d.t("pasted_footer_lost", app="Word"),
          app.footer_text.cget("text"))
    unrestored = winpaste.PasteOutcome(True, clipboard_restored=False, target_title="Word")
    app.events.put(d.Event("pasted", "проверка", {"outcome": unrestored}))
    pump(app.root, 0.2)
    check("невосстановленный буфер не прячется",
          app.footer_text.cget("text") == d.t("pasted_footer_unrestored", app="Word"),
          app.footer_text.cget("text"))
    app._set_state("idle", d.t("ready"))

    # --- меню трея
    app.settings.mode = "polish"
    menu = d.mode_menu(app)
    items = list(menu)
    check("в меню пять режимов", len(items) == 5, str([item.text for item in items]))
    check("текущий режим отмечен", [item.text for item in items if item.checked] == [d.t("mode_polish")],
          str([item.text for item in items if item.checked]))
    items[0](app)
    pump(app.root, 0.2)
    check("пункт меню ставит режим", app.settings.mode == "raw", app.settings.mode)
    check("в подменю модели есть пункт", len(list(d.editor_menu(app))) >= 1)

    # --- настройки: общее
    app.open_settings_window("general")
    pump(app.root, 0.6)
    window = app._settings_window
    check("окно настроек открылось", window is not None and window.top.winfo_exists())
    if window is not None:
        check("страница «Основные» выбрана", window.page == "general", window.page)
        check("заголовок страницы виден", window.page_title.cget("text") == d.t("nav_general"),
              window.page_title.cget("text"))
        check("рельс содержит восемь разделов", len(window.nav) == 8, str(list(window.nav)))
        check("есть прокручиваемая область", window.scroll is not None and window.body.winfo_exists())

        # тема переключается на лету
        window._pick_theme("dark")
        pump(app.root, 0.6)
        check("тёмная тема применилась", ui_theme.palette_name() == "dark", ui_theme.palette_name())
        check("окно диктовки перекрасилось", app.text.cget("bg") == ui_theme.color("surface"),
              app.text.cget("bg"))
        window = app._settings_window
        if window is not None:
            window._pick_theme("light")
            pump(app.root, 0.6)
        check("светлая тема применилась", ui_theme.palette_name() == "light", ui_theme.palette_name())

        # AI: статус модели обновляется
        window = app._settings_window
        if window is not None:
            window.show_page("ai")
            pump(app.root, 0.4)
            check("в настройках виден статус модели", bool(window.ai_badge.text()), window.ai_badge.text())

            # базовый профиль выключает AI и скрывает режимы
            window._pick_profile("basic")
            pump(app.root, 0.4)
            check("базовый профиль выключает AI", app.settings.llm_enabled is False)
            check("базовый профиль оставляет Raw и Clean",
                  d.visible_modes(app.settings) == ("raw", "clean"),
                  str(d.visible_modes(app.settings)))
            check("режим остался доступным", app.settings.mode in ("raw", "clean"), app.settings.mode)

            app.set_mode("natural")
            pump(app.root, 0.2)
            check("скрытый режим не выбирается", app.settings.mode in ("raw", "clean"), app.settings.mode)

            window = app._settings_window
            if window is not None:
                window._pick_profile("extended")
                pump(app.root, 0.4)
                check("расширенный профиль включает AI", app.settings.llm_enabled is True)
                check("расширенный профиль показывает пять режимов",
                      len(d.visible_modes(app.settings)) == 5, str(d.visible_modes(app.settings)))

            # горячая клавиша: захват и проверка
            app.open_settings_window("hotkeys")
            pump(app.root, 0.4)
            window = app._settings_window
            if window is not None:
                window._capture_hotkey(d.parse_hotkey("ctrl+shift+k"))
                pump(app.root, 0.2)
                check("новая комбинация сохранена", app.settings.hotkey == "ctrl+shift+k", app.settings.hotkey)
                window._capture_hotkey(d.parse_hotkey("alt+f4"))
                pump(app.root, 0.2)
                check("занятая комбинация не принимается", app.settings.hotkey == "ctrl+shift+k",
                      app.settings.hotkey)
                window._reset_hotkey()
                pump(app.root, 0.2)
                check("сброс возвращает Ctrl+Alt+D", app.settings.hotkey == d.DEFAULT_HOTKEY,
                      app.settings.hotkey)

            # остальные страницы просто обязаны строиться
            built = []
            for page in ("general", "microphone", "pasting", "ai", "modes", "hotkeys", "appearance", "advanced"):
                window = app._settings_window
                if window is None:
                    break
                window.show_page(page)
                pump(app.root, 0.15)
                built.append(page)
            check("все страницы настроек строятся", len(built) == 8, str(built))

            window = app._settings_window
            if window is not None:
                window.close()
                pump(app.root, 0.2)
                check("окно настроек закрывается", app._settings_window is None)

    # --- мастер первого запуска
    app.open_wizard()
    pump(app.root, 0.8)
    wizard = app._wizard
    check("мастер открылся", wizard is not None and wizard.top.winfo_exists())
    if wizard is not None:
        check("в мастере семь шагов", len(wizard.step_items) == 7, str(len(wizard.step_items)))
        check("мастер начинается с приветствия", wizard.step == 0, str(wizard.step))
        wizard.next()
        pump(app.root, 0.5)
        check("шаг переключился на проверку компьютера", wizard.step == 1, str(wizard.step))
        # проверка железа идёт в фоне: ждём её результата
        for _ in range(30):
            pump(app.root, 0.05)
            if wizard._hardware is not None:
                break
        check("проверка компьютера завершилась", wizard._hardware is not None)
        wizard.go(2)
        pump(app.root, 0.3)
        wizard._pick_profile("basic")
        pump(app.root, 0.3)
        check("профиль выбирается в мастере", wizard._profile == "basic", wizard._profile)
        wizard.go(5)
        pump(app.root, 0.3)
        check("последний шаг показывает готово", wizard.step == 5, str(wizard.step))
        wizard.close()
        pump(app.root, 0.3)
        check("закрытие мастера помечает его пройденным", app.settings.onboarding_done is True)
        check("мастер закрылся", app._wizard is None)

    # --- масштаб интерфейса
    app.settings.mode = "clean"
    app._set_state("idle", d.t("ready"))
    pump(app.root, 0.2)
    ui_theme.set_scale(1.1)
    app._rebuild_for_scale()
    pump(app.root, 0.4)
    check("пересборка под масштаб не ломает окно", app.state == "idle" and app.text.winfo_exists(), app.state)
    ui_theme.set_scale(1.0)
    app._rebuild_for_scale()
    pump(app.root, 0.3)

    for name, ok, extra in results:
        print(("PASS " if ok else "FAIL ") + name + ("  " + extra if extra else ""))
    app.root.destroy()
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
