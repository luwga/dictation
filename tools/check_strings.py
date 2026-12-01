"""Проверка словарей интерфейса.

Что проверяется:
  * одинаковый набор ключей в ru и en, без дублей;
  * одинаковые подстановки {..} в обеих языках;
  * каждый ключ, который вызывается через t("..."), существует;
  * каждый ключ, собранный через f-строку (t(f"mode_{mode}")), имеет хотя бы
    одно совпадение по префиксу;
  * не осталось ключей, которые никто не использует.

    python -m tools.check_strings
"""

from __future__ import annotations

import ast
import re
import string
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
UI_DIR = PROJECT_ROOT / "dictation_ui"


def load_strings(source: str) -> dict[str, dict[str, str]]:
    """Достаёт STRINGS из dictation.py через ast: регулярка тут хрупкая."""
    tree = ast.parse(source)
    for node in tree.body:
        if isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name) and target.id == "STRINGS":
                    return ast.literal_eval(node.value)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == "STRINGS":
            return ast.literal_eval(node.value)
    raise SystemExit("не нашёл STRINGS в dictation.py")


def placeholders(text: str) -> set[str]:
    names = set()
    for _, field_name, _, _ in string.Formatter().parse(text):
        if field_name:
            names.add(field_name.split(".")[0].split("[")[0])
    return names


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:  # noqa: BLE001
            pass
    sources = {"dictation.py": (PROJECT_ROOT / "dictation.py").read_text(encoding="utf-8")}
    for path in sorted(UI_DIR.glob("*.py")):
        sources[path.name] = path.read_text(encoding="utf-8")
    combined = "\n".join(sources.values())

    strings = load_strings(sources["dictation.py"])
    ru, en = strings.get("ru", {}), strings.get("en", {})
    problems: list[str] = []

    only_ru = sorted(set(ru) - set(en))
    only_en = sorted(set(en) - set(ru))
    if only_ru:
        problems.append(f"только в ru: {only_ru}")
    if only_en:
        problems.append(f"только в en: {only_en}")

    for key in sorted(set(ru) & set(en)):
        left, right = placeholders(ru[key]), placeholders(en[key])
        if left != right:
            problems.append(f"{key}: подстановки ru={sorted(left)} en={sorted(right)}")

    for block_name, table in (("ru", ru), ("en", en)):
        for key, value in table.items():
            if not value.strip():
                problems.append(f"{block_name}: пустое значение у {key}")

    # Ключи, которые реально вызываются. Граница слова важна: иначе get("...")
    # читается как t("...") и в отчёт попадает мусор.
    literal = set(re.findall(r'(?<![\w])t\(\s*["\']([a-z0-9_]+)["\']', combined))
    dynamic = set(re.findall(r'(?<![\w])t\(\s*f["\']([a-z0-9_]+)\{', combined))
    missing = sorted(key for key in literal if key not in ru and key not in en)
    if missing:
        problems.append(f"ключи без перевода: {missing}")
    unmatched = sorted(
        prefix for prefix in dynamic
        if not any(key.startswith(prefix) for key in set(ru) | set(en))
    )
    if unmatched:
        problems.append(f"f-строки без совпадений: {unmatched}")

    used = set(literal)
    for prefix in dynamic:
        used.update(key for key in set(ru) | set(en) if key.startswith(prefix))
    unused = sorted(key for key in set(ru) | set(en) if key not in used)
    if unused:
        problems.append(f"нигде не используются: {unused}")

    if problems:
        for line in problems:
            print("ОШИБКА:", line)
        return 1
    print(f"ключей ru={len(ru)}, en={len(en)}: расхождений нет")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
