"""Диктовка: одно окно, один файл.

    python dictation.py                иконка в трее, дальше всё по горячей клавише
    python dictation.py --demo file.wav   проиграть файл вместо микрофона

Горячая клавиша (Ctrl+Alt+D по умолчанию) показывает окно и включает запись.
Второе нажатие останавливает запись: текст проходит через SAGE, окно
перепечатывает его с подсветкой, готовый вариант сам уходит в буфер обмена.

    Esc   скрыть окно (во время записи: остановить и оставить текст как есть)

Модели: GigaAM-v4 (распознавание) и SAGE FRED-T5-95M (правка). Обе локальные.
"""

from __future__ import annotations

import argparse
import ctypes
import math
import os
import queue
import sys
import threading
import time
import tkinter as tk
import tkinter.font as tkfont
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

# ---------------------------------------------------------------- настройки

HOTKEY_VK = 0x44  # клавиша D: код виртуальной клавиши не зависит от раскладки
HOTKEY_LABEL = "Ctrl+Alt+D"
WINDOW_WIDTH = 760
WINDOW_MAX_LINES = 9
WINDOW_MIN_LINES = 2
CORNER_RADIUS = 18
INSET_X = 18
INSET_Y = 12
BOTTOM_MARGIN = 96

PANEL = "#1A1714"
PANEL_EDGE = "#2E2823"
TRANSPARENT_KEY = "#010203"
TEXT = "#F4EFE7"
DRAFT = "#B6AEA1"
MUTED = "#9A9184"
ACCENT = "#E2A153"
SHINE_BG = "#3B2C18"
SHINE_FG = "#FFE6BC"
GLOW_BG = "#2B3B2D"
GLOW_FG = "#D3ECCF"
OK = "#8FC79A"

FONT_FAMILY = "Segoe UI"
FONT_SIZE = 15
FONT_HINT = ("Segoe UI", 9)
TEXT_PADX = 2
CONTENT_WIDTH = WINDOW_WIDTH - 2 * INSET_X - 2 * TEXT_PADX


@dataclass(slots=True)
class Settings:
    asr_model: str = "v4_rnnt"
    device: str = "cuda"
    fp16_encoder: bool = True
    # 640 мс точнее и дешевле, чем 160: на замере WER 3.23% против 4.03%,
    # RTF 0.146 против 0.385. Плата — полсекунды до первого текста.
    future_context_ms: int = 640
    packet_ms: int = 200
    sample_rate: int = 16000
    mic_block_ms: int = 50
    input_device: int | None = None

    corrector_enabled: bool = True
    corrector_kind: str = "sage95"
    corrector_model: str = ""
    corrector_dtype: str = "float32"
    corrector_max_chars: int = 400
    corrector_batch: int = 4

    # Язык диктовки: ru и en обслуживает GigaAM (она обучена на паре ru-en),
    # остальные языки идут через Whisper.
    lang: str = "ru"
    whisper_model: str = "large-v3-turbo"
    # Порог тишины для нарезки на фразы: 0.006 RMS это примерно -44 dBFS.
    silence_rms: float = 0.006

    # Непрозрачный белый фон: нужен только для записи демо и скриншотов.
    opaque: bool = False

    # Сохранять аудио и тексты сессий в .sessions/: нужно, чтобы разбирать
    # ошибки распознавания на реальной речи.
    save_sessions: bool = False

    demo_file: str | None = None


# sage95     : distilled SAGE, быстрый, но слабее на редких словах
# sagelarge  : тот же SAGE в 820M, заметно аккуратнее
# qwen       : инструктивная LLM 0.8B, умеет держать латинские термины
CORRECTOR_MODELS = {
    "sage95": "ai-forever/sage-fredt5-distilled-95m",
    "sagelarge": "ai-forever/sage-fredt5-large",
    "qwen": "Qwen/Qwen3-0.6B",
    "vikhr": "Vikhrmodels/Vikhr-Qwen-2.5-0.5b-Instruct",
}


PROJECT_ROOT = Path(__file__).resolve().parent
MODEL_CACHE = PROJECT_ROOT / ".models"
HF_CACHE = PROJECT_ROOT / ".hf-cache"
SESSIONS_DIR = PROJECT_ROOT / ".sessions"
TERMS_FILE = PROJECT_ROOT / "terms.json"
# Личные термины пользователя: не перезаписываются обновлением приложения.
USER_DIR = Path(os.environ.get("APPDATA", str(PROJECT_ROOT))) / "Dictation"
USER_TERMS_FILE = USER_DIR / "terms.json"
MODEL_CACHE.mkdir(parents=True, exist_ok=True)
HF_CACHE.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("HF_HOME", str(HF_CACHE))
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "120")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

# ---------------------------------------------------------------- язык интерфейса

STRINGS = {
    "ru": {
        "app": "Диктовка",
        "loading": "Загрузка",
        "loading_models": "Загружаю модели",
        "loading_hint": "Модели загружаются. Первый запуск скачивает веса.",
        "ready": "Готов",
        "ready_hint": "Ctrl+Alt+D: начать диктовку.\nТекст появится здесь и сам уйдёт в буфер обмена.",
        "listening": "Слушаю",
        "finishing": "Завершаю",
        "correcting": "Правлю текст",
        "printing": "Перепечатываю",
        "done": "Готово, текст в буфере",
        "empty": "Ничего не распознано",
        "load_failed": "Не удалось загрузить модели",
        "mic_error": "Микрофон: {error}",
        "demo": "Демо",
        "status_gigaam": "Загружаю GigaAM-v4",
        "status_gigaam_en": "Загружаю GigaAM-v4 (английский)",
        "status_whisper": "Загружаю Whisper ({lang})",
        "status_corrector": "Загружаю корректор ({kind})",
        "tray_dictate": "Диктовать",
        "tray_show": "Показать окно",
        "tray_hide": "Скрыть",
        "tray_terms": "Словарь терминов",
        "tray_quit": "Выход",
        "already_running": "Диктовка уже запущена: ищите иконку в трее.",
    },
    "en": {
        "app": "Dictation",
        "loading": "Loading",
        "loading_models": "Loading models",
        "loading_hint": "Loading models. The first run downloads the weights.",
        "ready": "Ready",
        "ready_hint": "Ctrl+Alt+D to start dictation.\nThe text appears here and is copied to the clipboard.",
        "listening": "Listening",
        "finishing": "Finishing",
        "correcting": "Correcting text",
        "printing": "Retyping",
        "done": "Done, text is in the clipboard",
        "empty": "Nothing recognized",
        "load_failed": "Could not load models",
        "mic_error": "Microphone: {error}",
        "demo": "Demo",
        "status_gigaam": "Loading GigaAM-v4",
        "status_gigaam_en": "Loading GigaAM-v4 (English)",
        "status_whisper": "Loading Whisper ({lang})",
        "status_corrector": "Loading corrector ({kind})",
        "tray_dictate": "Dictate",
        "tray_show": "Show window",
        "tray_hide": "Hide",
        "tray_terms": "Terms dictionary",
        "tray_quit": "Quit",
        "already_running": "Dictation is already running: look for the tray icon.",
    },
}

