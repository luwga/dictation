"""Изолированный модуль редактирования: кандидат на интеграцию в Dictation.

Здесь нет ничего от основного приложения: `dictation.py` этот файл не
импортирует. Модуль нужен, чтобы (а) проверить архитектуру на живых текстах,
(б) после сравнения моделей получить готовый код с уже выбранными умолчаниями.

Что заложено в архитектуру (обоснование — experiments/REPORT.md):

- **Raw — без модели.** Возвращается входной текст как есть. Ноль памяти, ноль
  задержки; выключенный LLM-режим не должен ломать основной сценарий.
- **Clean — самая лёгкая модель.** Работа механическая (знаки, регистр, явные
  ошибки распознавания), поэтому дорогая модель тут не нужна. Внизу — тот же
  словарь терминов, что уже есть в приложении.
- **Natural и Polish — модель качеством выше.** Здесь нужен настоящий
  редактор, поэтому используется «основная» модель пользователя.
- **Formal и Developer — та же модель, другие инструкции.** Отдельные веса
  под них не оправданы: задача режимная, а не языковая.

Пользователь может:
- выбрать свой уровень: `off` (LLM выключен), `light`, `balanced`, `best`;
- увидеть для каждой модели её размер на диске, память и лицензию;
- скачать модель отдельно от установки приложения.

Загрузка моделей — ленивая и по одной: в 16 ГБ VRAM две модели рядом не нужны,
а держать их постоянно — значит отбирать память у распознавания.
"""

from __future__ import annotations

import argparse
import gc
import json
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

THIS_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = THIS_DIR.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from experiments.harness.prompts import ORDER, messages  # noqa: E402

MODES = ("raw",) + ORDER


@dataclass(frozen=True)
class ModelSpec:
    """Описание модели так, как его должен увидеть пользователь в настройках."""

    key: str
    repo: str
    label: str
    backend: str          # chat | seq2seq
    params: str
    license: str
    disk_gb: float        # измеренный размер весов
    vram_gb: float        # измеренный пиковый расход
    speed_s: float        # измеренное среднее время на фразу
    roles: tuple[str, ...]
    note: str = ""
    local: str = ""       # путь к уже скачанным весам; пусто — качать по repo

    def weights(self) -> str:
        """Локальная папка, если веса уже лежат рядом; иначе — репозиторий."""
        path = PROJECT_ROOT / self.local if self.local else None
        if path is not None and path.exists():
            return str(path)
        return self.repo


# Умолчания ниже — НЕ догадки: это итог замеров из experiments/REPORT.md §6.
# disk_gb / vram_gb / speed_s — измеренные величины, а не из карточки модели.
REGISTRY: dict[str, ModelSpec] = {
    "sage95": ModelSpec(
        key="sage95",
        repo="ai-forever/sage-fredt5-distilled-95m",
        label="SAGE FRED-T5 95M (сейчас в приложении)",
        backend="seq2seq",
        params="95M",
        license="MIT",
        disk_gb=0.36,
        vram_gb=1.53,
        speed_s=0.51,
        roles=("clean",),
        note="Лучший chrF на clean (0.939), ноль выдуманных фактов, 95 tok/s.",
        local=".models/sage-fredt5-distilled-95m",
    ),
    "qwen17": ModelSpec(
        key="qwen17",
        repo="Qwen/Qwen3-1.7B",
        label="Qwen3-1.7B",
        backend="chat",
        params="1.7B",
        license="Apache-2.0",
        disk_gb=3.78,
        vram_gb=4.42,
        speed_s=2.5,
        roles=("natural", "polish", "formal", "developer"),
        note=(
            "Лучшая из LLM на переписывании: new_word_ratio 0.02–0.06 при chrF 0.85–0.87. "
            "Для developer нужен короткий промпт, иначе отказывается работать."
        ),
        local=".models/ms/Qwen--Qwen3-1.7B",
    ),
    "qwen4b": ModelSpec(
        key="qwen4b",
        repo="Qwen/Qwen3-4B",
        label="Qwen3-4B (задел, по умолчанию не используется)",
        backend="chat",
        params="4B",
        license="Apache-2.0",
        disk_gb=7.49,
        vram_gb=8.81,
        speed_s=3.2,
        roles=(),
        note=(
            "Не лучше 1.7B по chrF, но вдвое дороже по памяти; на formal переписывает "
            "текст вдвое сильнее (new_word_ratio 0.50). Оставлен на будущее."
        ),
    ),
}

# Промпт подбирается по режиму: на замерах разброс от формулировки (10–20 п.п.)
# больше, чем разница между моделями 1.7B и 4B.
MODE_PROMPT: dict[str, str] = {
    "clean": "detailed",
    "natural": "detailed",
    "polish": "detailed",
    "formal": "detailed",
    # developer: с подробным промптом модель возвращает текст без изменений
    # в 63% случаев, с коротким — в 7% (chrF 0.893 против 0.862).
    "developer": "short",
}

