"""Выдержка примеров для отчёта: исходник, эталон и ответы конкретных конфигураций."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
RESULTS = PROJECT_ROOT / "experiments" / "results"
DATASET = PROJECT_ROOT / "experiments" / "dataset" / "cases.json"

SHOW = (
    ("it_terms-01", "clean", (
        "sage95-terms__seq2seq__clean.jsonl",
        "qwen3-1.7b__chat__short.jsonl",
        "qwen3-4b__chat__detailed.jsonl",
        "gemma-3-1b__chat__detailed.jsonl",
    )),
    ("asr_errors-02", "clean", (
        "sage95-terms__seq2seq__clean.jsonl",
        "qwen3-1.7b__chat__short.jsonl",
        "qwen3-4b__chat__detailed.jsonl",
        "sage95__seq2seq__clean.jsonl",
    )),
    ("filler_words-01", "natural", (
        "qwen3-1.7b__chat__detailed.jsonl",
        "qwen3-4b__chat__detailed.jsonl",
        "qwen3-0.6b__chat__detailed.jsonl",
        "gemma-3-1b__chat__detailed.jsonl",
    )),
    ("it_terms-01", "developer", (
        "qwen3-1.7b__chat__short.jsonl",
        "qwen3-4b__chat__detailed.jsonl",
        "qwen3-0.6b__chat__detailed.jsonl",
    )),
)


def load_outputs(path: str) -> dict[tuple[str, str], str]:
    target = RESULTS / path
    table: dict[tuple[str, str], str] = {}
    if not target.exists():
        return table
    for line in target.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        row = json.loads(line)
        if row.get("kind") == "run" and not row.get("error"):
            table[(row["case_id"], row["mode"])] = row.get("output", "")
    return table


def main() -> int:
    cases = {case["id"]: case for case in json.loads(DATASET.read_text(encoding="utf-8"))["cases"]}
    for case_id, mode, files in SHOW:
        case = cases[case_id]
        print("=" * 100)
        print(f"{case_id} / {mode}")
        print(f"  ИСХОДНИК: {case['raw']}")
        print(f"  ЭТАЛОН  : {(case.get('modes') or {}).get(mode) or case['reference']}")
        for name in files:
            outputs = load_outputs(name)
            text = outputs.get((case_id, mode))
            label = name.replace(".jsonl", "")
            print(f"  {label:<34}: {text if text is not None else '(нет прогона)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