_LANG = "ru"


def set_language(lang: str) -> None:
    """Интерфейс говорит на языке диктовки: ru, en, а для multi — английский."""
    global _LANG
    _LANG = lang if lang in STRINGS else "en"


def t(key: str, **kwargs) -> str:
    table = STRINGS.get(_LANG, STRINGS["en"])
    text = table.get(key) or STRINGS["en"].get(key, key)
    return text.format(**kwargs) if kwargs else text

# ---------------------------------------------------------------- буфер обмена


def copy_to_clipboard(text: str) -> bool:
    """Кладёт текст в буфер Windows так, чтобы он пережил закрытие программы."""
    try:
        from ctypes import wintypes

        CF_UNICODETEXT = 13
        GMEM_MOVEABLE = 0x0002
        kernel32 = ctypes.windll.kernel32
        user32 = ctypes.windll.user32
        kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
        kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
        kernel32.GlobalLock.restype = wintypes.LPVOID
        kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
        kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
        user32.SetClipboardData.restype = wintypes.HANDLE
        user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]

        if not user32.OpenClipboard(None):
            return False
        try:
            user32.EmptyClipboard()
            payload = text.encode("utf-16-le") + b"\x00\x00"
            handle = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
            if not handle:
                return False
            pointer = kernel32.GlobalLock(handle)
            ctypes.memmove(pointer, payload, len(payload))
            kernel32.GlobalUnlock(handle)
            return bool(user32.SetClipboardData(CF_UNICODETEXT, handle))
        finally:
            user32.CloseClipboard()
    except Exception:
        return False

# ---------------------------------------------------------------- звук


def resample(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    if src_rate == dst_rate:
        return samples.astype(np.float32, copy=False)
    import torch
    import torchaudio.functional as F

    tensor = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32))
    return F.resample(tensor, src_rate, dst_rate).numpy()


def load_audio_file(path: str | Path, sample_rate: int = 16000) -> np.ndarray:
    import soundfile as sf

    data, src_rate = sf.read(str(path), dtype="float32", always_2d=True)
    mono = data.mean(axis=1, dtype=np.float32)
    return resample(mono, src_rate, sample_rate)


class MicRecorder:
    """Микрофон: колбэк PortAudio складывает блоки в очередь, читает рабочий поток."""

    exhaustible = False

    def __init__(self, target_rate: int, block_ms: int, device: int | None) -> None:
        self.target_rate = target_rate
        self.block_ms = block_ms
        self.device = device
        self.capture_rate = target_rate
        self._queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=256)
        self._stream = None

    def _callback(self, indata, frames, time_info, status) -> None:
        try:
            self._queue.put_nowait(indata[:, 0].copy())
        except queue.Full:
            pass

    def start(self) -> None:
        import sounddevice as sd

        info = sd.query_devices(kind="input") if self.device is None else sd.query_devices(self.device)
        self.capture_rate = int(info["default_samplerate"]) or self.target_rate
        self._stream = sd.InputStream(
            samplerate=self.capture_rate,
            channels=1,
            dtype="float32",
            blocksize=max(1, int(self.capture_rate * self.block_ms / 1000)),
            device=self.device,
            callback=self._callback,
        )
        self._stream.start()

    def read(self, timeout: float = 0.2) -> np.ndarray | None:
        try:
            block = self._queue.get(timeout=timeout)
        except queue.Empty:
            return None
        return resample(block, self.capture_rate, self.target_rate)

    def stop(self) -> None:
        if self._stream is not None:
            try:
                self._stream.stop()
                self._stream.close()
            finally:
                self._stream = None


class ArraySource:
    """Файл в темпе реального времени: тот же путь, что у микрофона."""

    exhaustible = True

    def __init__(self, audio: np.ndarray, block: int, sample_rate: int) -> None:
        self.audio = audio
        self.block = max(1, block)
        self.sample_rate = sample_rate
        self.position = 0
        self.started: float | None = None

    def read(self, timeout: float = 0.2) -> np.ndarray | None:
        if self.started is None:
            self.started = time.monotonic()
        if self.position >= len(self.audio):
            return None
        due = self.position / self.sample_rate
        elapsed = time.monotonic() - self.started
        if due > elapsed:
            time.sleep(min(due - elapsed, timeout))
        block = self.audio[self.position : self.position + self.block]
        self.position += self.block
        return block

    def stop(self) -> None:
        self.position = len(self.audio)

# ---------------------------------------------------------------- распознавание


class StreamingASR:
    def __init__(self, settings: Settings) -> None:
        import torch

        try:
            import gigaam
        except ImportError as exc:
            raise RuntimeError(
                "Пакет gigaam не установлен. Запустите setup_env.ps1 из папки проекта."
            ) from exc

        if settings.device == "cuda" and not torch.cuda.is_available():
            raise RuntimeError(
                "torch не видит CUDA. Для RTX 50xx нужен PyTorch с CUDA 12.8+ (setup_env.ps1)."
            )

        self.settings = settings
        self.model = gigaam.load_model(
            settings.asr_model,
            fp16_encoder=settings.fp16_encoder,
            device=settings.device,
            download_root=str(MODEL_CACHE),
            streaming=True,
            future_context_ms=settings.future_context_ms,
        )
        self.sample_rate = int(self.model.sample_rate)
        self._packet = max(1, int(self.sample_rate * settings.packet_ms / 1000))
        self._pending = np.zeros(0, dtype=np.float32)

    @property
    def device_label(self) -> str:
        import torch

        if self.settings.device.startswith("cuda") and torch.cuda.is_available():
            return torch.cuda.get_device_name(0)
        return "CPU"

    def feed(self, samples: np.ndarray) -> str:
        if samples.size:
            self._pending = np.concatenate((self._pending, samples.astype(np.float32, copy=False)))
        parts = []
        while self._pending.size >= self._packet:
            parts.append(self._emit(self._pending[: self._packet]))
            self._pending = self._pending[self._packet :]
        return "".join(parts)

    def _emit(self, samples: np.ndarray) -> str:
        import torch

        waveform = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32))
        return self._text_of(self.model.transcribe_partial(waveform))

    def flush(self) -> str:
        text = ""
        if self._pending.size:
            text += self._emit(self._pending)
            self._pending = np.zeros(0, dtype=np.float32)
        text += self._text_of(self.model.flush())
        self.model.reset_state()
        return text

    def warmup(self) -> None:
        self.feed(np.zeros(self.sample_rate, dtype=np.float32))
        self.flush()

    @staticmethod
    def _text_of(result) -> str:
        if isinstance(result, dict):
            heads = result
            result = heads.get("e2e") or (next(iter(heads.values())) if heads else None)
        if result is None:
            return ""
        return getattr(result, "text", "") or ""

