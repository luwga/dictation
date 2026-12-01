"""Скачивает веса кандидатов по одному, с повторами и проверкой размера.

    python -m experiments.harness.fetch Qwen/Qwen3-1.7B Qwen/Qwen3-4B-Instruct-2507

Запись идёт в общий HF-кэш проекта (.hf-cache), поэтому повторный запуск
ничего не перекачивает.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CACHE_DIR = PROJECT_ROOT / ".hf-cache"


def human(size: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ", "ТБ"):
        if size < 1024 or unit == "ТБ":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} ТБ"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Скачать веса моделей-кандидатов")
    parser.add_argument("repos", nargs="+")
    parser.add_argument("--retries", type=int, default=4)
    parser.add_argument("--allow-patterns", nargs="*", default=None)
    args = parser.parse_args(argv)

    os.environ.setdefault("HF_HOME", str(CACHE_DIR))
    os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "180")
    os.environ.setdefault("HF_HUB_ENABLE_HF_TRANSFER", "0")

    from huggingface_hub import snapshot_download

    report = []
    for repo in args.repos:
        started = time.perf_counter()
        last_error = ""
        for attempt in range(1, args.retries + 1):
            try:
                path = snapshot_download(
                    repo,
                    allow_patterns=args.allow_patterns or None,
                    ignore_patterns=["*.pth", "*.ckpt", "*.h5", "*.msgpack", "*.onnx", "original/*"],
                )
                size = sum(item.stat().st_size for item in Path(path).rglob("*") if item.is_file())
                took = time.perf_counter() - started
                line = {
                    "repo": repo,
                    "ok": True,
                    "path": path,
                    "bytes": size,
                    "human": human(size),
                    "seconds": round(took, 1),
                    "attempts": attempt,
                }
                print(json.dumps(line, ensure_ascii=False), flush=True)
                report.append(line)
                last_error = ""
                break
            except Exception as exc:  # noqa: BLE001
                last_error = f"{type(exc).__name__}: {exc}"
                print(f"  {repo}: попытка {attempt} не удалась: {last_error[:160]}", flush=True)
                if attempt < args.retries:
                    time.sleep(5 * attempt)
        if last_error:
            line = {"repo": repo, "ok": False, "error": last_error}
            print(json.dumps(line, ensure_ascii=False), flush=True)
            report.append(line)

    print(json.dumps({"fetched": report}, ensure_ascii=False), flush=True)
    return 0 if all(item["ok"] for item in report) else 1


if __name__ == "__main__":
    raise SystemExit(main())
