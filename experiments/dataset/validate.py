"""Валидатор датасета experiments/dataset/cases.json.

Проверяет контракт, на который опираются скрипты сравнения редакторов:
валидный JSON, уникальные id, фиксированный набор категорий, минимальные
объёмы (>= 6 на категорию, >= 60 всего), отличие raw от reference,
наличие всех пяти режимов, типы must_keep/must_not_add и непустой must_keep
у it_terms/mixed_en.

Запуск:  .venv\\Scripts\\python.exe -X utf8 experiments\\dataset\\validate.py
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

HERE = Path(__file__).resolve().parent
CASES_PATH = HERE / "cases.json"

CATEGORIES = {
    "ordinary": "Обычная бытовая русская речь",
    "fast_speech": "Быстрая слитная речь, длинные периоды без пауз",
    "long_sentence": "Очень длинные предложения с придаточными и перечислениями",
    "filler_words": "Слова-паразиты и вводные заполнители",
    "repetitions": "Повторы, заикания, дубли слов",
    "mixed_en": "Смешанная русско-английская техническая речь",
    "it_terms": "IT-термины и англицизмы, искажённые ASR",
    "complex_grammar": "Сложная грамматика: согласование, деепричастия, пунктуация",
    "asr_errors": "Типичные ошибки распознавания GigaAM/Whisper",
    "ambiguous": "Неоднозначные формулировки, требующие сохранения неопределённости",
}
MODES = ("clean", "natural", "polish", "formal", "developer")
SOURCES = {"own_session", "public", "constructed"}
DIFFICULTIES = {"easy", "medium", "hard"}
REQUIRED = (
    "id",
    "category",
    "source",
    "source_ref",
    "raw",
    "reference",
    "modes",
    "must_keep",
    "must_not_add",
    "difficulty",
    "notes",
)
MIN_PER_CATEGORY = 6
MIN_TOTAL = 60
MIN_OWN_SESSION = 8

errors: list[str] = []


def check(condition: bool, message: str) -> None:
    if not condition:
        errors.append(message)


def main() -> int:
    if not CASES_PATH.is_file():
        print(f"FAIL: нет файла {CASES_PATH}")
        return 1

    try:
        data = json.loads(CASES_PATH.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        print(f"FAIL: невалидный JSON: {exc}")
        return 1

    check(isinstance(data, dict), "корень cases.json должен быть объектом")
    if not isinstance(data, dict):
        print("\n".join(f"  - {e}" for e in errors))
        return 1

    check(data.get("version") == 1, f"version должен быть 1, получено {data.get('version')!r}")
    categories = data.get("categories")
    check(isinstance(categories, dict), "categories должен быть объектом")
    if isinstance(categories, dict):
        check(
            set(categories) == set(CATEGORIES),
            "categories должны содержать ровно 10 фиксированных ключей; "
            f"лишние: {sorted(set(categories) - set(CATEGORIES))}, "
            f"отсутствующие: {sorted(set(CATEGORIES) - set(categories))}",
        )
    cases = data.get("cases")
    check(isinstance(cases, list), "cases должен быть списком")
    if not isinstance(cases, list):
        print("\n".join(f"  - {e}" for e in errors))
        return 1

    check(len(cases) >= MIN_TOTAL, f"кейсов {len(cases)}, требуется >= {MIN_TOTAL}")
    check(len(cases) > 0, "датасет пуст")

    seen_ids: dict[str, int] = {}
    per_category: Counter[str] = Counter()
    per_source: Counter[str] = Counter()
    own_session = 0

    for index, case in enumerate(cases):
        where = f"cases[{index}]"
        if not isinstance(case, dict):
            errors.append(f"{where}: кейс должен быть объектом")
            continue

        case_id = case.get("id")
        if not isinstance(case_id, str) or not case_id.strip():
            errors.append(f"{where}: пустой или нестроковый id")
            case_id = f"<{where}>"
        else:
            where = f"{case_id}"
            if case_id in seen_ids:
                errors.append(
                    f"{where}: id повторяется (первый раз в cases[{seen_ids[case_id]}])"
                )
            else:
                seen_ids[case_id] = index

        for key in REQUIRED:
            check(key in case, f"{where}: нет обязательного ключа {key!r}")

        category = case.get("category")
        if category not in CATEGORIES:
            errors.append(f"{where}: категория {category!r} не из фиксированного списка")
        else:
            per_category[category] += 1

        source = case.get("source")
        if source not in SOURCES:
            errors.append(f"{where}: source {source!r} не из {sorted(SOURCES)}")
        else:
            per_source[source] += 1
            if source == "own_session":
                own_session += 1
                source_ref = case.get("source_ref")
                check(
                    isinstance(source_ref, str) and source_ref.startswith(".sessions/"),
                    f"{where}: own_session должен ссылаться на .sessions/...",
                )

        difficulty = case.get("difficulty")
        check(
            difficulty in DIFFICULTIES,
            f"{where}: difficulty {difficulty!r} не из {sorted(DIFFICULTIES)}",
        )

        raw = case.get("raw")
        reference = case.get("reference")
        check(isinstance(raw, str) and raw.strip() != "", f"{where}: пустой raw")
        check(
            isinstance(reference, str) and reference.strip() != "",
            f"{where}: пустой reference",
        )
        if isinstance(raw, str) and isinstance(reference, str):
            check(
                raw.strip() != reference.strip(),
                f"{where}: raw совпадает с reference (нет работы редактору)",
            )

        modes = case.get("modes")
        if not isinstance(modes, dict):
            errors.append(f"{where}: modes должен быть объектом")
        else:
            check(
                set(MODES) <= set(modes),
                f"{where}: в modes нет ключей {sorted(set(MODES) - set(modes))}",
            )
            for mode in MODES:
                value = modes.get(mode)
                if value is not None and not isinstance(value, str):
                    errors.append(f"{where}: modes.{mode} должен быть строкой или null")
                if mode == "clean" and isinstance(value, str) and isinstance(reference, str):
                    check(
                        value.strip() == reference.strip(),
                        f"{where}: modes.clean должен совпадать с reference",
                    )
            if modes.get("clean") is None:
                errors.append(f"{where}: modes.clean не может быть null")

        for key in ("must_keep", "must_not_add"):
            value = case.get(key)
            if not isinstance(value, list):
                errors.append(f"{where}: {key} должен быть списком")
                continue
            for item in value:
                check(
                    isinstance(item, str) and item.strip() != "",
                    f"{where}: {key} содержит пустой/нестроковый элемент {item!r}",
                )

        if category in {"it_terms", "mixed_en"}:
            must_keep = case.get("must_keep")
            if not isinstance(must_keep, list) or not must_keep:
                errors.append(
                    f"{where}: must_keep не должен быть пустым для {category}"
                )

    for category in CATEGORIES:
        count = per_category[category]
        check(
            count >= MIN_PER_CATEGORY,
            f"категория {category}: {count} кейсов, требуется >= {MIN_PER_CATEGORY}",
        )

    check(
        own_session >= MIN_OWN_SESSION,
        f"source=own_session: {own_session}, требуется >= {MIN_OWN_SESSION}",
    )

    if errors:
        print(f"FAIL: {len(errors)} ошибок в {CASES_PATH}")
        for message in errors:
            print(f"  - {message}")
        return 1

    print(f"OK: {CASES_PATH}")
    print(f"  version: {data['version']}")
    print(f"  всего кейсов: {len(cases)} (минимум {MIN_TOTAL})")
    print(f"  own_session: {own_session} (минимум {MIN_OWN_SESSION})")
    print("  источники: " + ", ".join(f"{k}={v}" for k, v in sorted(per_source.items())))
    print("  по категориям:")
    for category in CATEGORIES:
        print(f"    {category:<16} {per_category[category]:>2}  (минимум {MIN_PER_CATEGORY})")
    null_modes = Counter(
        mode
        for case in cases
        if isinstance(case.get("modes"), dict)
        for mode in MODES
        if case["modes"].get(mode) is None
    )
    print(
        "  null-режимы: "
        + (", ".join(f"{m}={n}" for m, n in sorted(null_modes.items())) or "нет")
    )
    print("  все проверки пройдены")
    return 0


if __name__ == "__main__":
    sys.exit(main())