# ---------------------------------------------------------------- коррекция

WHISPER_REPO = "pengzhendong/faster-whisper-large-v3-turbo"
WHISPER_FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.json", "preprocessor_config.json")


class WhisperASR:
    """Whisper для языков вне пары ru-en.

    Whisper декодирует кусок целиком, а не по буквам. Поэтому речь режется
    по тишине: фраза уходит на распознавание, когда человек замолкает, и
    текст появляется после короткой паузы, а не посимвольно.
    """

    def __init__(self, settings: Settings) -> None:
        import torch
        from faster_whisper import WhisperModel

        self.settings = settings
        self.sample_rate = 16000
        local = download_whisper(MODEL_CACHE / settings.whisper_model)
        source = str(local) if local else settings.whisper_model
        device = "cuda" if settings.device.startswith("cuda") and torch.cuda.is_available() else "cpu"
        if device == "cuda":
            # CTranslate2 ищет cuBLAS рядом с собой, а он лежит в torch/lib.
            torch_lib = Path(torch.__file__).resolve().parent / "lib"
            if torch_lib.is_dir():
                self._dll_dir = os.add_dll_directory(str(torch_lib))
        self.model = WhisperModel(
            source,
            device=device,
            compute_type="float16" if device == "cuda" else "int8",
            download_root=str(MODEL_CACHE),
        )
        self.language = None if settings.lang == "multi" else settings.lang
        self._buffer = np.zeros(0, dtype=np.float32)
        self._speech = 0
        self._silence = 0

    @property
    def device_label(self) -> str:
        return "Whisper large-v3-turbo"

    def feed(self, samples: np.ndarray) -> str:
        if samples.size:
            self._buffer = np.concatenate((self._buffer, samples.astype(np.float32, copy=False)))
            rms = float(np.sqrt(np.mean(np.square(samples, dtype=np.float64))))
            if rms >= self.settings.silence_rms:
                self._speech += samples.size
                self._silence = 0
            else:
                self._silence += samples.size

        seconds = self._buffer.size / self.sample_rate
        pause = self._silence / self.sample_rate
        speech = self._speech / self.sample_rate
        if (speech >= 0.4 and pause >= 0.6) or seconds >= 15.0:
            return self._decode()
        return ""

    def flush(self) -> str:
        return self._decode()

    def _decode(self) -> str:
        audio = self._buffer
        self._buffer = np.zeros(0, dtype=np.float32)
        self._speech = 0
        self._silence = 0
        if audio.size < int(self.sample_rate * 0.2):
            return ""
        segments, _info = self.model.transcribe(
            audio,
            language=self.language,
            beam_size=1,
            vad_filter=True,
            condition_on_previous_text=False,
            without_timestamps=True,
        )
        text = " ".join(segment.text.strip() for segment in segments).strip()
        return f"{text} " if text else ""

    def warmup(self) -> None:
        self.feed(np.zeros(self.sample_rate, dtype=np.float32))
        self.flush()


def create_asr(settings: Settings):
    """Русский и английский обслуживает GigaAM, остальные языки — Whisper."""
    if settings.lang in ("ru", "en"):
        return StreamingASR(settings)
    return WhisperASR(settings)


def download_whisper(target: Path) -> Path | None:
    """Веса Whisper в формате CTranslate2; CDN Hugging Face бывает недоступен."""
    def ready() -> bool:
        return all((target / name).is_file() and (target / name).stat().st_size > 0 for name in WHISPER_FILES)

    if ready():
        return target
    target.mkdir(parents=True, exist_ok=True)
    for name in WHISPER_FILES:
        destination = target / name
        if destination.is_file() and destination.stat().st_size > 0:
            continue
        _fetch(MODELSCOPE_URL.format(repo=WHISPER_REPO, name=name), destination)
    return target if ready() else None


# ---------------------------------------------------------------- коррекция SAGE

MODELSCOPE_URL = "https://modelscope.cn/models/{repo}/resolve/master/{name}"
COMMON_FILES = (
    "config.json",
    "model.safetensors",
    "generation_config.json",
    "tokenizer_config.json",
    "special_tokens_map.json",
    "vocab.json",
    "merges.txt",
    "added_tokens.json",
    "tokenizer.json",
    "chat_template.jinja",
)
T5_REQUIRED = ("config.json", "model.safetensors", "tokenizer_config.json", "vocab.json", "merges.txt")
CHAT_REQUIRED = ("config.json", "model.safetensors", "tokenizer_config.json")


def _fetch(url: str, destination: Path) -> bool:
    """Качает файл. curl первым: на больших файлах ModelScope urllib зависает."""
    import shutil
    import subprocess
    import urllib.request

    curl = shutil.which("curl")
    if curl:
        result = subprocess.run(
            [curl, "-sL", "--fail", "--max-time", "1800", "-o", str(destination), url],
            capture_output=True,
        )
        if result.returncode == 0 and destination.is_file() and destination.stat().st_size > 0:
            return True
        destination.unlink(missing_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=60) as response, destination.open("wb") as handle:
            shutil.copyfileobj(response, handle, length=1024 * 512)
        return destination.is_file() and destination.stat().st_size > 0
    except Exception:
        destination.unlink(missing_ok=True)
        return False


def download_model(repo_id: str, target: Path, required: tuple[str, ...]) -> Path | None:
    """Запасной источник весов: CDN Hugging Face из части сетей недоступен."""
    if all((target / name).is_file() and (target / name).stat().st_size > 0 for name in required):
        return target
    target.mkdir(parents=True, exist_ok=True)
    for name in COMMON_FILES:
        destination = target / name
        if destination.is_file() and destination.stat().st_size > 0:
            continue
        _fetch(MODELSCOPE_URL.format(repo=repo_id, name=name), destination)
    if all((target / name).is_file() and (target / name).stat().st_size > 0 for name in required):
        return target
    return None


def _split_words(text: str, limit: int) -> list[str]:
    """Режет текст по словам на куски не длиннее limit."""
    if len(text) <= limit:
        return [text]
    parts: list[str] = []
    buffer = ""
    for word in text.split(" "):
        if buffer and len(buffer) + 1 + len(word) > limit:
            parts.append(buffer)
            buffer = word
        elif buffer:
            buffer = f"{buffer} {word}"
        else:
            buffer = word
    if buffer:
        parts.append(buffer)
    return parts


def _parts(text: str, limit: int) -> list[str]:
    import re

    pieces: list[str] = []
    for sentence in re.split(r"(?<=[.!?…])\s+", text.strip()):
        sentence = sentence.strip()
        if sentence:
            pieces.extend(_split_words(sentence, limit))
    return pieces


def _tidy(text: str) -> str:
    import re

    text = re.sub(r"(?:\.{2,}|…)+", ".", text)
    text = re.sub(r"\s+([,.;:!?])", r"\1", text)
    return re.sub(r"\s{2,}", " ", text).strip()