# Какой уровень качества использует какой режим. Уровни задаёт настройка.
# clean не отдаём LLM ни на одном уровне, кроме «best»: SAGE дешевле и точнее.
LEVEL_MODELS: dict[str, dict[str, str | None]] = {
    "off": {"clean": None, "natural": None, "polish": None, "formal": None, "developer": None},
    "light": {"clean": "sage95", "natural": None, "polish": None, "formal": None, "developer": None},
    "balanced": {
        "clean": "sage95",
        "natural": "qwen17",
        "polish": "qwen17",
        "formal": "qwen17",
        "developer": "qwen17",
    },
    "best": {
        "clean": "sage95",
        "natural": "qwen17",
        "polish": "qwen17",
        "formal": "qwen17",
        "developer": "qwen17",
    },
}


@dataclass
class EditSettings:
    level: str = "light"
    device: str = "cuda"
    max_new_tokens: int = 512
    light_model: str = "sage95"
    main_model: str | None = None   # None = тот же, что light
    prompt_variant: str = "detailed"
    few_shot: bool = False


@dataclass
class EditService:
    """Один экземпляр на приложение: держит не больше одной модели в памяти."""

    settings: EditSettings
    _loaded: tuple[str, Any] | None = field(default=None, init=False, repr=False)
    _cache: dict[str, Any] = field(default_factory=dict, init=False, repr=False)

    # --- управление моделями

    def model_for(self, mode: str) -> str | None:
        if mode == "raw":
            return None
        level = self.settings.level
        if level == "off":
            return None
        table = LEVEL_MODELS.get(level, LEVEL_MODELS["light"])
        key = table.get(mode)
        if key is None:
            return None
        if key == "main":
            return self.settings.main_model or self.settings.light_model
        return key

    def _load(self, key: str):
        spec = REGISTRY.get(key)
        if spec is None:
            raise KeyError(f"Модель {key} не объявлена в REGISTRY")
        if self._loaded is not None and self._loaded[0] == key:
            return self._loaded[1]
        # Одна модель за раз: освобождаем предыдущую, иначе VRAM кончится.
        self.unload()
        from experiments.harness.runner import ChatModel, Seq2SeqModel

        weights = spec.weights()
        model = (
            ChatModel(weights, self.settings.device, self.settings.max_new_tokens)
            if spec.backend == "chat"
            else Seq2SeqModel(weights, self.settings.device, self.settings.max_new_tokens)
        )
        self._loaded = (key, model)
        return model

    def unload(self) -> None:
        model = self._loaded[1] if self._loaded else None
        self._loaded = None
        if model is None:
            return
        del model
        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:  # noqa: BLE001
            pass

    # --- собственно редактирование

    def edit(self, text: str, mode: str) -> str:
        if mode not in MODES:
            raise ValueError(f"Неизвестный режим: {mode}")
        if mode == "raw" or not text.strip():
            return text
        key = self.model_for(mode)
        if key is None:
            return text
        model = self._load(key)
        prompt = MODE_PROMPT.get(mode, self.settings.prompt_variant)
        chat = messages(mode, prompt, text, self.settings.few_shot)
        raw_output, _, _ = model.generate(chat)
        from experiments.harness.runner import clean_output

        result = clean_output(raw_output)
        if not result:
            return text
        # Защита от разгона: если модель переписала текст вдвое длиннее, это уже
        # не правка, а сочинение — возвращаем исходник.
        if len(result) > len(text) * 2.5:
            return text
        return result

    # --- что видит пользователь

    def describe(self) -> list[dict[str, Any]]:
        rows = []
        for key, spec in REGISTRY.items():
            rows.append(
                {
                    "key": key,
                    "label": spec.label,
                    "params": spec.params,
                    "license": spec.license,
                    "disk_gb": spec.disk_gb,
                    "vram_gb": spec.vram_gb,
                    "speed_s": spec.speed_s,
                    "roles": list(spec.roles),
                    "note": spec.note,
                }
            )
        return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Экспериментальный редактор текста")
    parser.add_argument("--mode", default="clean", choices=MODES)
    parser.add_argument("--level", default="light", choices=("off", "light", "balanced", "best"))
    parser.add_argument("--model", default=None, help="переопределить light-модель по ключу из REGISTRY")
    parser.add_argument("--text", default=None, help="текст; без него читается stdin")
    parser.add_argument("--file", default=None, help="файл с текстом")
    parser.add_argument("--list-models", action="store_true")
    args = parser.parse_args(argv)

    if args.list_models:
        service = EditService(EditSettings())
        print(json.dumps(service.describe(), ensure_ascii=False, indent=2))
        return 0

    if args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    elif args.text:
        text = args.text
    else:
        text = sys.stdin.read()

    settings = EditSettings(level=args.level)
    if args.model:
        settings.light_model = args.model
    service = EditService(settings)
    started = time.perf_counter()
    result = service.edit(text, args.mode)
    took = time.perf_counter() - started
    print(result)
    print(f"\n[{args.mode}, {service.model_for(args.mode) or 'без модели'}, {took:.2f} с]", file=sys.stderr)
    service.unload()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
