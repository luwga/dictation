"""Печатает результаты прогонов рядом, чтобы оценивать их глазами.

    python -m experiments.harness.review --mode clean --cases ordinary-01,it_terms-02
    python -m experiments.harness.review --mode natural --limit 5 --models qwen

Оценка качества в этом проекте — по рубрике (см. experiments/RUBRIC.md), и
читать результаты нужно рядом: исходник, каждый кандидат, эталон.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = THIS_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"
DATASET = PROJECT_ROOT / "experiments" / "dataset" / "cases.json"


def load_cases(path: Path) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    return {case["id"]: case for case in cases}


def read_runs(results_dir: Path) -> dict[str, dict[tuple[str, str], str]]:
    """model -> (case_id, mode) -> output"""
    runs: dict[str, dict[tuple[str, str], str]] = {}
    for path in sorted(results_dir.glob("*.jsonl")):
        if path.name.startswith("_"):
            continue
        model = path.stem
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line:
                continue
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("kind") == "model":
                model = f"{row['model']} [{row.get('prompt')}]"
                runs.setdefault(model, {})
            elif row.get("kind") == "run" and not row.get("error"):
                runs.setdefault(model, {})[(row["case_id"], row["mode"])] = row.get("output", "")
    return runs


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Показать результаты для оценки глазами")
    parser.add_argument("--mode", default="clean")
    parser.add_argument("--cases", default=None, help="id кейсов через запятую")
    parser.add_argument("--category", default=None)
    parser.add_argument("--models", default=None, help="подстрока имени файла результата")
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--results", default=str(RESULTS_DIR))
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--full", action="store_true", help="не обрезать длинные тексты")
    args = parser.parse_args(argv)

    cases = load_cases(Path(args.dataset))
    runs = read_runs(Path(args.results))
    if args.models:
        needle = args.models.lower()
        runs = {name: value for name, value in runs.items() if needle in name.lower()}

    wanted = [item.strip() for item in args.cases.split(",")] if args.cases else None
    selected = [
        case for case_id, case in cases.items()
        if (wanted is None or case_id in wanted)
        and (args.category is None or case.get("category") == args.category)
    ]
    selected.sort(key=lambda case: (case.get("category", ""), case["id"]))
    if args.limit:
        selected = selected[: args.limit]

    width = 1000 if args.full else 320

    def cut(text: str) -> str:
        text = " ".join((text or "").split())
        return text if len(text) <= width else text[: width - 1] + "…"

    for case in selected:
        key = (case["id"], args.mode)
        expected = (case.get("modes") or {}).get(args.mode) or ""
        print("=" * 110)
        print(f"{case['id']}  [{case.get('category')}]  режим={args.mode}  ({case.get('difficulty')})")
        print(f"ИСХОДНИК : {cut(case['raw'])}")
        print(f"ЭТАЛОН   : {cut(expected) if expected else '(режим не задан для кейса)'}")
        for model, table in runs.items():
            if key not in table:
                continue
            print(f"{model[:44]:<44}: {cut(table[key])}")
        if case.get("must_keep"):
            print(f"ДОЛЖНО ВЫЖИТЬ: {', '.join(case['must_keep'])}")
        if case.get("must_not_add"):
            print(f"НЕЛЬЗЯ ДОБАВЛЯТЬ: {', '.join(case['must_not_add'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
