"""Real end-to-end check of automatic paste into a foreign application.

Not a stub: Notepad is started as a separate process, text is pasted into it
with the same code path the application uses, and the result is read back
through Notepad's own clipboard so it can be compared character by character.

    python -m tools.check_paste

Needs an interactive Windows session. The clipboard is saved and restored
around every test.
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import winpaste as wp  # noqa: E402

VK_A = 0x41
VK_C = 0x43
VK_DELETE = 0x2E

results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    results.append((name, bool(ok), extra))


def start_notepad() -> tuple[subprocess.Popen, wp.PasteTarget | None]:
    # Свой пустой файл: иначе Notepad восстанавливает вкладки прошлой сессии и
    # проверка начинается не с чистого поля.
    scratch = PROJECT_ROOT / ".shots" / f"paste-test-{int(time.time())}.txt"
    scratch.parent.mkdir(exist_ok=True)
    scratch.write_text("", encoding="utf-8")
    process = subprocess.Popen(["notepad.exe", str(scratch)])
    deadline = time.time() + 20
    while time.time() < deadline:
        target = wp.find_window(process="notepad.exe", title_part=scratch.name)
        if target is not None:
            time.sleep(0.8)
            return process, target
        time.sleep(0.25)
    return process, None


def clear_field(target: wp.PasteTarget) -> None:
    # WM_SETTEXT не зависит от фокуса: проверка не должна падать из-за того,
    # что Notepad открылся с восстановленной вкладкой.
    edit = wp.edit_control(target.hwnd)
    if edit:
        wp.set_control_text(edit, "")
    else:
        wp.focus_window(target.hwnd)
        time.sleep(0.1)
        wp.send_keys((wp.VK_CONTROL, VK_A), (VK_DELETE,))


def read_field(target: wp.PasteTarget) -> str:
    """Reads the editor directly: no focus, no clipboard."""
    return wp.control_text(wp.edit_control(target.hwnd))


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass

    if not wp.AVAILABLE:
        print("winpaste недоступен: это не Windows")
        return 2

    saved = wp.snapshot_clipboard()
    marker = "МАРКЕР-БУФЕРА: не трогать"
    wp.set_clipboard_text(marker)

    process, target = start_notepad()
    if target is None:
        print("Notepad не запустился, проверка невозможна")
        wp.restore_clipboard(saved)
        return 2
    check("Notepad найден", True, f"{target.title} ({target.process}, pid {target.pid})")

    # --- 1. кириллица, латиница, спецсимволы, многострочный текст
    payload = "Привет, мир!\nSecond line: GitHub, Docker, Ctrl+Alt+D.\nТретья строка: 100% и «кавычки»."
    clear_field(target)
    outcome = wp.paste_text(target, payload)
    check("вставка выполнена", outcome.ok, outcome.reason)
    check("буфер обмена восстановлен", outcome.clipboard_restored,
          f"lost={outcome.lost_formats}")
    check("содержимое буфера не испорчено", wp.clipboard_text() == marker, wp.clipboard_text()[:40])
    got = read_field(target).replace("\r\n", "\n").strip()
    check("текст совпал символ в символ", got == payload.strip(), repr(got[:60]))

    # --- 2. английский текст отдельно
    english = "Hello world. This is a dictation test with English text only."
    clear_field(target)
    outcome = wp.paste_text(target, english)
    got = read_field(target).replace("\r\n", "\n").strip()
    check("английский текст вставлен", outcome.ok and got == english, repr(got[:50]))

    # --- 3. замена выделенного текста
    clear_field(target)
    wp.paste_text(target, "СТАРЫЙ ТЕКСТ")
    wp.focus_window(target.hwnd)
    wp.send_keys((wp.VK_CONTROL, VK_A))
    outcome = wp.paste_text(target, "НОВЫЙ")
    got = read_field(target).replace("\r\n", "\n").strip()
    check("выделенный текст заменён", outcome.ok and got == "НОВЫЙ", repr(got[:40]))

    # --- 4. чистое решение о вставке
    other = wp.PasteTarget(hwnd=target.hwnd + 999999, pid=target.pid + 1, title="Другое", process="other.exe")
    decision = wp.decide_paste(
        mode="paste", target=target, foreground=other, own_pid=0, alive=True
    )
    check("при переключении окна вставка отменяется", not decision.should_paste, decision.reason)
    decision = wp.decide_paste(
        mode="paste", target=target, foreground=target, own_pid=target.pid, alive=True
    )
    check("своё окно не считается целью", not decision.should_paste, decision.reason)
    decision = wp.decide_paste(mode="copy", target=target, foreground=target, own_pid=0, alive=True)
    check("в режиме копирования вставки нет", not decision.should_paste, decision.reason)

    # --- 5. закрытое окно
    closed_target = target
    wp.close_window(target.hwnd)
    time.sleep(0.4)
    check("Notepad закрылся", not wp.is_alive(closed_target))
    outcome = wp.paste_text(closed_target, "поздно")
    check("в закрытое окно не вставляем", not outcome.ok, outcome.reason)
    check("причина: окно закрыто", outcome.reason == "closed", outcome.reason)
    decision = wp.decide_paste(
        mode="paste", target=closed_target, foreground=None, own_pid=0, alive=False
    )
    check("закрытое окно даёт копирование", not decision.should_paste, decision.reason)

    # --- 6. собственная цель не выбирается
    own = wp.capture_target(wp.os.getpid())
    check(
        "своё окно не становится целью",
        own is None or own.pid != wp.os.getpid(),
        str(own),
    )

    try:
        process.terminate()
    except Exception:  # noqa: BLE001
        pass
    wp.restore_clipboard(saved)

    for name, ok, extra in results:
        print(("PASS " if ok else "FAIL ") + name + ("  " + extra if extra else ""))
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
