"""Печать итоговой таблицы из experiments/results/v02_app.json."""

from __future__ import annotations

import json
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA = PROJECT_ROOT / "experiments" / "results" / "v02_app.json"


def main() -> int:
    data = json.loads(DATA.read_text(encoding="utf-8"))
    print(f"{'режим':<11}{'сред,с':>8}{'p95,с':>7}{'VRAM':>7}{'RAM':>7}{'chrF':>7}{'keep':>6}{'неизм':>7}{'фолбэк':>7}")
    for mode in ("raw", "clean", "natural", "polish", "developer"):
        item = data.get(mode)
        if not item:
            continue
        quality = item["quality"]
        print(
            f"{mode:<11}{item['mean_s']:>8.2f}{item['p95_s']:>7.2f}{item['vram_peak_gb']:>7.2f}"
            f"{item['ram_peak_gb']:>7.2f}{quality['chrf']:>7.3f}{quality['must_keep_recall']:>6.2f}"
            f"{item['unchanged_rate']:>7.2f}{item['fallback_rate']:>7.2f}"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
