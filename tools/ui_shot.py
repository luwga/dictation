"""Screenshot any Dictation window in any state. Development tool.

    python -m tools.ui_shot --window main --state done --theme dark
    python -m tools.ui_shot --window settings --page ai --theme light
    python -m tools.ui_shot --window wizard --step profile

Models are never loaded: ``Engine.load`` is replaced, so this runs in seconds
and does not touch video memory. Screenshots land in .shots/.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import dictation as d  # noqa: E402
from dictation_ui.theme import theme as ui_theme  # noqa: E402

SAMPLE = (
    "Привет! Это проверка диктовки: приложение должно показать текст, "
    "исправить знаки препинания и положить готовый вариант в буфер обмена."
)
SAMPLE_EN = (
    "Hello! This is a dictation check: the app should show the text, "
    "fix punctuation and put the finished version into the clipboard."
)


def pump(root, seconds: float = 0.6) -> None:
    """Give Tk time to lay out, animate and repaint."""
    deadline = time.time() + seconds
    while time.time() < deadline:
        root.update()
        time.sleep(0.02)


def grab(window, path: Path) -> Path:
    from PIL import ImageGrab

    # Снимаем экран, поэтому окно должно быть реально сверху: иначе в кадр
    # попадёт то, что оказалось перед ним.
    try:
        window.attributes("-topmost", True)
    except Exception:  # noqa: BLE001
        pass
    window.deiconify()
    window.lift()
    window.update()
    time.sleep(0.35)
    window.update()
    x, y = window.winfo_rootx(), window.winfo_rooty()
    width, height = window.winfo_width(), window.winfo_height()
    path.parent.mkdir(parents=True, exist_ok=True)
    ImageGrab.grab(bbox=(x, y, x + width, y + height), all_screens=True).save(path)
    return path


def make_app(theme: str, lang: str) -> d.App:
    d.Engine.load = lambda self: self._emit("ready", "cuda")
    settings = d.Settings()
    settings.opaque = True
    settings.theme = theme
    settings.lang = lang
    settings.ui_lang = lang
    settings.paste_mode = "paste"
    app = d.App(settings)
    pump(app.root, 0.8)
    return app


def main_window(app: d.App, state: str) -> None:
    sample = SAMPLE if app.settings.lang == "ru" else SAMPLE_EN
    if state == "idle":
        app._set_state("idle", d.t("ready"))
        app.text.delete("1.0", "end")
        app.text.insert("1.0", d.t("ready_hint"), "hint")
    elif state == "recording":
        app._set_state("recording", d.t("listening"))
        app.text.delete("1.0", "end")
        app.text.insert("1.0", sample[:80], "draft")
        for index in range(app.waveform.BAR_COUNT):
            app.waveform.push_level(0.2 + 0.75 * abs((index * 13) % 17) / 17)
    elif state == "correcting":
        app._set_state("correcting", d.t("correcting"))
        app.text.delete("1.0", "end")
        app.text.insert("1.0", sample, "draft")
    elif state == "done":
        app.text.delete("1.0", "end")
        app.text.insert("1.0", sample, "final")
        app._last_text = sample
        app._final_note = d.t("mode_changed_text")
        app._set_state("done", d.t("mode_changed_text"))
    elif state == "error":
        app._set_state("error", d.t("mic_error", error="device unavailable"))
    elif state == "editing":
        app.text.delete("1.0", "end")
        app.text.insert("1.0", sample, "final")
        app._last_text = sample
        app._final_note = d.t("done")
        app._set_state("done", d.t("done"))
        app.edit_last_text()
    pump(app.root, 0.5)
    app.show()
    pump(app.root, 0.8)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Screenshot a Dictation window")
    parser.add_argument("--window", choices=("main", "settings", "wizard"), default="main")
    parser.add_argument("--state", default="idle", choices=("idle", "recording", "correcting", "done", "error", "editing"))
    parser.add_argument("--page", default="general")
    parser.add_argument("--step", default="welcome")
    parser.add_argument("--theme", default="light", choices=("light", "dark"))
    parser.add_argument("--lang", default="ru", choices=("ru", "en"))
    parser.add_argument("--scale", type=float, default=1.0)
    parser.add_argument("--out", default="")
    args = parser.parse_args(argv)

    app = make_app(args.theme, args.lang)
    ui_theme.set_scale(args.scale)
    out = Path(args.out) if args.out else PROJECT_ROOT / ".shots" / f"{args.window}_{args.state if args.window == 'main' else args.page}_{args.theme}.png"

    if args.window == "main":
        main_window(app, args.state)
        grab(app.root, out)
    elif args.window == "settings":
        app.open_settings_window(args.page)
        pump(app.root, 1.0)
        grab(app._settings_window.top, out)
    else:
        app.open_wizard()
        pump(app.root, 1.0)
        wizard = app._wizard
        wizard.go(dict(zip(("welcome", "hardware", "profile", "microphone", "pasting", "install", "finish"), range(7)))[args.step])
        pump(app.root, 1.2)
        grab(wizard.top, out)

    print(out)
    app.quit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