class TermGlossary:
    """Возвращает терминам латинский вид по спискам из terms.json.

    SAGE правит орфографию, но «гитхаб» для него слово русского языка,
    поэтому латиницу восстанавливает отдельный словарь: основа слова
    сравнивается без учёта регистра, русское окончание отбрасывается.

    Словарей может быть несколько: поставляемый с приложением и личный
    в %APPDATA%\\Dictation\\terms.json. Личный читается последним и
    перекрывает поставляемый, поэтому обновление приложения не затирает
    термины пользователя.
    """

    def __init__(self, *paths: Path) -> None:
        self.paths = list(paths)
        self._stamp: tuple[float, ...] = ()
        self.map: dict[str, str] = {}
        self.regex = None
        self._load()

    def _mtime(self) -> tuple[float, ...]:
        stamp = []
        for path in self.paths:
            try:
                stamp.append(path.stat().st_mtime)
            except OSError:
                stamp.append(0.0)
        return tuple(stamp)

    def reload_if_changed(self) -> bool:
        stamp = self._mtime()
        if stamp == self._stamp:
            return False
        self._load()
        return True

    def _load(self) -> None:
        import json
        import re

        self._stamp = self._mtime()
        self.map = {}
        for path in self.paths:
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            if not isinstance(data, dict):
                continue
            for canonical, stems in data.items():
                if not isinstance(stems, list):
                    continue
                for stem in stems:
                    if isinstance(stem, str) and len(stem) >= 3:
                        self.map[stem.lower()] = canonical

        if self.map:
            pattern = "|".join(
                sorted((re.escape(stem).replace("\\ ", r"\s+") for stem in self.map), key=len, reverse=True)
            )
            self.regex = re.compile(rf"(?<![а-яёa-z])({pattern})[а-яё]{{0,2}}(?![а-яёa-z])", re.IGNORECASE)
        else:
            self.regex = None

    def apply(self, text: str) -> str:
        if self.regex is None:
            return text
        import re

        text = self.regex.sub(lambda match: self.map.get(match.group(1).lower(), match.group(0)), text)
        for canonical in set(self.map.values()):
            for opener, closer in (('"', '"'), ("«", "»"), ("„", "“"), ("“", "”")):
                text = text.replace(f"{opener}{canonical}{closer}", canonical)
            # SAGE любит капитализировать незнакомую латиницу: Torch, Docker.
            text = re.sub(rf"(?<![\w-]){re.escape(canonical)}(?![\w-])", canonical, text, flags=re.IGNORECASE)
        return text


class Seq2SeqCorrector:
    """SAGE: FRED-T5, обученный именно на исправление орфографии и пунктуации."""

    def __init__(self, repo: str, device: str, dtype: str, max_chars: int, batch: int) -> None:
        import torch
        from transformers import AutoModelForSeq2SeqLM, AutoTokenizer

        self.device = device
        self.dtype_name = dtype
        self.max_chars = max_chars
        self.batch = batch
        local = download_model(repo, MODEL_CACHE / repo.split("/")[-1], T5_REQUIRED)
        source = str(local) if local else repo
        self.tokenizer = AutoTokenizer.from_pretrained(source)
        self.model = AutoModelForSeq2SeqLM.from_pretrained(source)
        if dtype == "float16" and device.startswith("cuda"):
            self.model = self.model.half()
        self.model = self.model.to(device).eval()
        self.label = f"SAGE {repo.split('-')[-1]}"

    def correct(self, text: str) -> str:
        stripped = text.strip()
        if not stripped:
            return text

        to_fix = _parts(stripped, self.max_chars)
        fixed: list[str] = []
        for start in range(0, len(to_fix), self.batch):
            fixed.extend(self._generate(to_fix[start : start + self.batch]))

        result = _tidy(" ".join(piece for piece in fixed if piece))
        if not result or len(result) > len(stripped) * 2.5:
            return stripped
        return result

    def _generate(self, batch: list[str]) -> list[str]:
        import torch

        inputs = self.tokenizer(batch, return_tensors="pt", padding=True, truncation=True, max_length=512)
        inputs = inputs.to(self.device)
        longest = int(inputs["input_ids"].shape[1])
        with torch.inference_mode():
            output = self.model.generate(
                **inputs,
                max_new_tokens=min(384, max(24, int(longest * 1.6))),
                num_beams=1,
                do_sample=False,
            )
        return [item.strip() for item in self.tokenizer.batch_decode(output, skip_special_tokens=True)]


SYSTEM_PROMPT = (
    "Ты правишь расшифровку голосовой диктовки на русском языке. Сделай только это: "
    "расставь знаки препинания и заглавные буквы, исправь явные опечатки и ошибки распознавания, "
    "английские технические термины и названия пиши латиницей (GitHub, Docker, Kubernetes, API, CI). "
    "Не переписывай фразы, не выбрасывай слова, не добавляй ничего от себя. Верни только исправленный текст."
)

FEW_SHOT = (
    (
        "короче я запушил в гитхаб но си ай упал на тестах надо смотреть логи докера",
        "Короче, я запушил в GitHub, но CI упал на тестах, надо смотреть логи Docker.",
    ),
    (
        "петя подними ветку на стейдже через кубернетес и проверь апи руками",
        "Петя, подними ветку на стейдже через Kubernetes и проверь API руками.",
    ),
)


class ChatCorrector:
    """Инструктивная LLM: правит текст по промпту и держит латинские термины."""

    def __init__(self, repo: str, device: str, max_chars: int) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer

        self.torch = torch
        self.device = device
        self.max_chars = max_chars
        local = download_model(repo, MODEL_CACHE / repo.split("/")[-1], CHAT_REQUIRED)
        source = str(local) if local else repo
        self.tokenizer = AutoTokenizer.from_pretrained(source)
        self.model = AutoModelForCausalLM.from_pretrained(
            source, torch_dtype=torch.bfloat16 if device.startswith("cuda") else torch.float32
        ).to(device).eval()
        self.messages = [{"role": "system", "content": SYSTEM_PROMPT}]
        for user, answer in FEW_SHOT:
            self.messages.append({"role": "user", "content": user})
            self.messages.append({"role": "assistant", "content": answer})
        self.label = f"LLM {repo.split('/')[-1]}"

    def correct(self, text: str) -> str:
        stripped = text.strip()
        if not stripped:
            return text
        pieces = [_tidy(self._fix(part)) for part in _parts(stripped, self.max_chars)]
        result = " ".join(piece for piece in pieces if piece)
        if not result or len(result) > len(stripped) * 2.5:
            return stripped
        return result

    def _fix(self, part: str) -> str:
        messages = [*self.messages, {"role": "user", "content": part}]
        try:
            ids = self.tokenizer.apply_chat_template(
                messages, add_generation_prompt=True, return_tensors="pt", enable_thinking=False
            )
        except TypeError:
            ids = self.tokenizer.apply_chat_template(messages, add_generation_prompt=True, return_tensors="pt")
        ids = ids.to(self.device)
        prompt_len = int(ids.shape[-1])
        with self.torch.inference_mode():
            output = self.model.generate(
                ids,
                max_new_tokens=min(512, max(32, int(prompt_len * 0.6))),
                do_sample=False,
                pad_token_id=self.tokenizer.eos_token_id,
            )
        produced = self.tokenizer.decode(output[0][prompt_len:], skip_special_tokens=True)
        return produced.strip().strip('"«»').strip()


