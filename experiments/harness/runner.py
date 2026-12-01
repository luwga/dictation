"""Прогон одной модели по датасету с замерами времени и памяти.

Каждая модель — отдельный процесс: так RAM и VRAM освобождаются полностью и
замеры не тянутся от предыдущей модели.

Пример:
    python -m experiments.harness.runner --model Qwen/Qwen3-1.7B \
        --cases experiments/dataset/cases.json --modes clean,natural \
        --prompt detailed --out experiments/results/qwen3-1.7b__detailed.jsonl

Формат вывода — JSONL: первая строка метаданные модели, дальше по строке на
каждую генерацию. Файл дописывается, поэтому прогон можно продолжить после
сбоя: уже сделанные пары (case, mode, prompt) пропускаются.
"""

from __future__ import annotations

import argparse
import gc
import json
import os
import re
import statistics
import sys
import threading
import time
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = THIS_DIR.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from experiments.harness.prompts import PROMPT_VARIANTS, messages  # noqa: E402

RESULTS_DIR = PROJECT_ROOT / "experiments" / "results"
CACHE_DIR = PROJECT_ROOT / ".hf-cache"

# Русские модели лучше держать на GPU, но при OOM даём честный отказ, а не
# тихое падение.
DEFAULT_MAX_NEW_TOKENS = 512


class MemorySampler:
    """Пиковый расход: VRAM с видеокарты и RSS процесса, опрос ~20 раз в секунду."""

    def __init__(self) -> None:
        self.vram_peak_bytes = 0
        self.ram_peak_bytes = 0
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._psutil = None
        try:
            import psutil

            self._psutil = psutil
        except Exception:
            pass
        self._torch = None
        try:
            import torch

            self._torch = torch
        except Exception:
            pass

    def _current_vram(self) -> int:
        if self._torch is None or not self._torch.cuda.is_available():
            return 0
        try:
            free, total = self._torch.cuda.mem_get_info()
            return int(total - free)
        except Exception:
            return 0

    def _current_ram(self) -> int:
        if self._psutil is None:
            return 0
        try:
            return int(self._psutil.Process().memory_info().rss)
        except Exception:
            return 0

    def sample(self) -> None:
        self.vram_peak_bytes = max(self.vram_peak_bytes, self._current_vram())
        self.ram_peak_bytes = max(self.ram_peak_bytes, self._current_ram())

    def _loop(self) -> None:
        while not self._stop.wait(0.05):
            self.sample()

    def start(self) -> None:
        self.sample()
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="mem", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=1.0)
            self._thread = None
        self.sample()


def model_disk_bytes(repo: str) -> int:
    """Размер весов: для локальной папки — сумма файлов, для репозитория — кэш HF."""
    local = Path(repo)
    if local.is_dir():
        total = 0
        for path in local.rglob("*"):
            if path.is_file() and path.suffix in {".safetensors", ".bin", ".gguf", ".pt", ".pth"}:
                total += path.stat().st_size
        return total
    for root in {CACHE_DIR, Path(os.environ.get("HF_HOME", CACHE_DIR))}:
        hub = root / "hub"
        if not hub.exists():
            continue
        slug = "models--" + repo.replace("/", "--")
        target = hub / slug
        if not target.exists():
            continue
        total = 0
        for path in target.rglob("*"):
            if not path.is_file():
                continue
            if path.suffix in {".safetensors", ".bin", ".gguf", ".pt", ".pth"}:
                total += path.stat().st_size
        if total:
            return total
    return 0


