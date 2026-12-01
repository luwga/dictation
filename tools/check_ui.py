"""Проверка интерфейса: подпись режима, переключение, события модели, меню трея.

Окно маленькое и не на весь экран, модели не загружаются: `Engine.load`
подменяется заглушкой, чтобы проверка шла секунды и не занимала видеопамять.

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

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    results.append((name, bool(ok), extra))


def main() -> int:
    d.set_language("ru")
    # Модель распознавания не трогаем: интерфейсу она не нужна.
    d.Engine.load = lambda self: self._emit("ready", "cuda")

    settings = d.Settings()
    settings.mode = "clean"
    app = d.App(settings)
    app.root.update()
    time.sleep(0.05)
    app.root.update()

    check("стартовое состояние idle", app.state == "idle", app.state)
    check("подпись режима Clean", app.mode_label.cget("text") == "· Clean", app.mode_label.cget("text"))

    # Переключение режима так, как это делает трей.
    app.actions.put("mode:natural")
    app.root.update()
    time.sleep(0.05)
    app.root.update()
    check("режим переключился на natural", settings.mode == "natural", settings.mode)
    check("подпись обновилась", app.mode_label.cget("text") == "· Natural", app.mode_label.cget("text"))

    # Выключение нейросети: режим-LLM больше не доступен, приложение честно
    # переводит его на Clean (иначе выбрано то, чего нет в интерфейсе).
    app.actions.put("llm_toggle")
    app.root.update()
    time.sleep(0.05)
    app.root.update()
    check("нейросеть выключилась", settings.llm_enabled is False, str(settings.llm_enabled))
    check("режим откатился на Clean", settings.mode == "clean", settings.mode)
    check("подпись режима обновилась", app.mode_label.cget("text") == "· Clean", app.mode_label.cget("text"))
    app.actions.put("llm_toggle")
    app.root.update()

    # События редактора: загрузка не должна ломать окно и должна смениться готовностью.
    app.events.put(d.Event("editor_loading", "Загружаю модель редактирования"))
    app.root.update()
    time.sleep(0.05)
    app.root.update()
    check("во время загрузки показывается загрузка", "Загружаю" in app.state_label.cget("text"),
          app.state_label.cget("text"))
    check("флаг занятости выставлен", app._editor_busy is True)

    app.events.put(d.Event("editor_ready", "Модель редактирования готова"))
    app.root.update()
    time.sleep(0.05)
    app.root.update()
    check("после загрузки флаг снят", app._editor_busy is False)

    app.events.put(d.Event("editor_error", "Модели редактирования нет"))
    app.root.update()
    time.sleep(0.05)
    app.root.update()
    check("ошибка модели показана, окно живо", app.state in {"notice", "idle", "done"}, app.state)

    # Меню трея: пункты режимов, тумблер нейросети, подменю модели.
    app.settings.mode = "polish"
    menu = d.mode_menu(app)
    items = list(menu)
    names = [item.text for item in items]
    check("в меню пять режимов", len(items) == 5, str(names))
    check("текущий режим отмечен", [item.text for item in items if item.checked] == [d.t("mode_polish")],
          str([item.text for item in items if item.checked]))
    # Нажатие пункта меню меняет режим через очередь действий; очередь
    # разбирает цикл `_poll`, поэтому ждём кадр, а не заглядываем в неё напрямую.
    items[0](app)
    time.sleep(0.08)
    app.root.update()
    check("пункт меню ставит режим", app.settings.mode == "raw", app.settings.mode)

    editor_menu_items = list(d.editor_menu(app))
    check("в подменю модели есть пункт", len(editor_menu_items) >= 1,
          str([item.text for item in editor_menu_items]))

    # --- окно настроек «AI и обработка»
    app.open_settings_window()
    window = app._settings_window
    check("окно настроек открылось", window is not None and window.top.winfo_exists())
    if window is not None:
        status = window.model_label.cget("text")
        check("в настройках виден статус модели", bool(status), status)
        check("кнопка скачивания отражает наличие весов",
              (window.download_button.cget("state") == "normal") != d.editor_available(),
              f"state={window.download_button.cget('state')} available={d.editor_available()}")

        # Базовый профиль: AI выключен, режимы AI скрыты.
        window.profile_var.set("basic")
        window._on_profile()
        app.root.update()
        check("базовый профиль выключает AI", app.settings.llm_enabled is False)
        check("базовый профиль оставляет Raw и Clean",
              d.visible_modes(app.settings) == ("raw", "clean"),
              str(d.visible_modes(app.settings)))
        check("режим остался доступным", app.settings.mode in ("raw", "clean"), app.settings.mode)
        labels = {d.t(f"mode_{mode}") for mode in d.MODES}
        visible = [item.text for item in d.mode_menu(app) if item.text in labels or item.text.startswith(tuple(labels))]
        check("в меню остались только Raw и Clean", len(visible) == 2, str(visible))

        # Режим, которого нет в интерфейсе, выбрать нельзя.
        app.set_mode("natural")
        time.sleep(0.05)
        app.root.update()
        check("скрытый режим не выбирается", app.settings.mode in ("raw", "clean"), app.settings.mode)

        # Расширенный профиль возвращает режимы.
        window.profile_var.set("extended")
        window._on_profile()
        app.root.update()
        check("расширенный профиль включает AI", app.settings.llm_enabled is True)
        check("расширенный профиль показывает пять режимов",
              len(d.visible_modes(app.settings)) == 5, str(d.visible_modes(app.settings)))

        window.close()
        app.root.update()
        check("окно настроек закрывается", app._settings_window is None)

    for name, ok, extra in results:
        print(("PASS " if ok else "FAIL ") + name + ("  " + extra if extra else ""))
    app.root.destroy()
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
