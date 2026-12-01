"""Сводка по категориям: где какая модель ломается сильнее всего."""

from __future__ import annotations

import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
AGGREGATE = PROJECT_ROOT / "experiments" / "results" / "aggregate.json"


def main() -> int:
    heads = json.loads(AGGREGATE.read_text(encoding="utf-8"))
    heads = [head for head in heads if head.get("overall")]
    for head in heads:
        name = Path(head["model"]).name
        categories = head.get("by_category") or {}
        if not categories:
            continue
        print(f"\n== {name}  (chrF / keep / new / drop по категориям)")
        for category in sorted(categories):
            summary = categories[category]
            print(
                f"  {category:<16} chrF={summary['chrf']:.3f}  keep={summary['must_keep_recall']:.2f}"
                f"  new={summary['new_word_ratio']:.2f}  drop={summary['dropped_word_ratio']:.2f}"
                f"  same={summary['unchanged_rate']:.2f}"
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
