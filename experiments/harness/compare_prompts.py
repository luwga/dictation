"""Сравнение вариантов промпта на одном и том же подмножестве кейсов.

    python -m experiments.harness.compare_prompts \
        --files qwen3-1.7b__chat__detailed.jsonl,qwen3-1.7b__chat__short.jsonl,qwen3-1.7b__chat__strict.jsonl

Без этого сравнение нечестное: у вариантов промпта разное число кейсов.
Здесь метрики считаются только по общим кейсам (пересечение по id).
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = THIS_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from experiments.harness import metrics as M  # noqa: E402

RESULTS = PROJECT_ROOT / "experiments" / "results"
DATASET = PROJECT_ROOT / "experiments" / "dataset" / "cases.json"


def load_cases() -> dict[str, dict]:
    data = json.loads(DATASET.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    return {case["id"]: case for case in cases}


def read_runs(path: Path) -> list[dict]:
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        if row.get("kind") == "run" and not row.get("error"):
            rows.append(row)
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сравнение промптов на общем подмножестве")
    parser.add_argument("--files", required=True)
    parser.add_argument("--results", default=str(RESULTS))
    args = parser.parse_args(argv)

    cases = load_cases()
    tables = {}
    for name in args.files.split(","):
        path = Path(args.results) / name.strip()
        if not path.exists():
            print(f"нет файла: {path}", file=sys.stderr)
            continue
        runs = read_runs(path)
        tables[path.stem] = {(row["case_id"], row["mode"]): row for row in runs}

    if not tables:
        return 2
    common_cases = set.intersection(*({key[0] for key in table} for table in tables.values()))
    common = {(case_id, mode) for case_id, mode in next(iter(tables.values())) if case_id in common_cases}
    print(f"общих кейсов: {len(common_cases)}, пар (кейс, режим): {len(common)}")
    header = f"{'вариант':<34}{'runs':>5}{'keep':>7}{'forb':>6}{'num+':>6}{'new':>7}{'chrF':>7}{'upper':>7}{'same':>6}{'s':>6}{'t/s':>6}"
    print(header)
    print("-" * len(header))
    for name, table in tables.items():
        metrics = []
        for key in common:
            if key not in table:
                continue
            case = cases.get(key[0])
            if case is None:
                continue
            metric = M.compute(case, table[key].get("output", ""), case["raw"])
            metric["mode"] = key[1]
            metric["wall_s"] = table[key].get("wall_s", 0)
            metric["tok_per_s"] = table[key].get("tok_per_s", 0)
            metrics.append(metric)
        summary = M.aggregate([{"metrics": m, "mode": m["mode"], "wall_s": m["wall_s"], "tok_per_s": m["tok_per_s"]} for m in metrics])
        overall = summary.get("overall") or {}
        if not overall:
            continue
        print(
            f"{name:<34}{overall['runs']:>5}{overall['must_keep_recall']:>7.2f}{overall['forbidden_total']:>6}"
            f"{overall['numbers_added_total']:>6}{overall['new_word_ratio']:>7.2f}{overall['chrf']:>7.3f}"
            f"{overall['starts_upper_rate']:>7.2f}{overall['unchanged_rate']:>6.2f}"
            f"{overall['wall_s_mean']:>6.2f}{overall['tok_per_s_mean']:>6.0f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