def make_corrector(settings: Settings):
    import torch

    if not settings.corrector_enabled:
        return None
    kind = settings.corrector_kind if settings.corrector_kind in CORRECTOR_MODELS else "sage95"
    repo = settings.corrector_model or CORRECTOR_MODELS[kind]
    device = settings.device if torch.cuda.is_available() else "cpu"
    if kind in {"qwen", "vikhr"}:
        return ChatCorrector(repo, device, settings.corrector_max_chars)
    return Seq2SeqCorrector(repo, device, settings.corrector_dtype, settings.corrector_max_chars, settings.corrector_batch)


def compare_correctors(path: Path, kinds: list[str]) -> int:
    """Прогоняет строки файла через корректоры и печатает результат со временем."""
    import gc

    texts = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not texts:
        print("В файле нет строк")
        return 1

    for index, text in enumerate(texts, 1):
        print(f"[{index}] до: {text}")

    for kind in kinds:
        settings = Settings()
        settings.corrector_kind = kind
        started = time.perf_counter()
        try:
            corrector = make_corrector(settings)
        except Exception as exc:
            print(f"\n=== {kind}: не загрузился ({exc})")
            continue
        load = time.perf_counter() - started
        print(f"\n=== {kind}: {corrector.label}, загрузка {load:.1f} с ===")
        total = 0.0
        for index, text in enumerate(texts, 1):
            started = time.perf_counter()
            fixed = corrector.correct(text)
            dt = time.perf_counter() - started
            total += dt
            print(f"[{index}] {dt * 1000:5.0f} мс  {fixed}")
        print(f"итого {total:.1f} с на {len(texts)} фраз")
        del corrector
        gc.collect()
        try:
            import torch

            torch.cuda.empty_cache()
        except Exception:
            pass
    return 0

# ---------------------------------------------------------------- движок


@dataclass(slots=True)
class Event:
    kind: str
    text: str = ""
    info: dict[str, Any] = field(default_factory=dict)


class Engine:
    """Потоки: захват и распознавание, отдельно коррекция. Наружу только события."""

    def __init__(self, settings: Settings, events: queue.Queue) -> None:
        self.settings = settings
        self.events = events
        self.asr: StreamingASR | None = None
        self.corrector: Corrector | None = None

        self._capture: threading.Thread | None = None
        self._corrector_thread: threading.Thread | None = None
        self._jobs: queue.Queue = queue.Queue()
        self._source: MicRecorder | ArraySource | None = None
        self._stop = threading.Event()
        self._recording = False
        self._session = 0
        self._raw: list[str] = []
        self._session_dirs: dict[int, Path] = {}
        self.glossary = TermGlossary(TERMS_FILE, USER_TERMS_FILE)

    # --- загрузка

    def load(self) -> None:
        try:
            if self.settings.lang == "ru":
                self._emit("status", t("status_gigaam"))
            elif self.settings.lang == "en":
                self._emit("status", t("status_gigaam_en"))
            else:
                self._emit("status", t("status_whisper", lang=self.settings.lang))
            self.asr = create_asr(self.settings)
            self.asr.warmup()
            if self.settings.corrector_enabled and self.settings.lang == "ru":
                self._emit("status", t("status_corrector", kind=self.settings.corrector_kind))
                self.corrector = make_corrector(self.settings)
            self._corrector_thread = threading.Thread(
                target=self._corrector_loop, name="corrector", daemon=True
            )
            self._corrector_thread.start()
            self._emit("ready", self.asr.device_label)
        except Exception as exc:
            self._emit("fatal", str(exc))

    # --- запись

    def start(self, device: int | None = None) -> None:
        if self.asr is None:
            raise RuntimeError("Модели ещё загружаются")
        recorder = MicRecorder(self.settings.sample_rate, self.settings.mic_block_ms, device)
        recorder.start()
        self._begin(recorder, t("listening"))

    def start_demo(self, path: str | Path) -> None:
        if self.asr is None:
            raise RuntimeError("Модели ещё загружаются")
        audio = load_audio_file(path, self.settings.sample_rate)
        block = max(1, int(self.settings.sample_rate * self.settings.mic_block_ms / 1000))
        self._begin(ArraySource(audio, block, self.settings.sample_rate), t("demo"))

    def _begin(self, source, status: str) -> None:
        self._session += 1
        self._raw = []
        if self.settings.save_sessions:
            directory = SESSIONS_DIR / time.strftime("%Y%m%d-%H%M%S")
            directory.mkdir(parents=True, exist_ok=True)
            self._session_dirs[self._session] = directory
        self._source = source
        self._stop.clear()
        self._recording = True
        self._capture = threading.Thread(
            target=self._capture_loop,
            args=(source, self._session),
            name="capture",
            daemon=True,
        )
        self._capture.start()
        self._emit("status", status)
        self._emit("started")

    def stop(self) -> None:
        self._stop.set()
        if self._source is not None:
            self._source.stop()

    @property
    def recording(self) -> bool:
        return self._recording

    def _capture_loop(self, source, session: int) -> None:
        exhausted = getattr(source, "exhaustible", False)
        collected: list[np.ndarray] = []
        try:
            while not self._stop.is_set():
                block = source.read(0.2)
                if block is None:
                    if exhausted:
                        break
                    continue
                if self.settings.save_sessions:
                    collected.append(block.copy())
                delta = self.asr.feed(block) if self.asr else ""
                if delta:
                    self._raw.append(delta)
                    self._emit("append", delta)
        except Exception as exc:
            self._emit("error", f"Запись прервана: {exc}")
        finally:
            tail = self.asr.flush() if self.asr else ""
            if tail:
                self._raw.append(tail)
                self._emit("append", tail)
            self._recording = False
            self._emit("raw_done")
            text = "".join(self._raw).strip()
            directory = self._session_dirs.get(session)
            if directory is not None:
                self._save_session(directory, text, collected)
            if session == self._session:
                self._jobs.put((session, text))

    def _save_session(self, directory: Path, raw: str, blocks: list[np.ndarray]) -> None:
        try:
            import soundfile as sf

            if blocks:
                audio = np.concatenate(blocks)
                sf.write(str(directory / "audio.wav"), audio, self.settings.sample_rate)
            (directory / "raw.txt").write_text(raw, encoding="utf-8")
        except Exception as exc:
            self._emit("error", f"Сессия не сохранена: {exc}")

    # --- коррекция

    def _corrector_loop(self) -> None:
        while True:
            job = self._jobs.get()
            if job is None:
                return
            session, text = job
            if not text:
                self._emit("final", "")
                continue
            started = time.perf_counter()
            try:
                if self.settings.lang == "ru":
                    self.glossary.reload_if_changed()
                    prepared = self.glossary.apply(text)
                else:
                    prepared = text
                fixed = self.corrector.correct(prepared) if self.corrector else prepared
            except Exception as exc:
                self._emit("error", f"Корректор: {exc}")
                fixed = text
            if self.settings.lang == "ru":
                fixed = self.glossary.apply(fixed)
            if session != self._session:
                continue
            directory = self._session_dirs.get(session)
            if directory is not None:
                try:
                    (directory / "final.txt").write_text(fixed, encoding="utf-8")
                except OSError:
                    pass
            self._emit("final", fixed, {"seconds": time.perf_counter() - started})

    def shutdown(self) -> None:
        self.stop()
        self._jobs.put(None)
        if self._capture is not None:
            self._capture.join(timeout=5)
        if self._corrector_thread is not None:
            self._corrector_thread.join(timeout=5)

    def _emit(self, kind: str, text: str = "", info: dict | None = None) -> None:
        self.events.put(Event(kind, text, info or {}))


