"""Быстрый замер ресурсов модели без полного прогона.

Нужен, чтобы получить честные цифры VRAM/RAM/скорости для моделей, которые уже
прогнаны по датасету (у старых прогонов эти поля не сохранялись).

    python -m experiments.harness.measure --model .models/Qwen3-0.6B --backend chat
    python -m experiments.harness.measure --all   # все известные локальные

Пишет experiments/results/resources.json: {путь -> {disk_gb, vram_peak_gb, ...}}
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = THIS_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from experiments.harness.runner import (  # noqa: E402
    CACHE_DIR,
    ChatModel,
    MemorySampler,
    Seq2SeqModel,
    model_disk_bytes,
    clean_output,
)
from experiments.harness.prompts import messages  # noqa: E402

RESOURCES = PROJECT_ROOT / "experiments" / "results" / "resources.json"

PROBES = (
    ("clean", "ну короче слушай я тут на днях решил значит поднять свой локальный сервер в общем поставил себе убунту ну там настроил docker всё такое"),
    ("clean", "петя подними ветку на стейдже через кубернетес и проверь апи руками а то у меня цпу видит только"),
    ("natural", "вот такие вот дела в общем ну ладно надо ещё раз проверить всё это потому что как бы непонятно"),
)


def measure(model_path: str, backend: str, dtype: str) -> dict:
    sampler = MemorySampler()
    sampler.start()
    started = time.perf_counter()
    cls = ChatModel if backend == "chat" else Seq2SeqModel
    model = cls(model_path, "cuda", 256, None, dtype)
    load_s = time.perf_counter() - started
    model.generate(messages("clean", "detailed", PROBES[0][1], False))
    sampler.sample()
    times, tokens = [], []
    outputs = []
    for mode, text in PROBES:
        began = time.perf_counter()
        raw, _, out_tokens = model.generate(messages(mode, "detailed", text, False))
        times.append(time.perf_counter() - began)
        tokens.append(out_tokens)
        outputs.append(clean_output(raw)[:80])
    sampler.stop()
    del model
    try:
        import torch

        torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001
        pass
    result = {
        "model": model_path,
        "backend": backend,
        "dtype": dtype,
        "disk_gb": round(model_disk_bytes(model_path) / 1024**3, 2),
        "vram_peak_gb": round(sampler.vram_peak_bytes / 1024**3, 2),
        "ram_peak_gb": round(sampler.ram_peak_bytes / 1024**3, 2),
        "load_s": round(load_s, 2),
        "mean_s": round(sum(times) / len(times), 2),
        "tokens": tokens,
        "tok_per_s": round(sum(tokens) / sum(times), 1) if sum(times) else 0,
        "samples": outputs,
    }
    return result


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Замер ресурсов модели")
    parser.add_argument("--model", default=None)
    parser.add_argument("--backend", default="chat", choices=("chat", "seq2seq"))
    parser.add_argument("--dtype", default="auto")
    parser.add_argument("--all", action="store_true")
    parser.add_argument("--out", default=str(RESOURCES))
    args = parser.parse_args(argv)

    Path(CACHE_DIR).mkdir(parents=True, exist_ok=True)
    tasks: list[tuple[str, str]] = []
    if args.all:
        local = [
            (str(PROJECT_ROOT / ".models" / "Qwen3-0.6B"), "chat"),
            (str(PROJECT_ROOT / ".models" / "sage-fredt5-distilled-95m"), "seq2seq"),
            (str(PROJECT_ROOT / ".models" / "sage-fredt5-large"), "seq2seq"),
            (str(PROJECT_ROOT / ".models" / "ms" / "Qwen--Qwen3-1.7B"), "chat"),
            (str(PROJECT_ROOT / ".models" / "ms" / "google--gemma-3-1b-it"), "chat"),
            (str(PROJECT_ROOT / ".models" / "ms" / "Qwen--Qwen3-4B-Instruct-2507"), "chat"),
            (str(PROJECT_ROOT / ".models" / "ms" / "google--gemma-3-4b-it"), "chat"),
        ]
        tasks = [(path, backend) for path, backend in local if Path(path).exists()]
    elif args.model:
        tasks = [(args.model, args.backend)]
    else:
        parser.error("нужен --model или --all")

    out = Path(args.out)
    data = json.loads(out.read_text(encoding="utf-8")) if out.exists() else {}
    for path, backend in tasks:
        dtype = args.dtype if args.dtype != "auto" else ("bfloat16" if backend == "chat" else "float32")
        try:
            result = measure(path, backend, dtype)
        except Exception as exc:  # noqa: BLE001
            print(json.dumps({"model": path, "error": f"{type(exc).__name__}: {exc}"}, ensure_ascii=False))
            continue
        data[path] = result
        print(json.dumps(result, ensure_ascii=False))
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
