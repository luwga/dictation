"""Upgrade and packaging check without touching the real installation.

Two things are verified:

1. A settings file from 0.1.0 loads, keeps the microphone and the personal
   dictionary, and does not turn automatic paste on.
2. The file set the installer ships is enough to import the application in a
   clean directory. This catches a module that works in the repository but was
   forgotten in installer.iss.

    python -m tools.check_upgrade
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
results: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, extra: str = "") -> None:
    results.append((name, bool(ok), extra))


def upgrade_check() -> None:
    """Запускает приложение с APPDATA, где лежит файл от 0.1.0."""
    workdir = Path(tempfile.mkdtemp(prefix="dictation-upgrade-"))
    appdata = workdir / "Roaming"
    user_dir = appdata / "Dictation"
    user_dir.mkdir(parents=True)
    (user_dir / "settings.json").write_text(
        json.dumps({"input_device": 3, "input_device_name": "Logitech G733"}, ensure_ascii=False),
        encoding="utf-8",
    )
    (user_dir / "terms.json").write_text(
        json.dumps({"Kubernetes": ["кубернетис"], "PyTorch": ["пайторч"]}, ensure_ascii=False),
        encoding="utf-8",
    )
    probe = workdir / "probe.py"
    probe.write_text(
        """
import json
import sys
sys.path.insert(0, __PATH__)
import dictation as d

settings = d.Settings()
d.load_mode_choice(settings)
d.load_device_choice(settings)
glossary = d.TermGlossary(d.TERMS_FILE, d.USER_TERMS_FILE)
report = {
    "version": d.APP_VERSION,
    "mode": settings.mode,
    "profile": settings.profile,
    "theme": settings.theme,
    "hotkey": settings.hotkey,
    "input_device": settings.input_device,
    "input_device_name": settings.input_device_name,
    "paste_mode": settings.paste_mode,
    "paste_asked": settings.paste_mode_asked,
    "term_kubernetes": glossary.apply("\u043a\u0443\u0431\u0435\u0440\u043d\u0435\u0442\u0438\u0441"),
    "term_pytorch": glossary.apply("\u043f\u0430\u0439\u0442\u043e\u0440\u0447"),
}
print(json.dumps(report, ensure_ascii=False))
""",
        encoding="utf-8",
    )
    probe.write_text(probe.read_text(encoding="utf-8").replace("__PATH__", repr(str(PROJECT_ROOT))), encoding="utf-8")
    environment = dict(os.environ, APPDATA=str(appdata), PYTHONIOENCODING="utf-8")
    environment.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, str(probe)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(PROJECT_ROOT),
        env=environment,
        timeout=120,
    )
    if completed.returncode != 0:
        check("старый файл настроек не мешает запуску", False, completed.stderr[-200:])
        shutil.rmtree(workdir, ignore_errors=True)
        return
    report = json.loads(completed.stdout.strip().splitlines()[-1])
    check("версия загрузилась", report["version"] == "0.2.0", report["version"])
    check("микрофон из старого файла сохранён", report["input_device"] == 3, str(report["input_device"]))
    check(
        "имя микрофона сохранено",
        report["input_device_name"] == "Logitech G733",
        report["input_device_name"],
    )
    check("режим по умолчанию", report["mode"] == "clean", report["mode"])
    check("тема по умолчанию системная", report["theme"] == "system", report["theme"])
    check("горячая клавиша по умолчанию", report["hotkey"] == "ctrl+alt+d", report["hotkey"])
    check("вставка НЕ включилась при обновлении", report["paste_mode"] == "copy", report["paste_mode"])
    check("вопрос о вставке ещё не задан", report["paste_asked"] is False, str(report["paste_asked"]))
    check("личный словарь работает", report["term_kubernetes"] == "Kubernetes", report["term_kubernetes"])
    check("второй термин тоже", report["term_pytorch"] == "PyTorch", report["term_pytorch"])
    shutil.rmtree(workdir, ignore_errors=True)


def packaged_files() -> list[Path]:
    """Ровно тот список файлов, что описан в installer.iss."""
    source = (PROJECT_ROOT / "installer" / "installer.iss").read_text(encoding="utf-8")
    files: list[Path] = []
    in_files = False
    for line in source.splitlines():
        stripped = line.strip()
        if stripped.startswith("[Files]"):
            in_files = True
            continue
        if stripped.startswith("[") and not stripped.startswith("[Files]"):
            in_files = False
        if not in_files or "Source:" not in stripped:
            continue
        path_part = stripped.split("Source:", 1)[1].split(";", 1)[0].strip().strip('"')
        relative = path_part.replace("..\\", "").replace("\\", "/")
        if "*" in relative:
            pattern = relative.split("*")[0]
            root = PROJECT_ROOT / pattern.rstrip("/")
            files.extend(sorted(root.glob("*.py")))
        else:
            files.append(PROJECT_ROOT / relative)
    return files


def packaging_check() -> None:
    """Копирует файлы установщика в чистую папку и пробует импортировать."""
    targets = packaged_files()
    python_files = [path for path in targets if path.suffix == ".py"]
    missing = [str(path.name) for path in python_files if not path.is_file()]
    check("в установщике перечислены все модули", not missing, ", ".join(missing))
    check(
        "winpaste.py попал в установщик",
        any(path.name == "winpaste.py" for path in python_files),
        str([p.name for p in python_files]),
    )
    check(
        "dictation_ui попал в установщик",
        any(path.parent.name == "dictation_ui" for path in python_files),
        str(sorted({p.parent.name for p in python_files})),
    )

    workdir = Path(tempfile.mkdtemp(prefix="dictation-install-"))
    for path in python_files:
        relative = path.relative_to(PROJECT_ROOT)
        destination = workdir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    shutil.copy2(PROJECT_ROOT / "terms.json", workdir / "terms.json")
    environment = dict(os.environ, PYTHONIOENCODING="utf-8")
    environment.pop("PYTHONPATH", None)
    completed = subprocess.run(
        [sys.executable, "-c", "import dictation, winpaste; print(dictation.APP_VERSION)"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        cwd=str(workdir),
        env=environment,
        timeout=120,
    )
    check(
        "приложение импортируется из папки установки",
        completed.returncode == 0,
        (completed.stderr or completed.stdout)[-200:],
    )
    shutil.rmtree(workdir, ignore_errors=True)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    upgrade_check()
    packaging_check()
    for name, ok, extra in results:
        print(("PASS " if ok else "FAIL ") + name + ("  " + extra if extra else ""))
    return 0 if all(ok for _, ok, _ in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
