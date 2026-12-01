"""Замеры уже интегрированных режимов: время, VRAM, RAM и качество.

Это не эксперимент над моделями, а проверка того, что реально делает
приложение: тот же `Engine._process_text`, те же промпты, та же конфигурация.

    python -m tools.bench_v02
    python -m tools.bench_v02 --modes natural,polish --limit 20

Результат: experiments/results/v02_app.json и таблица в консоли.
"""

from __future__ import annotations

import argparse
import json
import queue
import statistics
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

import dictation as d  # noqa: E402
from experiments.harness import metrics as M  # noqa: E402
from experiments.harness.runner import MemorySampler  # noqa: E402

CASES = PROJECT_ROOT / "experiments" / "dataset" / "cases.json"
OUT = PROJECT_ROOT / "experiments" / "results" / "v02_app.json"


def load_cases(limit: int | None) -> list[dict]:
    if not CASES.exists():
        raise SystemExit(f"нет датасета: {CASES}")
    data = json.loads(CASES.read_text(encoding="utf-8"))
    cases = data["cases"]
    return cases[:limit] if limit else cases


def make_engine(mode: str) -> d.Engine:
    settings = d.Settings()
    settings.mode = mode
    settings.lang = "ru"
    d.set_language("ru")
    engine = d.Engine(settings, queue.Queue())
    settings.corrector_enabled = True
    engine.corrector = d.make_corrector(settings)
    return engine


def run_mode(mode: str, cases: list[dict]) -> dict:
    engine = make_engine(mode)
    sampler = MemorySampler()
    sampler.start()
    load_started = time.perf_counter()
    if mode in d.LLM_MODES:
        engine._editor().ensure_loaded()
    load_s = time.perf_counter() - load_started
    sampler.sample()

    times: list[float] = []
    rows: list[dict] = []
    unchanged = 0
    fallbacks = 0
    for case in cases:
        started = time.perf_counter()
        result = engine._process_text(case["raw"])
        elapsed = time.perf_counter() - started
        times.append(elapsed)
        if not engine._last_info.get("changed", False):
            unchanged += 1
        if engine._last_info.get("fallback", False):
            fallbacks += 1
        metric = M.compute(case, result, case["raw"])
        rows.append(
            {
                "case_id": case["id"],
                "category": case.get("category"),
                "seconds": round(elapsed, 3),
                "chars": len(result),
                "output": result,
                "metrics": metric,
            }
        )
    sampler.stop()

    aggregate = M.aggregate(
        [{"metrics": row["metrics"], "mode": mode, "wall_s": row["seconds"],
          "tok_per_s": 0, "category": row.get("category")} for row in rows]
    )["overall"]

    chars = sum(row["chars"] for row in rows)
    summary = {
        "mode": mode,
        "engine": "SAGE-95M" if mode in ("clean",) else ("Qwen3-1.7B" if mode in d.LLM_MODES else "none"),
        "runs": len(rows),
        "load_s": round(load_s, 2),
        "mean_s": round(statistics.mean(times), 3),
        "median_s": round(statistics.median(times), 3),
        "p95_s": round(sorted(times)[max(0, int(len(times) * 0.95) - 1)], 3),
        "max_s": round(max(times), 3),
        "chars_per_s": round(chars / max(1e-6, sum(times)), 0),
        "unchanged_rate": round(unchanged / max(1, len(rows)), 3),
        "fallback_rate": round(fallbacks / max(1, len(rows)), 3),
        "vram_peak_gb": round(sampler.vram_peak_bytes / 1024**3, 2),
        "ram_peak_gb": round(sampler.ram_peak_bytes / 1024**3, 2),
        "quality": {
            key: aggregate.get(key)
            for key in (
                "must_keep_recall", "forbidden_total", "numbers_added_total",
                "new_word_ratio", "dropped_word_ratio", "chrf",
                "starts_upper_rate", "unchanged_rate",
            )
        },
        "cases": rows,
    }
    engine.unload_editor()
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Замеры режимов приложения")
    parser.add_argument("--modes", default=",".join(d.MODES))
    parser.add_argument("--limit", type=int, default=None)
    parser.add_argument("--out", default=str(OUT))
    args = parser.parse_args(argv)

    cases = load_cases(args.limit)
    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip() in d.MODES]
    results = []
    for mode in modes:
        summary = run_mode(mode, cases)
        results.append(summary)
        quality = summary["quality"]
        print(
            f"{mode:<10} {summary['engine']:<11} "
            f"сред. {summary['mean_s']:>5.2f} с  p95 {summary['p95_s']:>5.2f}  "
            f"VRAM {summary['vram_peak_gb']:>5.2f} ГБ  RAM {summary['ram_peak_gb']:>5.2f} ГБ  "
            f"chrF {quality['chrf']:.3f}  keep {quality['must_keep_recall']:.2f}",
            flush=True,
        )

    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    previous = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    previous.update({item["mode"]: item for item in results})
    out.write_text(json.dumps(previous, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"-> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
