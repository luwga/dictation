"""End-to-end check of the product scenario: final text lands in Notepad.

Not a stub for the paste itself: the application's delivery path (target
capture, decision, worker thread, event handling) runs against a real Notepad
window, and the result is read back from Notepad.

The microphone is not involved: the pipeline is fed the same events the engine
emits after recognition, which is what the window consumes.

    python -m tools.check_app_paste
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import dictation as d  # noqa: E402
import winpaste as wp  # noqa: E402

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    results.append((name, bool(ok), extra))


def pump(app, seconds: float = 0.4) -> None:
    deadline = time.time() + seconds
    while time.time() < deadline:
        app.root.update()
        time.sleep(0.01)


def wait_state(app, wanted: str, timeout: float = 8.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        app.root.update()
        if app.state == wanted and not app._pasting:
            return True
        time.sleep(0.02)
    return False


def run_pipeline(app, text: str) -> None:
    app.events.put(d.Event("started"))
    app.events.put(d.Event("append", text))
    app.events.put(d.Event("raw_done"))
    app.events.put(d.Event("final", text, {"mode": "clean", "changed": False, "fallback": False}))


def read_notepad(target: wp.PasteTarget) -> str:
    for _ in range(3):
        wp.focus_window(target.hwnd)
        if wp.foreground_window() == target.hwnd:
            break
        time.sleep(0.2)
    time.sleep(0.15)
    wp.send_keys((wp.VK_CONTROL, 0x41), (wp.VK_CONTROL, 0x43))
    time.sleep(0.25)
    return wp.clipboard_text().replace("\r\n", "\n").strip()


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    saved_clipboard = wp.snapshot_clipboard()
    marker = "ПОЛЬЗОВАТЕЛЬСКИЙ БУФЕР"
    wp.set_clipboard_text(marker)

    scratch = PROJECT_ROOT / ".shots" / "app-paste-test.txt"
    scratch.parent.mkdir(exist_ok=True)
    scratch.write_text("", encoding="utf-8")
    import subprocess

    process = subprocess.Popen(["notepad.exe", str(scratch)])
    target = None
    deadline = time.time() + 15
    while time.time() < deadline:
        target = wp.find_window(process="notepad.exe")
        if target is not None:
            break
        time.sleep(0.25)
    if target is None:
        print("Notepad не запустился")
        wp.restore_clipboard(saved_clipboard)
        return 2
    time.sleep(0.6)

    # Приложение без моделей: загрузка движка подменяется, как в check_ui.
    d.Engine.load = lambda self: self._emit("ready", "cuda")
    settings = d.Settings()
    settings.opaque = True
    settings.paste_mode = "paste"
    settings.paste_mode_asked = True
    app = d.App(settings)
    pump(app, 1.0)

    # Сценарий: пользователь в Notepad нажимает горячую клавишу.
    wp.focus_window(target.hwnd)
    time.sleep(0.2)
    app._remember_paste_target()
    check("целевое окно запомнено", app._paste_target is not None and app._paste_target.hwnd == target.hwnd,
          str(app._paste_target))

    text = "Привет, мир!\nЭто вставка прямо в Notepad: GitHub, Docker, 100%."
    app.focus()  # окно диктовки поверх, как в реальном сценарии
    pump(app, 0.3)
    run_pipeline(app, text)
    check("обработка дошла до «готово»", wait_state(app, "done", timeout=12.0), app.state)

    outcome = app._last_paste
    check("приложение вставило текст", outcome is not None and outcome.ok,
          str(getattr(outcome, "reason", "no outcome")))
    check("буфер пользователя восстановлен", wp.clipboard_text() == marker, wp.clipboard_text()[:50])
    # Читаем поле Notepad напрямую через WM_GETTEXT: без фокуса и буфера.
    edit = wp.edit_control(target.hwnd)
    got = wp.control_text(edit).replace("\r\n", "\n").strip()
    check("текст оказался в Notepad", got == text.strip(), repr(got[:70]))
    check("состояние говорит о вставке", "вставлен" in app.state_label.cget("text").lower(),
          app.state_label.cget("text"))
    check("в подвале названо приложение", "notepad" in app.footer_text.cget("text").lower(),
          app.footer_text.cget("text"))

    # --- второй сценарий: окно закрыли до окончания обработки
    wp.focus_window(target.hwnd)
    time.sleep(0.2)
    app._remember_paste_target()
    captured = app._paste_target
    wp.close_window(target.hwnd)
    time.sleep(0.3)
    app.focus()
    run_pipeline(app, "Текст, которому уже некуда вставляться.")
    check("второй прогон дошёл до «готово»", wait_state(app, "done", timeout=12.0), app.state)
    check("в закрытое окно не вставляли", app._last_paste is None)
    check("текст сохранён в буфере", wp.clipboard_text().startswith("Текст, которому уже некуда"),
          wp.clipboard_text()[:40])
    check("причина названа", "закрыто" in app.footer_text.cget("text").lower(), app.footer_text.cget("text"))

    try:
        process.terminate()
    except Exception:  # noqa: BLE001
        pass
    wp.restore_clipboard(saved_clipboard)
    app.quit()

    for name, ok, extra in results:
        print(("PASS " if ok else "FAIL ") + name + ("  " + extra if extra else ""))
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