_THINK_BLOCK = re.compile(r"<\|?(?:think|analysis)\|?>.*?<\|?/(?:think|analysis)\|?>", re.S)
_THINK_OPEN = re.compile(r"^.*?<\|?/(?:think|analysis)\|?>\s*", re.S)
_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```$", re.S)
_PREAMBLE = re.compile(
    r"^(?:конечно[,!.]?|хорошо[,!.]?|вот (?:исправленный|отредактированный|готовый) текст[:.]?|"
    r"исправленный текст[:.]?|отредактированный текст[:.]?)\s*",
    re.I,
)


def clean_output(text: str) -> str:
    """Убирает разметку и вежливые вступления: их все модели добавляют одинаково."""
    out = text.strip()
    out = _THINK_BLOCK.sub("", out)
    out = _THINK_OPEN.sub("", out)
    fence = _FENCE.match(out)
    if fence:
        out = fence.group(1).strip()
    out = _PREAMBLE.sub("", out).strip()
    for opener, closer in (('"', '"'), ("«", "»"), ("„", "“")):
        if len(out) > 1 and out.startswith(opener) and out.endswith(closer):
            out = out[len(opener) : -len(closer)].strip()
    return out


# ---------------------------------------------------------------- backends


class ChatModel:
    """Инструктивная causal LM через transformers (bf16 на GPU)."""

    kind = "chat"

    def __init__(
        self, repo: str, device: str, max_new_tokens: int, attn: str | None = None, dtype: str = "bfloat16"
    ) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.repo = repo
        self.device = device
        self.max_new_tokens = max_new_tokens
        self.tokenizer = AutoTokenizer.from_pretrained(repo)
        if self.tokenizer.pad_token_id is None:
            self.tokenizer.pad_token_id = self.tokenizer.eos_token_id
        target_dtype = getattr(torch, dtype) if device == "cuda" else torch.float32
        kwargs: dict[str, Any] = {}
        if attn:
            kwargs["attn_implementation"] = attn
        try:
            self.model = AutoModelForCausalLM.from_pretrained(repo, dtype=target_dtype, **kwargs)
        except TypeError:
            self.model = AutoModelForCausalLM.from_pretrained(repo, torch_dtype=target_dtype, **kwargs)
        self.model = self.model.to(device).eval()
        # Модель тянет свой generation_config с temperature/top_p: при do_sample=False
        # transformers на них ругается, а нам нужен строго детерминированный выход.
        generation_config = getattr(self.model, "generation_config", None)
        if generation_config is not None:
            for field in ("temperature", "top_p", "top_k", "min_p", "typical_p"):
                if hasattr(generation_config, field):
                    setattr(generation_config, field, None)
        self.thinking_disabled = False

    def _encode(self, chat: list[dict[str, str]]):
        tok = self.tokenizer
        try:
            ids = tok.apply_chat_template(
                chat, add_generation_prompt=True, return_tensors="pt", enable_thinking=False
            )
            self.thinking_disabled = True
            return ids
        except (TypeError, ValueError, KeyError):
            pass
        try:
            text = tok.apply_chat_template(chat, add_generation_prompt=True, tokenize=False)
            # Qwen3 понимает программную ручку /no_think, если шаблон её не знает.
            text = text + "/no_think"
            return tok(text, return_tensors="pt").input_ids
        except (TypeError, ValueError, KeyError):
            text = "\n\n".join(f"{m['role']}: {m['content']}" for m in chat)
            return tok(text, return_tensors="pt").input_ids

    def generate(self, chat: list[dict[str, str]]) -> tuple[str, int, int]:
        ids = self._encode(chat).to(self.device)
        prompt_len = int(ids.shape[-1])
        attention_mask = self.torch.ones_like(ids)
        with self.torch.inference_mode():
            output = self.model.generate(
                ids,
                attention_mask=attention_mask,
                max_new_tokens=self.max_new_tokens,
                do_sample=False,
                pad_token_id=self.tokenizer.pad_token_id,
            )
        new_tokens = output[0][prompt_len:]
        text = self.tokenizer.decode(new_tokens, skip_special_tokens=True)
        return text, prompt_len, int(new_tokens.shape[-1])


class Seq2SeqModel:
    """SAGE и подобные: seq2seq без промпта, только «исправить текст».

    Точность типа важна: sage-fredt5-large при переводе в fp16 *после* переноса
    на видеокарту вырождается в повтор запятых («Вчера после работы,,,,,,,»),
    хотя fp32 и fp16-при-загрузке считают нормально. Приложение держит SAGE в
    fp32, поэтому по умолчанию здесь тоже fp32.
    """

    kind = "seq2seq"

    def __init__(
        self, repo: str, device: str, max_new_tokens: int, attn: str | None = None, dtype: str = "float32"
    ) -> None:
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

        self.torch = torch
        self.repo = repo
        self.device = device
        self.max_new_tokens = max_new_tokens
        self.tokenizer = AutoTokenizer.from_pretrained(repo)
        target_dtype = getattr(torch, dtype)
        try:
            self.model = AutoModelForSeq2SeqLM.from_pretrained(repo, dtype=target_dtype)
        except TypeError:
            self.model = AutoModelForSeq2SeqLM.from_pretrained(repo, torch_dtype=target_dtype)
        self.model = self.model.to(device).eval()

    def generate(self, chat: list[dict[str, str]]) -> tuple[str, int, int]:
        source = chat[-1]["content"]
        inputs = self.tokenizer(source, return_tensors="pt", truncation=True, max_length=512).to(self.device)
        longest = int(inputs["input_ids"].shape[1])
        limit = self.max_new_tokens if self.max_new_tokens < 384 else 384
        with self.torch.inference_mode():
            output = self.model.generate(
                **inputs,
                max_new_tokens=min(limit, max(24, int(longest * 1.6))),
                num_beams=1,
                do_sample=False,
            )
        text = self.tokenizer.decode(output[0], skip_special_tokens=True)
        return text, longest, int(output[0].shape[-1])


# ---------------------------------------------------------------- прогон


def load_cases(path: Path, limit: int | None, only: set[str] | None) -> list[dict[str, Any]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    cases = data["cases"] if isinstance(data, dict) else data
    if only:
        cases = [case for case in cases if case["id"] in only]
    if limit:
        cases = cases[:limit]
    return cases


def done_keys(path: Path) -> set[tuple[str, str, str]]:
    if not path.exists():
        return set()
    keys: set[tuple[str, str, str]] = set()
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("kind") == "run":
            keys.add((row["case_id"], row["mode"], row["prompt"]))
    return keys


def append_jsonl(path: Path, row: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def make_postprocessor(kind: str):
    """Дополнительная обработка после модели.

    none  — как есть;
    terms — как в самом приложении: словарь terms.json возвращает латиницу
            (SAGE сам «докер» в «Docker» не превращает, это делает словарь).
    """
    if kind == "none":
        return lambda text: text
    if kind == "terms":
        from dictation import TERMS_FILE, USER_TERMS_FILE, TermGlossary

        glossary = TermGlossary(TERMS_FILE, USER_TERMS_FILE)
        return glossary.apply
    raise SystemExit(f"Неизвестная постобработка: {kind}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Прогон модели-редактора по датасету")
    parser.add_argument("--model", required=True, help="Hugging Face repo id или путь к папке")
    parser.add_argument("--backend", choices=("chat", "seq2seq"), default="chat")
    parser.add_argument("--cases", default=str(PROJECT_ROOT / "experiments" / "dataset" / "cases.json"))
    parser.add_argument("--modes", default="clean,natural,polish,formal,developer")
    parser.add_argument("--prompt", default="detailed", choices=PROMPT_VARIANTS)
    parser.add_argument("--few-shot", type=int, default=0, help="добавить примеры в промпт")
    parser.add_argument("--limit", type=int, default=None, help="первые N кейсов датасета")
    parser.add_argument("--only", default=None, help="id кейсов через запятую")
    parser.add_argument("--max-new-tokens", type=int, default=DEFAULT_MAX_NEW_TOKENS)
    parser.add_argument("--out", default=None, help="куда писать JSONL")
    parser.add_argument("--device", default="cuda")
    parser.add_argument("--attn", default=None, help="attn_implementation, например sdpa")
    parser.add_argument("--warmup", type=int, default=1, help="прогревов перед замером")
    parser.add_argument("--postprocess", default="none", choices=("none", "terms"))
    parser.add_argument("--dtype", default="auto", choices=("auto", "float32", "float16", "bfloat16"))
    args = parser.parse_args(argv)

    os.environ.setdefault("HF_HOME", str(CACHE_DIR))
    os.environ.setdefault("TRANSFORMERS_NO_ADVISORY_WARNINGS", "1")

    modes = [mode.strip() for mode in args.modes.split(",") if mode.strip()]
    only = {item.strip() for item in args.only.split(",") if item.strip()} if args.only else None
    cases = load_cases(Path(args.cases), args.limit, only)
    if not cases:
        print("Нет кейсов для прогона", file=sys.stderr)
        return 2

    slug = args.model.replace("/", "--")
    tag = f"{args.prompt}{'-fs' + str(args.few_shot) if args.few_shot else ''}"
    out_path = Path(args.out) if args.out else RESULTS_DIR / f"{slug}__{args.backend}__{tag}.jsonl"

    postprocess = make_postprocessor(args.postprocess)
    skip = done_keys(out_path)
    sampler = MemorySampler()
    sampler.start()
    started = time.perf_counter()
    try:
        cls = ChatModel if args.backend == "chat" else Seq2SeqModel
        dtype = args.dtype if args.dtype != "auto" else ("bfloat16" if args.backend == "chat" else "float32")
        model = cls(args.model, args.device, args.max_new_tokens, args.attn, dtype)
    except Exception as exc:  # noqa: BLE001
        sampler.stop()
        append_jsonl(
            out_path,
            {
                "kind": "load_error",
                "model": args.model,
                "backend": args.backend,
                "error": f"{type(exc).__name__}: {exc}",
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            },
        )
        print(f"НЕ ЗАГРУЗИЛАСЬ: {type(exc).__name__}: {exc}", file=sys.stderr)
        return 3
    load_s = time.perf_counter() - started
    disk = model_disk_bytes(args.model)

    append_jsonl(
        out_path,
        {
            "kind": "model",
            "model": args.model,
            "backend": args.backend,
            "prompt": args.prompt,
            "few_shot": bool(args.few_shot),
            "device": args.device,
            "load_s": round(load_s, 2),
            "disk_bytes": disk,
            "vram_after_load_bytes": sampler._current_vram(),
            "ram_after_load_bytes": sampler._current_ram(),
            "max_new_tokens": args.max_new_tokens,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
    )

    # Прогрев: первый ответ всегда медленнее (ядра CUDA компилируются на лету).
    if args.warmup:
        warm_chat = messages(modes[0], args.prompt, cases[0]["raw"], bool(args.few_shot))
        for _ in range(args.warmup):
            model.generate(warm_chat)
        sampler.sample()

    total = 0
    skipped = 0
    for case in cases:
        for mode in modes:
            key = (case["id"], mode, args.prompt)
            if key in skip:
                skipped += 1
                continue
            chat = messages(mode, args.prompt, case["raw"], bool(args.few_shot))
            prompt_preview = sum(len(item["content"]) for item in chat)
            before_vram = sampler._current_vram()
            started = time.perf_counter()
            try:
                raw_out, prompt_tokens, out_tokens = model.generate(chat)
                error = ""
            except Exception as exc:  # noqa: BLE001
                raw_out, prompt_tokens, out_tokens = "", 0, 0
                error = f"{type(exc).__name__}: {exc}"
            wall_s = time.perf_counter() - started
            sampler.sample()
            row = {
                "kind": "run",
                "model": args.model,
                "backend": args.backend,
                "case_id": case["id"],
                "category": case.get("category"),
                "mode": mode,
                "prompt": args.prompt,
                "few_shot": bool(args.few_shot),
                "prompt_chars": prompt_preview,
                "prompt_tokens": prompt_tokens,
                "out_tokens": out_tokens,
                "wall_s": round(wall_s, 3),
                "tok_per_s": round(out_tokens / wall_s, 2) if wall_s > 0 and out_tokens else 0.0,
                "vram_before_bytes": before_vram,
                "vram_after_bytes": sampler._current_vram(),
                "raw_output": raw_out,
                "output": postprocess(clean_output(raw_out)),
                "error": error,
            }
            append_jsonl(out_path, row)
            total += 1
            if total % 20 == 0:
                print(f"  {total} генераций, последняя {wall_s:.2f} с", flush=True)

    sampler.stop()
    append_jsonl(
        out_path,
        {
            "kind": "summary",
            "model": args.model,
            "backend": args.backend,
            "prompt": args.prompt,
            "few_shot": bool(args.few_shot),
            "runs": total,
            "skipped": skipped,
            "load_s": round(load_s, 2),
            "disk_bytes": disk,
            "vram_peak_bytes": sampler.vram_peak_bytes,
            "ram_peak_bytes": sampler.ram_peak_bytes,
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
    )
    print(
        json.dumps(
            {
                "model": args.model,
                "out": str(out_path),
                "runs": total,
                "skipped": skipped,
                "load_s": round(load_s, 2),
                "disk_gb": round(disk / 1024**3, 2),
                "vram_peak_gb": round(sampler.vram_peak_bytes / 1024**3, 2),
                "ram_peak_gb": round(sampler.ram_peak_bytes / 1024**3, 2),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
    del model
    gc.collect()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
