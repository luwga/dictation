"""Считает метрики по сохранённым прогонам и собирает сводку.

    python -m experiments.harness.score
    python -m experiments.harness.score --results experiments/results --out experiments/results/aggregate.json

Пишет:
- experiments/results/scored/<источник>.jsonl — прогоны с метриками;
- experiments/results/aggregate.json        — сводка по моделям/режимам/категориям;
- experiments/results/summary.csv           — плоская таблица для сравнения.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = THIS_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from experiments.harness import metrics as M  # noqa: E402

RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"
DATASET = PROJECT_ROOT / "experiments" / "dataset" / "cases.json"

CSV_FIELDS = (
    "model",
    "backend",
    "prompt",
    "runs",
    "must_keep_recall",
    "must_keep_recall_exact",
    "forbidden_total",
    "runs_with_forbidden",
    "numbers_added_total",
    "latin_lost_total",
    "code_lost_total",
    "new_word_ratio",
    "dropped_word_ratio",
    "len_vs_raw",
    "len_vs_ref",
    "fillers_raw",
    "fillers_out",
    "has_terminal_punct_rate",
    "chrf",
    "ref_similarity",
    "empty_rate",
    "meta_rate",
    "unchanged_rate",
    "wall_s_mean",
    "tok_per_s_mean",
)


def load_cases(path: Path) -> dict[str, dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    return {case["id"]: case for case in cases}


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except ValueError:
            continue
    return rows


def score_file(
    path: Path, cases: dict[str, dict[str, Any]], out_dir: Path, terms=None
) -> dict[str, Any]:
    rows = read_jsonl(path)
    meta = next((row for row in rows if row.get("kind") == "model"), None)
    errors = [row for row in rows if row.get("kind") == "load_error"]
    summary_meta = next((row for row in rows if row.get("kind") == "summary"), None)
    runs = [row for row in rows if row.get("kind") == "run" and not row.get("error")]

    scored: list[dict[str, Any]] = []
    for row in runs:
        case = cases.get(row["case_id"])
        if case is None:
            continue
        output = row.get("output", "")
        if terms is not None:
            # Как в приложении: словарь терминов возвращает латиницу после модели.
            output = terms(output)
        metric = M.compute(case, output, case["raw"])
        metric["mode"] = row["mode"]
        scored.append({**row, "output": output, "metrics": metric})

    name = path.stem + ("+terms" if terms is not None else "")
    out_dir.mkdir(parents=True, exist_ok=True)
    scored_path = out_dir / (name + ".jsonl")
    with scored_path.open("w", encoding="utf-8") as handle:
        for row in scored:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = M.aggregate(scored)
    head = {
        "source": name + ".jsonl",
        "model": (meta or {}).get("model", path.stem) + ("+terms" if terms is not None else ""),
        "backend": (meta or {}).get("backend", "chat"),
        "prompt": (meta or {}).get("prompt", path.stem.split("__")[-1]),
        "load_s": (meta or {}).get("load_s"),
        "disk_bytes": (meta or {}).get("disk_bytes"),
        "max_new_tokens": (meta or {}).get("max_new_tokens"),
        "vram_peak_bytes": (summary_meta or {}).get("vram_peak_bytes"),
        "ram_peak_bytes": (summary_meta or {}).get("ram_peak_bytes"),
        "load_errors": [error.get("error") for error in errors],
        **summary,
    }
    return head


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Метрики по прогонам")
    parser.add_argument("--results", default=str(RESULTS_DIR))
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--out", default=None)
    parser.add_argument(
        "--apply-terms",
        action="store_true",
        help="дополнительно посчитать варианты с словарём терминов (как в приложении)",
    )
    args = parser.parse_args(argv)

    results_dir = Path(args.results)
    cases = load_cases(Path(args.dataset))
    files = sorted(results_dir.glob("*.jsonl"))
    files = [path for path in files if not path.name.startswith("_")]
    if not files:
        print("Прогонов нет", file=sys.stderr)
        return 2

    glossary = None
    if args.apply_terms:
        from dictation import TERMS_FILE, USER_TERMS_FILE, TermGlossary

        glossary = TermGlossary(TERMS_FILE, USER_TERMS_FILE).apply

    heads = []
    for path in files:
        head = score_file(path, cases, results_dir / "scored")
        if head["overall"]:
            heads.append(head)
        if glossary is not None and not path.stem.endswith("+terms"):
            extra = score_file(path, cases, results_dir / "scored", glossary)
            if extra["overall"]:
                heads.append(extra)

    aggregate_path = Path(args.out) if args.out else results_dir / "aggregate.json"
    aggregate_path.write_text(json.dumps(heads, ensure_ascii=False, indent=2), encoding="utf-8")

    csv_path = results_dir / "summary.csv"
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS, extrasaction="ignore")
        writer.writeheader()
        for head in heads:
            row = {key: head.get(key) for key in CSV_FIELDS}
            row["model"] = head["model"]
            row["backend"] = head["backend"]
            row["prompt"] = head["prompt"]
            row.update({key: head["overall"].get(key) for key in CSV_FIELDS if key in head["overall"]})
            writer.writerow(row)

    print(f"файлов: {len(files)}, сводок: {len(heads)}")
    print(f"-> {aggregate_path}")
    print(f"-> {csv_path}")
    for head in heads:
        overall = head["overall"]
        print(
            f"{head['model'][:44]:<44} {head['prompt']:<9} runs={overall['runs']:>4} "
            f"keep={overall['must_keep_recall']:.2f} forb={overall['forbidden_total']:>3} "
            f"num+={overall['numbers_added_total']:>3} new={overall['new_word_ratio']:.2f} "
            f"chrF={overall['chrf']:.3f} {overall['tok_per_s_mean']:.0f}t/s"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
