"""Печатает сравнительные таблицы из aggregate.json (и CSV для отчёта).

    python -m experiments.harness.report_table
    python -m experiments.harness.report_table --json   # машиночитаемо
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
AGGREGATE = PROJECT_ROOT / "experiments" / "results" / "aggregate.json"

COLUMNS = (
    ("keep", "must_keep_recall", "{:.2f}"),
    ("keep=", "must_keep_recall_exact", "{:.2f}"),
    ("forb", "forbidden_total", "{:.0f}"),
    ("num+", "numbers_added_total", "{:.0f}"),
    ("new", "new_word_ratio", "{:.2f}"),
    ("drop", "dropped_word_ratio", "{:.2f}"),
    ("chrF", "chrf", "{:.3f}"),
    ("upper", "starts_upper_rate", "{:.2f}"),
    ("trans", "translated_rate", "{:.2f}"),
    ("same", "unchanged_rate", "{:.2f}"),
    ("s", "wall_s_mean", "{:.2f}"),
    ("t/s", "tok_per_s_mean", "{:.0f}"),
)

RESOURCE_COLUMNS = (
    ("диск,ГБ", "disk_bytes", "gb"),
    ("VRAM,ГБ", "vram_peak_bytes", "gb"),
    ("RAM,ГБ", "ram_peak_bytes", "gb"),
    ("загрузка,с", "load_s", "raw"),
)


def _value(source: dict, key: str, unit: str) -> str:
    value = source.get(key)
    if value is None:
        return "—"
    if unit == "gb":
        return f"{value / 1024**3:.2f}"
    return f"{value:.1f}" if isinstance(value, float) else str(value)


def name_of(head: dict) -> str:
    return f"{Path(head['model']).name}/{head['prompt']}"


def row_values(summary: dict) -> list[str]:
    return [template.format(summary.get(key, 0) or 0) for _, key, template in COLUMNS]


def header_line() -> str:
    return f"{'модель':<40}" + "".join(f"{label:>7}" for label, _, _ in COLUMNS)


def load_resources() -> dict[str, dict]:
    """Замеры measure.py, если у прогона нет summary-строки с пиками."""
    path = PROJECT_ROOT / "experiments" / "results" / "resources.json"
    if not path.exists():
        return {}
    data = json.loads(path.read_text(encoding="utf-8"))
    normalized = {}
    for key, value in data.items():
        normalized[str(Path(key.replace("\\", "/"))).lower()] = value
    return normalized


def resources_for(head: dict, resources: dict[str, dict]) -> dict:
    if head.get("vram_peak_bytes"):
        return head
    name = str(head.get("model", "")).replace("+terms", "")
    key = str(Path(name.replace("\\", "/"))).lower()
    found = resources.get(key)
    if not found:
        return head
    merged = dict(head)
    merged["vram_peak_bytes"] = int(found.get("vram_peak_gb", 0) * 1024**3) or None
    merged["ram_peak_bytes"] = int(found.get("ram_peak_gb", 0) * 1024**3) or None
    merged["disk_bytes"] = merged.get("disk_bytes") or int(found.get("disk_gb", 0) * 1024**3)
    return merged


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Сводные таблицы результатов")
    parser.add_argument("--aggregate", default=str(AGGREGATE))
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--modes", action="store_true", help="разбивка по режимам")
    parser.add_argument("--resources", action="store_true", help="диск, VRAM, RAM, время загрузки")
    args = parser.parse_args(argv)

    heads = json.loads(Path(args.aggregate).read_text(encoding="utf-8"))
    if args.json:
        print(json.dumps(heads, ensure_ascii=False, indent=2))
        return 0

    print(header_line())
    print("-" * len(header_line()))
    for head in heads:
        overall = head.get("overall") or {}
        if not overall:
            continue
        print(f"{name_of(head):<40}" + "".join(f"{value:>7}" for value in row_values(overall)))

    if args.resources:
        resources = load_resources()
        print()
        header = f"{'модель':<40}" + "".join(f"{label:>11}" for label, _, _ in RESOURCE_COLUMNS)
        print(header)
        print("-" * len(header))
        for raw_head in heads:
            if not raw_head.get("overall"):
                continue
            head = resources_for(raw_head, resources)
            cells = "".join(f"{_value(head, key, unit):>11}" for _, key, unit in RESOURCE_COLUMNS)
            print(f"{name_of(head):<40}{cells}")

    if args.modes:
        modes = sorted({mode for head in heads for mode in (head.get("by_mode") or {})})
        for mode in modes:
            print()
            print(f"== режим {mode}")
            print(header_line())
            for head in heads:
                summary = (head.get("by_mode") or {}).get(mode)
                if not summary:
                    continue
                print(f"{name_of(head):<40}" + "".join(f"{value:>7}" for value in row_values(summary)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
