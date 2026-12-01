"""Проверка словарей интерфейса: одинаковый набор ключей в ru и en, без дублей.

    python -m tools.check_strings
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def main() -> int:
    source = (PROJECT_ROOT / "dictation.py").read_text(encoding="utf-8")
    ru_match = re.search(r'"ru": \{(.*?)\n    \},', source, re.S)
    en_match = re.search(r'"en": \{(.*?)\n    \},', source, re.S)
    if not ru_match or not en_match:
        print("не нашёл блоки STRINGS")
        return 2
    ru, en = ru_match.group(1), en_match.group(1)

    def keys(block: str) -> list[str]:
        return re.findall(r'^\s+"([a-z_0-9]+)":', block, re.M)

    ru_keys, en_keys = keys(ru), keys(en)
    problems: list[str] = []
    for name, collected in (("ru", ru_keys), ("en", en_keys)):
        duplicates = sorted({key for key in collected if collected.count(key) > 1})
        if duplicates:
            problems.append(f"{name}: дубли ключей {duplicates}")
    only_ru = sorted(set(ru_keys) - set(en_keys))
    only_en = sorted(set(en_keys) - set(ru_keys))
    if only_ru:
        problems.append(f"только в ru: {only_ru}")
    if only_en:
        problems.append(f"только в en: {only_en}")

    used = {key for key in set(ru_keys) | set(en_keys) if len(re.findall(rf'"{re.escape(key)}"', source)) <= 2}
    # Ключи, которые собираются через f-строку, считаются используемыми.
    dynamic = {"mode_raw", "mode_clean", "mode_natural", "mode_polish", "mode_developer",
               "profile_basic", "profile_extended", "profile_custom",
               "prof_reason_ok", "prof_reason_low-vram", "prof_reason_tight-vram"}
    unused = sorted(key for key in used - dynamic if key not in {
        "settings_autounload_never", "settings_autounload_min",
    })
    if unused:
        problems.append(f"нигде не используются: {unused}")

    if problems:
        for line in problems:
            print("ОШИБКА:", line)
        return 1
    print(f"ключей ru={len(ru_keys)}, en={len(en_keys)}: расхождений нет")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
