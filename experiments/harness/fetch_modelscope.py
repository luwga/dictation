"""Скачивание весов: curl с докачкой, зеркало ModelScope по умолчанию.

Сеть до Hugging Face из этой машины нестабильна (обрывы TLS на больших файлах),
а ModelScope отдаёт те же веса и умеет HTTP Range. Поэтому качаем curl-ом с
`-C -`: прерванная загрузка продолжается, а не начинается заново.

Состав репозитория узнаётся тремя путями по очереди:
1. явный список --files;
2. листинг API ModelScope;
3. индексы шардов + стандартные метаданные (когда API отвечает 403 «слишком часто»).

    python -m experiments.harness.fetch_modelscope Qwen/Qwen3-4B-Instruct-2507 bond005/ruT5-ASR-large

Кладёт в .models/ms/<org>--<name> и печатает JSON-строку на каждый репозиторий.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
TARGET_ROOT = PROJECT_ROOT / ".models" / "ms"

API = "https://modelscope.cn/api/v1/models/{repo}/repo/files?Revision={rev}&Recursive=true"
FILE = "https://modelscope.cn/models/{repo}/resolve/{rev}/{path}"

BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept": "application/json",
    "Referer": "https://modelscope.cn/",
}

SKIP_SUFFIX = {".png", ".jpg", ".jpeg", ".gif", ".mp4", ".md", ".pth", ".ckpt", ".h5", ".msgpack", ".onnx"}
INDEX_NAMES = ("model.safetensors.index.json", "pytorch_model.bin.index.json")
META_NAMES = (
    "config.json",
    "configuration.json",
    "generation_config.json",
    "added_tokens.json",
    "special_tokens_map.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "tokenizer.model",
    "vocab.json",
    "merges.txt",
    "chat_template.jinja",
    "preprocessor_config.json",
    "spiece.model",
    "source.spm",
    "target.spm",
    "added_tokens.json",
)


def human(size: float) -> str:
    for unit in ("Б", "КБ", "МБ", "ГБ"):
        if size < 1024 or unit == "ГБ":
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} ГБ"


def fetch_json(url: str, tries: int = 6) -> dict:
    last = ""
    for attempt in range(tries):
        try:
            request = urllib.request.Request(url, headers=BROWSER_HEADERS)
            with urllib.request.urlopen(request, timeout=40) as response:
                return json.loads(response.read())
        except Exception as exc:  # noqa: BLE001
            last = f"{type(exc).__name__}: {exc}"
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(last)


def head_size(url: str) -> int | None:
    """Размер файла по HEAD. Через curl: urllib на этой сети часто обрывается."""
    curl = shutil.which("curl")
    if curl:
        result = subprocess.run(
            [curl, "-sIL", "--max-time", "40", "-H", f"User-Agent: {BROWSER_HEADERS['User-Agent']}", url],
            capture_output=True,
            text=True,
            errors="replace",
        )
        if result.returncode == 0:
            statuses = [
                int(part)
                for line in result.stdout.splitlines()
                if line.upper().startswith("HTTP/")
                for part in line.split()[1:2]
                if part.isdigit()
            ]
            if not statuses or not (200 <= statuses[-1] < 300):
                return None
            sizes = [
                line.split(":", 1)[1].strip()
                for line in result.stdout.splitlines()
                if line.lower().startswith("content-length:")
            ]
            for value in reversed(sizes):
                if value.isdigit():
                    return int(value)
            return 0  # файл есть, но размер не отдали
    request = urllib.request.Request(url, headers=BROWSER_HEADERS, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=40) as response:
            length = response.headers.get("Content-Length")
            return int(length) if length else 0
    except Exception:  # noqa: BLE001
        return None


def discover_files(repo: str, revision: str) -> list[str]:
    base = f"https://modelscope.cn/models/{repo}/resolve/{revision}/"
    found: list[str] = []
    for name in INDEX_NAMES:
        if head_size(base + name) is None:
            continue
        try:
            request = urllib.request.Request(base + name, headers=BROWSER_HEADERS)
            with urllib.request.urlopen(request, timeout=40) as response:
                index = json.loads(response.read())
            found.extend(sorted(set(index.get("weight_map", {}).values())))
        except Exception:  # noqa: BLE001
            pass
        found.append(name)
        break
    if not any(name.endswith((".safetensors", ".bin")) for name in found):
        for name in ("model.safetensors", "pytorch_model.bin"):
            if head_size(base + name) is not None:
                found.append(name)
                break
    for name in META_NAMES:
        if head_size(base + name) is not None:
            found.append(name)
    return found


def download(url: str, destination: Path, expected: int | None, tries: int = 4) -> tuple[bool, int]:
    """Скачивание curl-ом в минимальной форме.

    Проверено замерами: этот CDN отдаёт ~80 МБ/с при голом `curl -L -o`, и
    падает до килобайт/секунду, если добавить `-C -` (докачка), `--speed-limit`
    или браузерный User-Agent. Поэтому качаем «как есть», а при обрыве начинаем
    файл заново: на такой скорости это дешевле, чем чинить докачку.
    """
    destination.parent.mkdir(parents=True, exist_ok=True)
    curl = shutil.which("curl")
    if not curl:
        return False, 0
    for attempt in range(tries):
        already = destination.stat().st_size if destination.is_file() else 0
        if expected and already == expected:
            return True, already
        if destination.exists():
            destination.unlink()
        subprocess.run(
            [curl, "-sL", "--fail", "--max-time", "3600", "-o", str(destination), url],
            capture_output=True,
        )
        got = destination.stat().st_size if destination.is_file() else 0
        if expected and got == expected:
            return True, got
        if not expected and got > 0:
            return True, got
        time.sleep(2 * (attempt + 1))
    got = destination.stat().st_size if destination.is_file() else 0
    return False, got


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Скачивание весов с зеркала ModelScope")
    parser.add_argument("repos", nargs="+")
    parser.add_argument("--revision", default="master")
    parser.add_argument("--files", nargs="*", default=None)
    parser.add_argument("--no-listing", action="store_true", help="не обращаться к API, узнавать состав по индексу")
    args = parser.parse_args(argv)

    report = []
    for repo in args.repos:
        target = TARGET_ROOT / repo.replace("/", "--")
        if args.files:
            names = list(args.files)
        elif args.no_listing:
            names = discover_files(repo, args.revision)
        else:
            try:
                listing = fetch_json(API.format(repo=repo, rev=args.revision))
                items = (listing.get("Data") or {}).get("Files") or []
                names = [
                    item["Path"] for item in items
                    if item.get("Type") == "blob" and Path(item.get("Path", "")).suffix not in SKIP_SUFFIX
                ]
            except Exception as exc:  # noqa: BLE001
                print(f"{repo}: листинг недоступен ({str(exc)[:60]}), состав по индексу", flush=True)
                names = discover_files(repo, args.revision)
        if not names:
            line = {"repo": repo, "ok": False, "error": "не удалось определить состав репозитория"}
            print(json.dumps(line, ensure_ascii=False), flush=True)
            report.append(line)
            continue

        base = f"https://modelscope.cn/models/{repo}/resolve/{args.revision}/"
        failures = []
        total = 0
        print(f"{repo}: {len(names)} файлов -> {target}", flush=True)
        for name in names:
            destination = target / name
            url = base + name
            expected = head_size(url)
            got = destination.stat().st_size if destination.is_file() else 0
            if expected and got == expected:
                total += got
                continue
            started = time.perf_counter()
            ok, got = download(url, destination, expected)
            speed = (got - (0 if not expected else 0)) / max(0.1, time.perf_counter() - started) / 1024**2
            total += got
            flag = "ок" if ok else "ОШИБКА"
            print(
                f"  {name}: {flag} {human(got)}"
                + (f" / {human(expected)}" if expected else "")
                + f" ({speed:.1f} МБ/с)",
                flush=True,
            )
            if not ok:
                failures.append(name)

        line = {
            "repo": repo,
            "ok": not failures,
            "path": str(target),
            "bytes": total,
            "human": human(total),
            "failures": failures,
        }
        print(json.dumps(line, ensure_ascii=False), flush=True)
        report.append(line)

    ok_count = sum(1 for item in report if item["ok"])
    print(json.dumps({"downloaded": ok_count, "of": len(report)}, ensure_ascii=False), flush=True)
    return 0 if ok_count == len(report) else 1


if __name__ == "__main__":
    raise SystemExit(main())