# ---------------------------------------------------------------- окно


def rounded_points(x1: float, y1: float, x2: float, y2: float, r: float, steps: int = 10):
    points = []
    arcs = (
        (x1 + r, y1 + r, 180, 270),
        (x2 - r, y1 + r, 270, 360),
        (x2 - r, y2 - r, 0, 90),
        (x1 + r, y2 - r, 90, 180),
    )
    for cx, cy, a0, a1 in arcs:
        for i in range(steps + 1):
            angle = math.radians(a0 + (a1 - a0) * i / steps)
            points.append((cx + r * math.cos(angle), cy + r * math.sin(angle)))
    return points


class App:
    """Плавающее окно и вся логика показа. Работает в главном потоке Tk."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.events: queue.Queue[Event] = queue.Queue()
        self.actions: queue.Queue[str] = queue.Queue()
        self.engine = Engine(settings, self.events)

        self.state = "boot"
        self._height = 0
        self._shown = False
        self._drag: tuple[int, int] | None = None
        self._user_pos: tuple[int, int] | None = None
        self._typer_pending = ""
        self._typer_job = None
        self._shine_job = None
        self._reprint_job = None
        self._shine_pos = 0
        self._target = ""
        self._pos = 0
        self._last_text = ""
        self._fatal_shown = False

        self.root = tk.Tk()
        self._build_window()
        self._poll()
        threading.Thread(target=self.engine.load, name="loader", daemon=True).start()

    # --- сборка окна

    def _build_window(self) -> None:
        root = self.root
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        if self.settings.opaque:
            background = "#FFFFFF"
            root.configure(bg=background)
        else:
            background = TRANSPARENT_KEY
            root.attributes("-alpha", 0.92)
            try:
                root.attributes("-transparentcolor", TRANSPARENT_KEY)
            except tk.TclError:
                pass
            root.configure(bg=background)
        root.bind("<Escape>", self._on_escape)

        self.canvas = tk.Canvas(root, bg=background, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self.canvas.bind("<Configure>", self._on_configure)

        self.content = tk.Frame(self.canvas, bg=PANEL)
        self.content.place(x=INSET_X, y=INSET_Y, width=WINDOW_WIDTH - 2 * INSET_X, height=180)

        header = tk.Frame(self.content, bg=PANEL)
        header.pack(fill="x")

        self.font = tkfont.Font(family=FONT_FAMILY, size=FONT_SIZE)
        self.line_height = self.font.metrics("linespace")

        self.dot = tk.Canvas(header, width=10, height=10, bg=PANEL, highlightthickness=0)
        self.dot.pack(side="left")
        self.dot_id = self.dot.create_oval(1, 1, 9, 9, fill=MUTED, outline="")

        self.state_label = tk.Label(header, text=t("loading"), font=FONT_HINT, bg=PANEL, fg=MUTED)
        self.state_label.pack(side="left", padx=(8, 0))

        self.close_button = tk.Label(header, text="✕", font=FONT_HINT, bg=PANEL, fg=MUTED, cursor="hand2")
        self.close_button.pack(side="right", padx=(10, 0))
        self.close_button.bind("<Button-1>", lambda _event: self.hide())

        tk.Label(
            header,
            text=HOTKEY_LABEL,
            font=FONT_HINT,
            bg=PANEL,
            fg=MUTED,
        ).pack(side="right")

        self.text = tk.Text(
            self.content,
            wrap="word",
            font=self.font,
            bg=PANEL,
            fg=TEXT,
            bd=0,
            relief="flat",
            padx=2,
            pady=8,
            insertwidth=0,
            highlightthickness=0,
            spacing1=3,
            spacing3=3,
            selectbackground="#3B342C",
            selectforeground=TEXT,
            cursor="arrow",
        )
        self.text.pack(fill="both", expand=True)
        self.text.tag_configure("draft", foreground=DRAFT)
        self.text.tag_configure("final", foreground=TEXT)
        self.text.tag_configure("shine", background=SHINE_BG, foreground=SHINE_FG)
        self.text.tag_configure("glow", background=GLOW_BG, foreground=GLOW_FG)
        self.text.tag_configure("hint", foreground=MUTED, font=("Segoe UI", 11, "italic"))
        for sequence in ("<BackSpace>", "<Delete>", "<Return>", "<KP_Enter>"):
            self.text.bind(sequence, lambda _event: "break")
        self.text.bind("<Key>", self._readonly_key)

        for widget in (self.canvas, self.content, header, self.state_label, self.dot):
            widget.bind("<Button-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)

        self._set_state("boot", "Загружаю модели")
        self.text.insert("1.0", t("loading_hint"), "hint")

    def _readonly_key(self, event: tk.Event) -> str | None:
        if event.state & 0x4:
            return None
        if event.keysym in {"Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next"}:
            return None
        return "break"

    def _on_configure(self, event: tk.Event) -> None:
        width, height = event.width, event.height
        self.canvas.delete("panel")
        self.canvas.create_polygon(
            rounded_points(0, 0, width, height, CORNER_RADIUS),
            fill=PANEL,
            outline=PANEL_EDGE,
            width=1,
            tags="panel",
        )
        self.content.place(
            x=INSET_X,
            y=INSET_Y,
            width=max(10, width - 2 * INSET_X),
            height=max(10, height - 2 * INSET_Y),
        )

    # --- геометрия и состояния

    def _display_lines(self) -> int:
        """Считает строки по ширине шрифта: count() в Tk врёт на лету."""
        content = self.text.get("1.0", "end-1c")
        if not content.strip():
            return WINDOW_MIN_LINES
        total = 0
        for paragraph in content.split("\n"):
            current = 0.0
            lines = 1
            for word in paragraph.split(" "):
                width = self.font.measure(word + " ")
                if current and current + width > CONTENT_WIDTH:
                    lines += 1
                    current = width
                else:
                    current += width
            total += lines
        return total

    def _wanted_height(self) -> int:
        lines = max(WINDOW_MIN_LINES, min(WINDOW_MAX_LINES, self._display_lines()))
        return INSET_Y * 2 + 22 + lines * self.line_height + 16

    def _place_window(self) -> None:
        height = self._wanted_height()
        width = WINDOW_WIDTH
        if self._user_pos is not None:
            x, y = self._user_pos
        else:
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            x = (screen_w - width) // 2
            y = max(0, screen_h - height - BOTTOM_MARGIN)
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        self._height = height

    def _refresh_height(self) -> None:
        if not self._shown:
            return
        height = self._wanted_height()
        if height == self._height:
            return
        # На перепечатке окно не должно прыгать вниз на каждой букве.
        if self.state == "printing" and height < self._height:
            return
        x = self.root.winfo_x()
        y = self.root.winfo_y() + (self._height - height)
        self._user_pos = (x, y)
        self.root.geometry(f"{WINDOW_WIDTH}x{height}+{x}+{y}")
        self._height = height

    def _set_state(self, state: str, label: str) -> None:
        self.state = state
        colors = {
            "boot": MUTED,
            "idle": MUTED,
            "recording": ACCENT,
            "finishing": ACCENT,
            "correcting": ACCENT,
            "printing": OK,
            "done": OK,
            "error": "#E06C5A",
        }
        self.dot.itemconfigure(self.dot_id, fill=colors.get(state, MUTED))
        self.state_label.configure(text=label)
        if state in {"recording", "finishing", "correcting", "printing"}:
            self.state_label.configure(fg=TEXT if state != "recording" else ACCENT)
        else:
            self.state_label.configure(fg=MUTED)

    # --- показ

    def show(self) -> None:
        if not self._shown:
            self._place_window()
            self.root.deiconify()
            self.root.lift()
            self._shown = True

    def hide(self) -> None:
        if self.state == "recording":
            self.stop_recording()
        self._cancel_jobs()
        self.root.withdraw()
        self._shown = False

    def toggle(self) -> None:
        if self.state == "recording":
            self.stop_recording()
            return
        self.start_recording()

    # --- запись

    def start_recording(self) -> None:
        if self.engine.asr is None:
            self.show()
            return
        self.show()
        self._cancel_jobs()
        self.text.delete("1.0", "end")
        self._typer_pending = ""
        self._refresh_height()
        try:
            if self.settings.demo_file:
                self.engine.start_demo(self.settings.demo_file)
            else:
                self.engine.start(self.settings.input_device)
        except Exception as exc:
            self._set_state("error", t("mic_error", error=exc))
            return

    def stop_recording(self) -> None:
        if not self.engine.recording:
            return
        self._set_state("finishing", t("finishing"))
        self.engine.stop()

    # --- события движка

    def _handle(self, event: Event) -> None:
        match event.kind:
            case "status":
                if self.state == "boot":
                    self.state_label.configure(text=event.text)
            case "ready":
                if self.state == "boot":
                    self._set_state("idle", t("ready"))
                    self.text.delete("1.0", "end")
                    self.text.insert("1.0", t("ready_hint"), "hint")
                    if self.settings.demo_file:
                        self.root.after(300, self.start_recording)
            case "append":
                self._typer_pending += event.text
                self._start_typer()
            case "started":
                self._set_state("recording", t("listening"))
            case "raw_done":
                self._flush_typer()
                self._set_state("correcting", t("correcting"))
                self._start_shine()
            case "final":
                self._stop_shine()
                if not event.text.strip():
                    self._set_state("idle", t("empty"))
                    return
                self._start_reprint(event.text)
            case "error":
                self._set_state("error", event.text)
            case "fatal":
                self._set_state("error", t("load_failed"))
                self._show_fatal(event.text)

    def _show_fatal(self, message: str) -> None:
        if self._fatal_shown:
            return
        self._fatal_shown = True
        from tkinter import messagebox

        self.show()
        messagebox.showerror(t("app"), message, parent=self.root)

    # --- печать

    def _start_typer(self) -> None:
        if self._typer_job is None:
            self._typer_job = self.root.after(24, self._typer_tick)

    def _typer_tick(self) -> None:
        self._typer_job = None
        if not self._typer_pending:
            return
        backlog = len(self._typer_pending)
        step = 2 if backlog < 40 else 6 if backlog < 160 else 16
        chunk = self._typer_pending[:step]
        self._typer_pending = self._typer_pending[step:]
        self.text.insert("end-1c", chunk, ("draft",))
        self._follow_tail()
        self._refresh_height()
        if self._typer_pending:
            self._typer_job = self.root.after(24, self._typer_tick)

    def _flush_typer(self) -> None:
        if self._typer_job is not None:
            self.root.after_cancel(self._typer_job)
            self._typer_job = None
        if self._typer_pending:
            self.text.insert("end-1c", self._typer_pending, ("draft",))
            self._typer_pending = ""
            self._follow_tail()
            self._refresh_height()

    def _follow_tail(self) -> None:
        self.text.see("end")

    # --- сияние и перепечатка

    def _start_shine(self) -> None:
        self._shine_pos = 0
        self._shine()

    def _shine(self) -> None:
        self._shine_job = None
        length = len(self.text.get("1.0", "end-1c"))
        self.text.tag_remove("shine", "1.0", "end")
        if not length or self.state != "correcting":
            return
        width = 28
        start = self._shine_pos % length
        end = min(length, start + width)
        self.text.tag_add("shine", f"1.0+{start}c", f"1.0+{end}c")
        if end - start < width and length > width:
            self.text.tag_add("shine", "1.0", f"1.0+{width - (end - start)}c")
        self._shine_pos += 9
        self._shine_job = self.root.after(26, self._shine)

    def _stop_shine(self) -> None:
        if self._shine_job is not None:
            self.root.after_cancel(self._shine_job)
            self._shine_job = None
        self.text.tag_remove("shine", "1.0", "end")

    def _start_reprint(self, target: str) -> None:
        self._cancel_jobs()
        self.text.delete("1.0", "end")
        self.text.configure(fg=TEXT)
        self._target = target
        self._pos = 0
        self._set_state("printing", t("printing"))
        self._reprint_job = self.root.after(30, self._reprint_tick)

    def _reprint_tick(self) -> None:
        self._reprint_job = None
        if self._pos >= len(self._target):
            self._finish_reprint()
            return
        chunk = self._target[self._pos : self._pos + 4]
        begin = self.text.index("end-1c")
        self.text.insert("end-1c", chunk, ("final",))
        end = self.text.index("end-1c")
        self.text.tag_add("glow", begin, end)
        self.root.after(380, lambda b=begin, e=end: self.text.tag_remove("glow", b, e))
        self._pos += len(chunk)
        self._follow_tail()
        self._refresh_height()
        self._reprint_job = self.root.after(18, self._reprint_tick)

    def _finish_reprint(self) -> None:
        self.text.tag_remove("glow", "1.0", "end")
        self._last_text = self._target
        if not copy_to_clipboard(self._target):
            self.root.clipboard_clear()
            self.root.clipboard_append(self._target)
        self._set_state("done", t("done"))
        self._refresh_height()

    # --- служебное

    def _cancel_jobs(self) -> None:
        for name in ("_typer_job", "_shine_job", "_reprint_job"):
            job = getattr(self, name)
            if job is not None:
                self.root.after_cancel(job)
                setattr(self, name, None)
        self.text.tag_remove("shine", "1.0", "end")
        self.text.tag_remove("glow", "1.0", "end")

    def _drag_start(self, event: tk.Event) -> None:
        self._drag = (event.x_root - self.root.winfo_x(), event.y_root - self.root.winfo_y())

    def _drag_move(self, event: tk.Event) -> None:
        if self._drag is None:
            return
        x = event.x_root - self._drag[0]
        y = event.y_root - self._drag[1]
        self._user_pos = (x, y)
        self.root.geometry(f"+{x}+{y}")

    def _on_escape(self, _event: tk.Event) -> str:
        if self.state == "recording":
            self.stop_recording()
        else:
            self.hide()
        return "break"

    def _poll(self) -> None:
        try:
            while True:
                self._dispatch(self.actions.get_nowait())
        except queue.Empty:
            pass
        try:
            while True:
                self._handle(self.events.get_nowait())
        except queue.Empty:
            pass
        self.root.after(40, self._poll)

    def _dispatch(self, action: str) -> None:
        if action == "toggle":
            self.toggle()
        elif action == "show":
            self.show()
        elif action == "hide":
            self.hide()
        elif action == "quit":
            self.quit()

    def quit(self) -> None:
        try:
            self._cancel_jobs()
            self.engine.shutdown()
        finally:
            self.root.destroy()

# ---------------------------------------------------------------- трей и клавиши


def tray_icon():
    """Заглушка иконки: микрофон в тёплой рамке. Замените на свой значок."""
    from PIL import Image, ImageDraw

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((4, 4, 60, 60), radius=16, fill=PANEL, outline=ACCENT, width=3)
    draw.rounded_rectangle((26, 15, 38, 36), radius=6, fill=ACCENT)
    draw.arc((18, 26, 46, 50), start=0, end=180, fill=ACCENT, width=3)
    draw.line((32, 50, 32, 55), fill=ACCENT, width=3)
    return image


def open_terms_file() -> None:
    """Открывает личный словарь терминов; создаёт пустой, если его ещё нет."""
    import subprocess

    USER_DIR.mkdir(parents=True, exist_ok=True)
    if not USER_TERMS_FILE.exists():
        USER_TERMS_FILE.write_text('{\n  "Kubernetes": ["кубернетес"]\n}\n', encoding="utf-8")
    subprocess.Popen(["notepad.exe", str(USER_TERMS_FILE)])


def start_tray(app: App):
    import pystray

    icon = pystray.Icon(
        "dictation",
        tray_icon(),
        t("app"),
        menu=pystray.Menu(
            pystray.MenuItem(t("tray_dictate"), lambda: app.actions.put("toggle"), default=True),
            pystray.MenuItem(t("tray_show"), lambda: app.actions.put("show")),
            pystray.MenuItem(t("tray_hide"), lambda: app.actions.put("hide")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("tray_terms"), lambda: open_terms_file()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("tray_quit"), lambda: app.actions.put("quit")),
        ),
    )
    threading.Thread(target=icon.run, name="tray", daemon=True).start()
    return icon


def start_hotkey(app: App):
    """Ctrl+Alt+D по коду клавиши: с русской раскладкой буква 'd' даёт 'в',
    поэтому сравнивать символы нельзя."""
    from pynput import keyboard

    held: set[str] = set()
    fired = False

    def modifier(key) -> str | None:
        if key in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r, keyboard.Key.ctrl):
            return "ctrl"
        if key in (keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr, keyboard.Key.alt):
            return "alt"
        return None

    def on_press(key):
        nonlocal fired
        name = modifier(key)
        if name is not None:
            held.add(name)
            return
        if getattr(key, "vk", None) == HOTKEY_VK and {"ctrl", "alt"} <= held and not fired:
            fired = True
            app.actions.put("toggle")

    def on_release(key):
        nonlocal fired
        name = modifier(key)
        if name is not None:
            held.discard(name)
            return
        if getattr(key, "vk", None) == HOTKEY_VK:
            fired = False

    listener = keyboard.Listener(on_press=on_press, on_release=on_release)
    listener.start()
    return listener


def _dpi_awareness() -> None:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        pass


_MUTEX = None


def _already_running() -> bool:
    """Не даёт запустить вторую копию: иначе два трея и два перехвата клавиши."""
    global _MUTEX
    try:
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_wchar_p]
        _MUTEX = kernel32.CreateMutexW(None, False, "Local\\DictationAppInstance")
        return kernel32.GetLastError() == 183  # ERROR_ALREADY_EXISTS
    except Exception:
        return False


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(description="Local dictation: tray, global hotkey, floating window")
    parser.add_argument("--demo", metavar="FILE", help="replay an audio file instead of the microphone")
    parser.add_argument("--lang", choices=("ru", "en", "multi"), default="ru", help="dictation language")
    parser.add_argument("--no-correct", action="store_true", help="disable the corrector")
    parser.add_argument("--corrector", choices=sorted(CORRECTOR_MODELS), help="which corrector to use")
    parser.add_argument("--save-sessions", action="store_true", help="save audio and texts to .sessions/")
    parser.add_argument("--opaque", action="store_true", help="opaque background for demo recording")
    parser.add_argument("--compare", metavar="FILE", help="compare correctors on a file and exit")
    parser.add_argument("--kinds", default="sage95,sagelarge,qwen,vikhr", help="corrector list for --compare")
    args = parser.parse_args(argv)

    if args.compare:
        kinds = [kind.strip() for kind in args.kinds.split(",") if kind.strip() in CORRECTOR_MODELS]
        return compare_correctors(Path(args.compare), kinds)

    settings = Settings()
    settings.demo_file = args.demo
    settings.lang = args.lang
    set_language(settings.lang)
    if args.corrector:
        settings.corrector_kind = args.corrector
    settings.save_sessions = args.save_sessions
    settings.opaque = args.opaque
    if args.no_correct:
        settings.corrector_enabled = False

    _dpi_awareness()
    if _already_running():
        print(t("already_running"))
        return 0
    app = App(settings)
    icon = start_tray(app)
    listener = start_hotkey(app)
    try:
        app.root.mainloop()
    finally:
        try:
            listener.stop()
        finally:
            icon.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())


