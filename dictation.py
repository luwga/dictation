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
import json
import math
import os
import queue
import re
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
    # Микрофон из трея: имя устройства важнее индекса, индекс PortAudio
    # меняется после переподключения гарнитуры или установки драйвера.
    input_device: int | None = None
    input_device_name: str = ""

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

    # Режим обработки: raw | clean | natural | polish | developer.
    # raw и clean работают без LLM; natural/polish/developer требуют редактор.
    mode: str = "clean"
    # Аварийный выключатель нейросети: с False режимы natural/polish/developer
    # откатываются на SAGE, чтобы диктовка работала и без модели.
    llm_enabled: bool = True
    # Куски длиннее этого режутся по предложениям: модель не должна получать
    # текст, который не влезет в её 512 токенов ответа.
    editor_max_chars: int = 1500
    editor_max_new_tokens: int = 512

    # Профиль компьютера: basic (только GigaAM + SAGE), extended (+ Qwen),
    # custom (что пользователь сам включил).
    profile: str = "custom"
    # Какие режимы показывать в интерфейсе. raw и clean есть всегда.
    visible_modes: tuple[str, ...] = ("raw", "clean", "natural", "polish", "developer")
    # Через сколько минут простоя выгружать модель. 0 — не выгружать.
    auto_unload_minutes: int = 15
    # Первый запуск: предложить профиль по железу, но не навязывать.
    profile_suggested: bool = False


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
# Выбор микрофона из трея: живёт рядом с личным словарём и переживает обновления.
USER_SETTINGS_FILE = USER_DIR / "settings.json"
MODEL_CACHE.mkdir(parents=True, exist_ok=True)
HF_CACHE.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("HF_HOME", str(HF_CACHE))
os.environ.setdefault("HF_HUB_DOWNLOAD_TIMEOUT", "120")
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")

# ---------------------------------------------------------------- режимы
#
# Гибрид: SAGE остаётся на clean (он точнее и в 5 раз дешевле любой LLM —
# см. experiments/REPORT.md), а переписывающие режимы идут через Qwen3-1.7B.
# Формула взята из замеров, а не из общих соображений.

MODES = ("raw", "clean", "natural", "polish", "developer")

# Режимы, которым нужна LLM.
LLM_MODES = ("natural", "polish", "developer")

# Короткая подпись режима в шапке окна: полные названия не помещаются.
MODE_SHORT = {
    "raw": "Raw",
    "clean": "Clean",
    "natural": "Natural",
    "polish": "Polish",
    "developer": "Dev",
}

# Промпт под каждый режим: natural/polish — подробный, developer — короткий.
# Проверено замерами: с подробным промптом Qwen3-1.7B в режиме developer
# возвращает текст без изменений в 63% случаев, с коротким — в 7%.
STATUS_BUSY = {'recording', 'finishing', 'correcting', 'printing'}

MODE_PROMPT_KIND = {
    "natural": "detailed",
    "polish": "detailed",
    "developer": "short",
}

# Редактор: та же модель и та же конфигурация, что в экспериментах.
EDITOR_REPO = "Qwen/Qwen3-1.7B"
EDITOR_DIR = MODEL_CACHE / "qwen3-1.7b"
# Куда могли лечь веса: основная папка и раскладка из экспериментов.
EDITOR_ALT_DIRS = (MODEL_CACHE / "ms" / "Qwen--Qwen3-1.7B",)
EDITOR_FILES = (
    "model.safetensors.index.json",
    "config.json",
    "generation_config.json",
    "tokenizer_config.json",
    "tokenizer.json",
    "vocab.json",
    "merges.txt",
    "model-00001-of-00002.safetensors",
    "model-00002-of-00002.safetensors",
)
EDITOR_REQUIRED = ("config.json", "tokenizer.json", "model.safetensors.index.json")

# Профили: базовый живёт без Qwen вообще, расширенный включает AI-режимы.
PROFILES = ("basic", "extended", "custom")

PROFILE_MODES = {
    "basic": ("raw", "clean"),
    "extended": ("raw", "clean", "natural", "polish", "developer"),
}

# Сколько VRAM нужно редактору и уже загруженному SAGE.
EDITOR_VRAM_GB = 4.4
SAGE_VRAM_GB = 1.5
# Запас сверх необходимого, ниже которого стоит предупредить (не запретить).
TIGHT_VRAM_GB = 1.6


def detect_capabilities() -> dict:
    """Что есть у машины: видеокарта, свободная VRAM, системная память.

    Название видеокарты не используется: важно не «RTX 5060», а сколько
    памяти реально свободно прямо сейчас.
    """
    caps = {
        "cuda": False,
        "gpu": "",
        "vram_total_gb": 0.0,
        "vram_free_gb": 0.0,
        "gpu_util": None,
        "ram_gb": 0.0,
    }
    try:
        import torch

        if torch.cuda.is_available():
            caps["cuda"] = True
            caps["gpu"] = torch.cuda.get_device_name(0)
            free, total = torch.cuda.mem_get_info()
            caps["vram_free_gb"] = round(free / 1024**3, 1)
            caps["vram_total_gb"] = round(total / 1024**3, 1)
    except Exception:  # noqa: BLE001
        pass
    try:
        import psutil

        caps["ram_gb"] = round(psutil.virtual_memory().total / 1024**3, 1)
    except Exception:  # noqa: BLE001
        pass
    # Загрузка карты — только для текста предупреждения, на выбор профиля не влияет.
    try:
        import shutil
        import subprocess

        nvidia = shutil.which("nvidia-smi")
        if nvidia:
            out = subprocess.run(
                [nvidia, "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                capture_output=True, text=True, errors="replace", timeout=5,
            ).stdout.strip().splitlines()
            if out and out[0].strip().isdigit():
                caps["gpu_util"] = int(out[0].strip())
    except Exception:  # noqa: BLE001
        pass
    return caps


def suggest_profile(caps: dict) -> tuple[str, str]:
    """Профиль по железу и человеческая причина. Ничего не запрещает.

    Считаем не «хватит ли на модель», а «хватит ли на модель вместе с уже
    работающим распознаванием»: SAGE занимает свою память постоянно.
    """
    if not caps.get("cuda"):
        return "basic", "videocard-missing"
    free = float(caps.get("vram_free_gb") or 0.0)
    ram = float(caps.get("ram_gb") or 0.0)
    need = EDITOR_VRAM_GB + SAGE_VRAM_GB
    if free and free < need:
        return "basic", "low-vram"
    if ram and ram < 12.0:
        return "basic", "low-ram"
    if free < need + TIGHT_VRAM_GB:
        return "extended", "tight-vram"
    return "extended", "ok"


def apply_profile(settings: Settings, profile: str) -> None:
    """Профиль задаёт умолчания; пользователь потом может менять их вручную."""
    if profile not in PROFILES:
        profile = "custom"
    settings.profile = profile
    if profile == "basic":
        settings.llm_enabled = False
        settings.visible_modes = PROFILE_MODES["basic"]
        if settings.mode not in PROFILE_MODES["basic"]:
            settings.mode = "clean"
    elif profile == "extended":
        settings.llm_enabled = True
        settings.visible_modes = PROFILE_MODES["extended"]
    # custom: ничего не навязываем, состав режимов остаётся прежним
    settings.visible_modes = visible_modes(settings)


def visible_modes(settings: Settings) -> tuple[str, ...]:
    """Какие режимы вообще показывать. raw и clean — всегда.

    AI-режимы не показываем, если выключена нейросеть: иначе пользователь
    выбирает режим, который заведомо работает как Clean.
    """
    shown = ["raw", "clean"]
    if settings.lang == "ru" and settings.llm_enabled:
        for mode in LLM_MODES:
            if mode in settings.visible_modes:
                shown.append(mode)
    return tuple(mode for mode in MODES if mode in shown)


def mode_reason(settings: Settings, mode: str) -> str | None:
    """Почему режим недоступен. None — доступен."""
    if mode in ("raw", "clean"):
        return None
    if settings.lang != "ru":
        return t("why_lang")
    if not settings.llm_enabled:
        return t("why_llm_off")
    if not editor_available():
        return t("why_no_model")
    return None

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
        "demo_error": "Демо-файл не читается: {path}",
        "status_gigaam": "Загружаю GigaAM-v4",
        "status_gigaam_en": "Загружаю GigaAM-v4 (английский)",
        "status_whisper": "Загружаю Whisper ({lang})",
        "status_corrector": "Загружаю корректор ({kind})",
        "corrector_failed": "Корректор не загрузился ({error}): текст будет как распознан",
        "mode_ai_off_hint": "AI выключено — включите в настройках",
        "tray_dictate": "Диктовать",
        "tray_show": "Показать окно",
        "tray_hide": "Скрыть",
        "tray_terms": "Словарь терминов",
        "tray_mic": "Микрофон",
        "edit": "правка",
        "edit_done": "готово",
        "editing": "Правлю текст: Esc или Ctrl+Enter сохраняет",
        "edit_after_done": "Править можно после «Готово, текст в буфере»",
        "mic_none": "Микрофоны не найдены",
        "mic_changed": "Микрофон: {name}",
        "mic_next_time": "Микрофон {name} включится со следующей диктовки",
        "tray_mode": "Режим",
        "tray_llm": "Нейросеть для Natural, Polish, Developer",
        "tray_editor": "Модель редактирования",
        "tray_download_editor": "Скачать модель редактирования ({size})",
        "tray_unload_editor": "Выгрузить модель из памяти",
        "mode_raw": "Raw — как распознано, без правки",
        "mode_clean": "Clean — знаки, регистр, ошибки распознавания",
        "mode_natural": "Natural — речь становится письменной",
        "mode_polish": "Polish — аккуратнее структура и формулировки",
        "mode_developer": "Developer — термины и код латиницей",
        "mode_changed": "Режим: {mode}",
        "mode_llm_off": "AI-редактирование выключено; режим переключён на Clean",
        "mode_llm_on": "Нейросеть включена",
        "mode_llm_off_keep": "AI-редактирование выключено",
        "editor_loading": "Загружаю модель редактирования",
        "editor_ready": "Модель редактирования готова",
        "editor_unloaded": "Модель редактирования выгружена",
        "editor_missing": "Модели редактирования нет: скачайте её из меню в трее",
        "editor_failed": "Модель редактирования не загрузилась: {error}",
        "editor_oom": "Не хватает видеопамяти для AI-редактирования. Текст обработан SAGE. Поможет режим Raw или Clean без модели",
        "editor_busy": "Модель как раз обрабатывает текст — выгрузить её сейчас нельзя",
        "editor_lang_only_ru": "AI-редактирование работает только для русского языка",
        "why_lang": "только для русского языка",
        "why_llm_off": "AI-редактирование выключено в настройках",
        "why_no_model": "модель не скачана",
        "mode_unchanged": "Текст проверен, изменения не требуются",
        "mode_changed_text": "Текст изменён",
        "mode_failed:": "",
        "mode_fallback": "AI не справилась, оставлен текст SAGE",
        "profile_basic": "Базовый: GigaAM + SAGE, без AI",
        "profile_extended": "Расширенный: ещё Natural, Polish, Developer",
        "profile_custom": "Пользовательский",
        "profile_suggested": "Подобрана базовая конфигурация: {reason}. AI-редактирование можно включить в настройках",
        "prof_reason_videocard-missing": "видеокарта NVIDIA не найдена",
        "prof_reason_low-vram": "свободной видеопамяти мало",
        "prof_reason_low-ram": "мало оперативной памяти",
        "prof_reason_tight-vram": "видеопамяти впритык",
        "prof_reason_ok": "памяти достаточно",
        "settings_title": "AI и обработка",
        "settings_profile": "Конфигурация",
        "settings_ai": "AI-редактирование (Natural, Polish, Developer)",
        "settings_model": "Модель Qwen3-1.7B",
        "settings_model_missing": "не скачана (3.8 ГБ)",
        "settings_model_unloaded": "скачана, выгружена из памяти",
        "settings_model_loading": "загружается…",
        "settings_model_ready": "загружена и готова",
        "settings_model_error": "ошибка: {error}",
        "settings_download": "Скачать модель (3.8 ГБ)",
        "settings_load": "Загрузить в память",
        "settings_unload": "Выгрузить из памяти",
        "settings_default_mode": "Режим по умолчанию",
        "settings_modes": "Показывать режимы",
        "settings_autounload": "Выгружать модель из памяти после простоя",
        "settings_autounload_never": "никогда",
        "settings_autounload_min": "{minutes} мин",
        "settings_close": "Закрыть",
        "settings_need_model": "Для этого режима нужна модель: скачайте её кнопкой выше",
        "settings_downloading": "Идёт скачивание — {percent}%",
        "settings_lang_note": "AI-режимы доступны только для русского языка",
        "tray_settings": "Настройки…",
        "settings_device": "Устройство: {device}, свободно {free} ГБ видеопамяти",
        "settings_device_cpu": "Видеокарта NVIDIA не найдена: AI-редактирование будет очень медленным",
        "mode_unavailable": "{name} ({reason})",
        "editor_progress": "Скачиваю модель редактирования: {done}%",
        "editor_downloaded": "Модель редактирования скачана",
        "editor_download_failed": "Не удалось скачать модель редактирования: {error}",
        "editor_downloading": "Идёт скачивание модели редактирования",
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
        "demo_error": "Cannot read the demo file: {path}",
        "status_gigaam": "Loading GigaAM-v4",
        "status_gigaam_en": "Loading GigaAM-v4 (English)",
        "status_whisper": "Loading Whisper ({lang})",
        "status_corrector": "Loading corrector ({kind})",
        "corrector_failed": "Corrector failed to load ({error}): text stays as recognised",
        "mode_ai_off_hint": "AI editing is off — turn it on in settings",
        "tray_dictate": "Dictate",
        "tray_show": "Show window",
        "tray_hide": "Hide",
        "tray_terms": "Terms dictionary",
        "tray_mic": "Microphone",
        "edit": "edit",
        "edit_done": "done",
        "editing": "Editing: Esc or Ctrl+Enter saves",
        "edit_after_done": "Editing is available once the text is done",
        "mic_none": "No microphones found",
        "mic_changed": "Microphone: {name}",
        "mic_next_time": "Microphone {name} will be used from the next dictation",
        "tray_mode": "Mode",
        "tray_llm": "AI editing for Natural, Polish, Developer",
        "tray_editor": "Editing model",
        "tray_download_editor": "Download editing model ({size})",
        "tray_unload_editor": "Unload editing model",
        "mode_raw": "Raw — exactly as recognized",
        "mode_clean": "Clean — punctuation, case, recognition errors",
        "mode_natural": "Natural — spoken speech becomes written text",
        "mode_polish": "Polish — tidier structure and wording",
        "mode_developer": "Developer — terms and code in Latin script",
        "mode_changed": "Mode: {mode}",
        "mode_llm_off": "AI editing is off; mode switched to Clean",
        "mode_llm_on": "AI editing enabled",
        "mode_llm_off_keep": "AI editing is off",
        "editor_loading": "Loading the editing model",
        "editor_ready": "Editing model is ready",
        "editor_unloaded": "Editing model unloaded",
        "editor_missing": "Editing model is not installed: download it from the tray menu",
        "editor_failed": "Editing model failed to load: {error}",
        "editor_oom": "Not enough video memory for AI editing. The text was processed by SAGE; Raw or Clean will work",
        "editor_busy": "The model is busy processing text right now — cannot unload it",
        "editor_lang_only_ru": "AI editing works for Russian only",
        "why_lang": "Russian only",
        "why_llm_off": "AI editing is off in settings",
        "why_no_model": "model not downloaded",
        "mode_unchanged": "Text checked, no changes needed",
        "mode_changed_text": "Text changed",
        "mode_failed:": "",
        "mode_fallback": "AI failed, SAGE text kept",
        "profile_basic": "Basic: GigaAM + SAGE, no AI",
        "profile_extended": "Extended: plus Natural, Polish, Developer",
        "profile_custom": "Custom",
        "profile_suggested": "Basic configuration selected: {reason}. You can enable AI editing in settings",
        "prof_reason_videocard-missing": "no NVIDIA GPU found",
        "prof_reason_low-vram": "not much free VRAM",
        "prof_reason_low-ram": "not much RAM",
        "prof_reason_tight-vram": "VRAM is tight",
        "prof_reason_ok": "enough memory",
        "settings_title": "AI and processing",
        "settings_profile": "Configuration",
        "settings_ai": "AI editing (Natural, Polish, Developer)",
        "settings_model": "Qwen3-1.7B model",
        "settings_model_missing": "not downloaded (3.8 GB)",
        "settings_model_unloaded": "downloaded, not loaded",
        "settings_model_loading": "loading…",
        "settings_model_ready": "loaded and ready",
        "settings_model_error": "error: {error}",
        "settings_download": "Download model (3.8 GB)",
        "settings_load": "Load into memory",
        "settings_unload": "Unload from memory",
        "settings_default_mode": "Default mode",
        "settings_modes": "Show modes",
        "settings_autounload": "Unload the model after idle",
        "settings_autounload_never": "never",
        "settings_autounload_min": "{minutes} min",
        "settings_close": "Close",
        "settings_need_model": "This mode needs the model: download it with the button above",
        "settings_downloading": "Downloading — {percent}%",
        "settings_lang_note": "AI modes are available for Russian only",
        "tray_settings": "Settings…",
        "settings_device": "Device: {device}, {free} GB of video memory free",
        "settings_device_cpu": "No NVIDIA GPU found: AI editing will be very slow",
        "mode_unavailable": "{name} ({reason})",
        "editor_progress": "Downloading the editing model: {done}%",
        "editor_downloaded": "Editing model downloaded",
        "editor_download_failed": "Could not download the editing model: {error}",
        "editor_downloading": "Editing model download in progress",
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


# ---------------------------------------------------------------- выбор микрофона

# Иерархия Host API: WASAPI даёт полные имена, MME и DirectSound режут их до
# 31 символа, WDM-KS показывает микрофоны только на запись и дублирует всё.
HOST_PREFERENCE = {2: 0, 1: 1, 0: 2}


def _shorten(name: str, limit: int = 44) -> str:
    return name if len(name) <= limit else name[: limit - 1] + "…"


def input_devices() -> list[tuple[int, str]]:
    """Все входы с индексами PortAudio, без обрезки имён."""
    try:
        import sounddevice as sd

        devices = sd.query_devices()
    except Exception:
        return []
    return [
        (index, str(device.get("name", "")).strip())
        for index, device in enumerate(devices)
        if int(device.get("max_input_channels", 0)) > 0 and str(device.get("name", "")).strip()
    ]


def list_input_devices() -> list[tuple[int, str]]:
    """Микрофоны для меню трея: [(индекс PortAudio, имя)] без дублей."""
    try:
        import sounddevice as sd

        devices = sd.query_devices()
    except Exception:
        return []
    result: list[tuple[int, str]] = []
    seen: set[str] = set()
    for index, device in enumerate(devices):
        if int(device.get("max_input_channels", 0)) < 1:
            continue
        name = str(device.get("name", "")).strip()
        if not name:
            continue
        key = re.sub(r"\s+", " ", name).lower()
        if key in seen:
            continue
        seen.add(key)
        result.append((index, _shorten(name)))
    return result


def match_device(devices: list[tuple[int, str]], name: str) -> int | None:
    """Ищет микрофон по имени. Имя может быть обрезано: сравнение регистронезависимое."""
    if not name:
        return None
    needle = re.sub(r"\s+", " ", name).strip().lower().rstrip("…")
    if not needle:
        return None
    for index, device_name in devices:
        if re.sub(r"\s+", " ", device_name).strip().lower() == needle:
            return index
    candidates = []
    for index, device_name in devices:
        haystack = re.sub(r"\s+", " ", device_name).strip().lower().rstrip("…")
        if haystack.startswith(needle) or needle.startswith(haystack):
            try:
                import sounddevice as sd

                host = int(sd.query_devices(index).get("hostapi", 3))
            except Exception:
                host = 3
            candidates.append((HOST_PREFERENCE.get(host, 3), index))
    return min(candidates)[1] if candidates else None


def load_user_settings() -> dict:
    try:
        data = json.loads(USER_SETTINGS_FILE.read_text(encoding="utf-8"))
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def save_user_settings(values: dict) -> None:
    USER_DIR.mkdir(parents=True, exist_ok=True)
    values = dict(values)
    if not values.get("input_device_name"):
        values.pop("input_device_name", None)
    USER_SETTINGS_FILE.write_text(json.dumps(values, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def remember_device(settings: Settings, device: int) -> None:
    """Запоминает микрофон: имя — основной ключ, индекс — запасной для одинаковых имён."""
    devices = dict(input_devices())
    name = devices.get(device)
    settings.input_device = device
    settings.input_device_name = name or ""
    values = load_user_settings()
    values["input_device"] = device
    values["input_device_name"] = settings.input_device_name
    save_user_settings(values)


def load_device_choice(settings: Settings) -> None:
    values = load_user_settings()
    name = values.get("input_device_name")
    settings.input_device_name = name if isinstance(name, str) else ""
    stored = values.get("input_device")
    settings.input_device = stored if isinstance(stored, int) and not isinstance(stored, bool) else None


def apply_stored_device(settings: Settings) -> None:
    """Переводит сохранённое имя в текущий индекс: после переподключения индекс сдвигается."""
    devices = input_devices()
    index = match_device(devices, settings.input_device_name)
    if index is not None:
        settings.input_device = index
        return
    if settings.input_device is not None and any(settings.input_device == item for item, _ in devices):
        return
    # Микрофон отключён: пусть приложение возьмёт системный по умолчанию,
    # а выбор останется в файле и сработает снова, когда устройство вернётся.
    settings.input_device = None


def remember_mode(settings: Settings) -> None:
    """Режим, профиль и настройки AI переживают перезапуск.

    Сохраняется выбор пользователя (`visible_modes`), а не вычисленный набор:
    иначе выключение AI навсегда затирает отметки режимов в интерфейсе.
    """
    values = load_user_settings()
    values["mode"] = settings.mode
    values["llm_enabled"] = bool(settings.llm_enabled)
    values["profile"] = settings.profile
    values["visible_modes"] = list(settings.visible_modes)
    values["auto_unload_minutes"] = int(settings.auto_unload_minutes)
    values["profile_suggested"] = bool(settings.profile_suggested)
    save_user_settings(values)


def load_mode_choice(settings: Settings) -> None:
    values = load_user_settings()
    mode = values.get("mode")
    if isinstance(mode, str) and mode in MODES:
        settings.mode = mode
    enabled = values.get("llm_enabled")
    if isinstance(enabled, bool):
        settings.llm_enabled = enabled
    profile = values.get("profile")
    if isinstance(profile, str) and profile in PROFILES:
        settings.profile = profile
    shown = values.get("visible_modes")
    if isinstance(shown, list):
        picked = tuple(item for item in shown if isinstance(item, str) and item in MODES)
        if picked:
            settings.visible_modes = tuple(mode for mode in MODES if mode in picked)
    minutes = values.get("auto_unload_minutes")
    if isinstance(minutes, int) and not isinstance(minutes, bool) and minutes >= 0:
        settings.auto_unload_minutes = minutes
    settings.profile_suggested = bool(values.get("profile_suggested"))
    # Режим мог остаться от конфигурации, где он был доступен: не показываем
    # выбранным то, чего в интерфейсе нет.
    if settings.mode not in visible_modes(settings):
        settings.mode = "clean"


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


# ---------------------------------------------------------------- редактор LLM
#
# Промпты перенесены ДОСЛОВНО из experiments/harness/prompts.py: на них получены
# замеры из experiments/REPORT.md, и менять их без нового прогона нельзя.
# tests/test_modes.py сверяет эти строки с экспериментальными — если текст
# разойдётся, тест упадёт.

BASE_RULES = (
    "Ты — редактор, а не автор. Твоя работа — выправить текст, а не написать новый.\n"
    "Правила:\n"
    "- Не добавляй факты, числа, имена, даты и подробности, которых нет в исходнике.\n"
    "- Не удаляй смысл и важные детали.\n"
    "- Не объясняй, что сделал. Не пиши вступлений и выводов.\n"
    "- Верни только готовый текст, без кавычек, без markdown, без списков.\n"
    "- Если не уверен в правке — оставь как в исходнике."
)

OUTPUT_RULE = "Верни только отредактированный текст."

MODE_TASK = {
    "natural": (
        "Перепиши разговорную речь как естественный письменный текст: убери слова-паразиты, "
        "ненужные повторы и оговорки, поправь неудачные конструкции, сделай предложения читаемыми. "
        "Смысл, факты и важные детали сохрани полностью."
    ),
    "polish": (
        "Отредактируй текст глубже: улучши структуру предложений и формулировки, повысь "
        "читаемость, но сохрани смысл и намерение автора. Ничего не добавляй от себя."
    ),
    "developer": (
        "Приведи технический текст в порядок: названия технологий пиши правильно латиницей "
        "(GitHub, Docker, PyTorch, CUDA, Python, API), английские термины не переводи, "
        "команды, пути, имена переменных и фрагменты кода сохрани дословно. "
        "Смешанную русско-английскую речь оставь смешанной."
    ),
}


def editor_prompt(mode: str) -> str:
    """Системный промпт режима. Ровно те же строки, что в экспериментах."""
    if mode not in MODE_PROMPT_KIND:
        raise ValueError(f"Режим {mode} не использует LLM")
    task = MODE_TASK[mode]
    if MODE_PROMPT_KIND[mode] == "short":
        return f"Ты редактор русского текста после распознавания речи. {task} {OUTPUT_RULE}"
    return f"{BASE_RULES}\n\nЗадача режима «{mode}»:\n{task}\n\n{OUTPUT_RULE}"


class EditorNotAvailable(RuntimeError):
    """Модели нет или она не поднялась. Вызывающий обязан деградировать, а не падать."""


_FENCE = re.compile(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```$", re.S)
_THINK = re.compile(r"<\|?(?:think|analysis)\|?>.*?<\|?/(?:think|analysis)\|?>", re.S)
_THINK_TAIL = re.compile(r"^.*?<\|?/(?:think|analysis)\|?>\s*", re.S)
_PREAMBLE = re.compile(
    r"^(?:конечно[,!.]?|хорошо[,!.]?|вот (?:исправленный|отредактированный|готовый) текст[:.]?|"
    r"исправленный текст[:.]?|отредактированный текст[:.]?)\s*",
    re.I,
)


def clean_editor_output(text: str) -> str:
    """Убирает обёртки и вежливые вступления, не трогая сам текст."""
    result = text.strip()
    result = _THINK.sub("", result)
    result = _THINK_TAIL.sub("", result)
    fence = _FENCE.match(result)
    if fence:
        result = fence.group(1).strip()
    result = _PREAMBLE.sub("", result).strip()
    for opener, closer in (('"', '"'), ("«", "»"), ("„", "“")):
        if len(result) > 1 and result.startswith(opener) and result.endswith(closer):
            result = result[len(opener) : -len(closer)].strip()
    return result


MANIFEST_NAME = ".manifest.json"
# Пока идёт скачивание, набор весов не считается установленным.
DOWNLOADING_NAME = ".downloading"
DOWNLOAD_CHUNK = 64 * 1024 * 1024


def _index_shards(root: Path) -> list[str]:
    """Какие шарды перечислены в индексе весов."""
    try:
        data = json.loads((root / "model.safetensors.index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    weights = data.get("weight_map") if isinstance(data, dict) else None
    return sorted(set(weights.values())) if isinstance(weights, dict) else []


def read_manifest(root: Path) -> dict[str, int]:
    try:
        data = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return {}
    return {str(name): int(size) for name, size in files.items() if isinstance(size, int)}


def write_manifest(root: Path, sizes: dict[str, int]) -> None:
    payload = {"repo": EDITOR_REPO, "files": sizes}
    try:
        (root / MANIFEST_NAME).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def editor_root() -> Path | None:
    """Папка с целыми весами редактора.

    Неполный набор моделью не считается: пустые файлы, отсутствующий шард из
    индекса или размер, разошедшийся с манифестом, — это «не скачана».
    """
    for candidate in (EDITOR_DIR, *EDITOR_ALT_DIRS):
        if (candidate / DOWNLOADING_NAME).exists():
            # Качается прямо сейчас: половина шарда не должна грузиться.
            continue
        if not all((candidate / name).is_file() for name in EDITOR_REQUIRED):
            continue
        if any((candidate / name).stat().st_size == 0 for name in EDITOR_REQUIRED):
            continue
        shards = _index_shards(candidate)
        if shards:
            if not all(
                (candidate / shard).is_file() and (candidate / shard).stat().st_size > 0
                for shard in shards
            ):
                continue
        manifest = read_manifest(candidate)
        broken = [
            name for name, size in manifest.items()
            if (candidate / name).is_file() and (candidate / name).stat().st_size != size
        ]
        if broken:
            continue
        return candidate
    return None


def editor_available() -> bool:
    return editor_root() is not None


def editor_disk_size() -> float:
    """Размер весов на диске в гигабайтах — для меню и настроек."""
    root = editor_root()
    if root is None:
        return 0.0
    total = sum(
        path.stat().st_size for path in root.rglob("*")
        if path.is_file() and path.suffix in {".safetensors", ".bin", ".json", ".txt", ".model"}
    )
    return total / 1024**3


def reject_output(text: str, result: str) -> bool:
    """Ответ модели — не правка, а переписывание/вырождение? Тогда его не берём.

    Три случая: пустой ответ, текст заметно длиннее входа и дословное
    дублирование входа (так модели вырождаются при плохом сэмплинге).
    """
    if not result.strip():
        return True
    if len(result) > max(len(text) * 2.5, len(text) + 40):
        return True
    stripped = text.strip()
    if stripped and stripped in result and result.count(stripped) > 1:
        return True
    return False


def _same_text(left: str, right: str) -> bool:
    """Совпадает ли текст по существу: пробелы не в счёт, знаки и регистр — в счёт."""
    return re.sub(r"\s+", " ", left).strip() == re.sub(r"\s+", " ", right).strip()


def _normalized(text: str) -> str:
    """Текст без пунктуации и лишних пробелов: для грубых сравнений."""
    stripped = re.sub(r"[^\w\s]", " ", text.replace("ё", "е").lower())
    return re.sub(r"\s+", " ", stripped).strip()


def _is_oom(exc: BaseException) -> bool:
    """Нехватка видеопамяти: у torch свой тип, но иногда приходит строка."""
    if type(exc).__name__ in {"OutOfMemoryError", "CudaError"}:
        return True
    return "out of memory" in str(exc).lower() or "cuda oom" in str(exc).lower()


class LlmEditor:
    """Qwen3-1.7B как редактор: правит текст по промпту выбранного режима.

    Загружается лениво и только по требованию: пока пользователь работает в Raw
    или Clean, ни одной лишней гигабайтной модели в памяти нет. Освобождается
    через `unload()`, чтобы не отбирать видеопамять у распознавания.
    """

    label = "Qwen3-1.7B"

    def __init__(self, settings: Settings, device: str | None = None) -> None:
        self.settings = settings
        self.device = device or self.choose_device()
        self.tokenizer = None
        self.model = None
        self._lock = threading.Lock()

    @staticmethod
    def choose_device() -> str:
        """GPU, если она есть и работает; иначе процессор (медленно, но честно)."""
        try:
            import torch

            return "cuda" if torch.cuda.is_available() else "cpu"
        except Exception:  # noqa: BLE001
            return "cpu"

    @property
    def loaded(self) -> bool:
        return self.model is not None

    def ensure_loaded(self) -> None:
        if self.model is not None:
            return
        with self._lock:
            if self.model is not None:
                return
            root = editor_root()
            if root is None:
                raise EditorNotAvailable(t("editor_missing"))
            import torch
            from transformers import AutoModelForCausalLM, AutoTokenizer

            self.tokenizer = AutoTokenizer.from_pretrained(str(root))
            if self.tokenizer.pad_token_id is None:
                self.tokenizer.pad_token_id = self.tokenizer.eos_token_id
            dtype = torch.bfloat16 if self.device == "cuda" else torch.float32
            try:
                self.model = AutoModelForCausalLM.from_pretrained(str(root), dtype=dtype)
            except TypeError:  # старые версии transformers
                self.model = AutoModelForCausalLM.from_pretrained(str(root), torch_dtype=dtype)
            self.model = self.model.to(self.device).eval()
            # Своя generation_config у модели просит temperature/top_p, а нам нужен
            # строго детерминированный выход при do_sample=False.
            generation = getattr(self.model, "generation_config", None)
            if generation is not None:
                for field in ("temperature", "top_p", "top_k", "min_p", "typical_p"):
                    if hasattr(generation, field):
                        setattr(generation, field, None)

    def unload(self) -> None:
        with self._lock:
            had_model = self.model is not None
            self.model = None
            self.tokenizer = None
        if not had_model:
            return
        import gc

        gc.collect()
        try:
            import torch

            if torch.cuda.is_available():
                torch.cuda.empty_cache()
        except Exception:  # noqa: BLE001
            pass

    # --- генерация

    def _chat_ids(self, mode: str, text: str):
        messages = [
            {"role": "system", "content": editor_prompt(mode)},
            {"role": "user", "content": text},
        ]
        tokenizer = self.tokenizer
        try:
            return tokenizer.apply_chat_template(
                messages, add_generation_prompt=True, return_tensors="pt", enable_thinking=False
            )
        except (TypeError, ValueError, KeyError):
            pass
        # Шаблон может не знать про enable_thinking: Qwen3 понимает /no_think.
        try:
            rendered = tokenizer.apply_chat_template(messages, add_generation_prompt=True, tokenize=False)
            return tokenizer(rendered + "/no_think", return_tensors="pt").input_ids
        except (TypeError, ValueError, KeyError):
            plain = "\n\n".join(f"{item['role']}: {item['content']}" for item in messages)
            return tokenizer(plain, return_tensors="pt").input_ids

    def _generate(self, mode: str, text: str) -> str:
        import torch

        ids = self._chat_ids(mode, text).to(self.device)
        prompt_len = int(ids.shape[-1])
        attention = torch.ones_like(ids)
        with torch.inference_mode():
            output = self.model.generate(
                ids,
                attention_mask=attention,
                max_new_tokens=self.settings.editor_max_new_tokens,
                do_sample=False,
                pad_token_id=self.tokenizer.pad_token_id or self.tokenizer.eos_token_id,
            )
        produced = self.tokenizer.decode(output[0][prompt_len:], skip_special_tokens=True)
        return clean_editor_output(produced)

    def edit(self, text: str, mode: str) -> str:
        """Правка одного куска. Возвращает исходный текст, если ответ испорчен."""
        if not text.strip():
            return text
        self.ensure_loaded()
        result = self._generate(mode, text)
        return text if reject_output(text, result) else result


def _download_file(url: str, destination: Path, expected: int, on_chunk=None) -> bool:
    """Скачивание с докачкой по кускам: обрыв стоит одного куска, а не файла.

    Открытый диапазон (`-C -`) этот сервер не отдаёт — запрос висит, поэтому
    куски запрашиваются явно (`-r start-end`) и дописываются в конец файла.
    """
    import shutil
    import subprocess

    curl = shutil.which("curl")
    if not curl:
        return False
    if expected <= 0:
        # Размер неизвестен (например, маленький json): одна попытка целиком.
        return _fetch(url, destination)

    have = destination.stat().st_size if destination.is_file() else 0
    if have > expected:  # хвост от прежней версии
        destination.unlink()
        have = 0
    if have == expected:
        return True

    part = destination.with_suffix(destination.suffix + ".part")
    with destination.open("ab") as handle:
        while have < expected:
            end = min(have + DOWNLOAD_CHUNK - 1, expected - 1)
            size = end - have + 1
            done = False
            for _attempt in range(4):
                part.unlink(missing_ok=True)
                subprocess.run(
                    [curl, "-sL", "--fail", "--max-time", "300", "-r", f"{have}-{end}",
                     "-o", str(part), url],
                    capture_output=True,
                )
                if part.is_file() and part.stat().st_size == size:
                    handle.write(part.read_bytes())
                    handle.flush()
                    done = True
                    break
                part.unlink(missing_ok=True)
            if not done:
                part.unlink(missing_ok=True)
                return False
            have = end + 1
            if on_chunk is not None:
                on_chunk(have / expected)
    part.unlink(missing_ok=True)
    return destination.stat().st_size == expected


def download_editor(on_progress=None) -> bool:
    """Скачивает веса редактора. Только по явной просьбе пользователя.

    Недокачанный файл НЕ удаляется: следующий запуск продолжит с того же места,
    а маркер `.downloading` не даёт приложению принять половину набора за модель.
    """
    EDITOR_DIR.mkdir(parents=True, exist_ok=True)
    marker = EDITOR_DIR / DOWNLOADING_NAME
    marker.write_text(EDITOR_REPO, encoding="utf-8")
    total = len(EDITOR_FILES)
    sizes: dict[str, int] = {}
    completed = False
    try:
        for index, name in enumerate(EDITOR_FILES, 1):
            destination = EDITOR_DIR / name
            url = MODELSCOPE_URL.format(repo=EDITOR_REPO, name=name)
            expected = _remote_size(url)
            if not _download_file(url, destination, expected):
                return False
            sizes[name] = destination.stat().st_size
            if on_progress is not None:
                on_progress(int(index * 100 / total))
        write_manifest(EDITOR_DIR, sizes)
        completed = True
        return editor_available()
    finally:
        marker.unlink(missing_ok=True)
        if not completed:
            # Манифест не пишем: набор неполный, и моделью он не считается.
            (EDITOR_DIR / MANIFEST_NAME).unlink(missing_ok=True)


def _remote_size(url: str) -> int:
    """Размер файла. HEAD часто молчит, поэтому есть запасной путь через Range."""
    import shutil
    import subprocess

    curl = shutil.which("curl")
    if not curl:
        return 0
    head = subprocess.run([curl, "-sIL", "--max-time", "60", url], capture_output=True, text=True, errors="replace")
    sizes = [
        line.split(":", 1)[1].strip()
        for line in head.stdout.splitlines()
        if line.lower().startswith("content-length:")
    ]
    for value in reversed(sizes):
        if value.isdigit() and int(value) > 0:
            return int(value)
    probe = subprocess.run(
        [curl, "-sL", "--fail", "--max-time", "60", "-r", "0-0", "-D", "-", "-o", os.devnull, url],
        capture_output=True, text=True, errors="replace",
    )
    match = re.search(r"content-range:\s*bytes\s+\d+-\d+/(\d+)", probe.stdout, re.I)
    return int(match.group(1)) if match else 0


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
        # Редактор создаётся при первом LLM-режиме, а не при старте.
        self.editor: LlmEditor | None = None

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

        # Состояние редактора: missing | unloaded | loading | ready | error.
        # Одно и то же показывается в настройках, чтобы не было двух правд.
        self.editor_state = "unloaded" if editor_available() else "missing"
        self.editor_error = ""
        self._editor_busy = 0
        self._editor_lock = threading.Lock()
        self._last_editor_use = 0.0
        self._lang_notice_shown = False
        self._last_info: dict = {}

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
                try:
                    self.corrector = make_corrector(self.settings)
                except Exception as exc:  # noqa: BLE001
                    # Без SAGE диктовка всё равно работает (Raw и распознавание):
                    # падать из-за корректора нельзя.
                    self.corrector = None
                    self._emit("error", t("corrector_failed", error=str(exc)[:160]))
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
            try:
                # Таймаут нужен, чтобы выгружать простаивающую модель:
                # поток просыпается и проверяет простой, а не висит вечно.
                job = self._jobs.get(timeout=30)
            except queue.Empty:
                self.maybe_auto_unload()
                continue
            if job is None:
                return
            session, text = job
            started = time.perf_counter()
            fixed = self._process_text(text)
            if session != self._session:
                continue
            directory = self._session_dirs.get(session)
            if directory is not None:
                try:
                    (directory / "final.txt").write_text(fixed, encoding="utf-8")
                except OSError:
                    pass
            info = {
                "seconds": time.perf_counter() - started,
                "mode": self._last_info.get("mode", self.settings.mode),
                "changed": self._last_info.get("changed", False),
                "fallback": self._last_info.get("fallback", False),
            }
            self._emit("final", fixed, info)
            self.maybe_auto_unload()

    def _process_text(self, text: str) -> str:
        """Единственное место, где выбирается движок обработки.

        Любая ошибка здесь обязана вернуть текст, а не потерять его.
        """
        mode = self.settings.mode if self.settings.mode in MODES else "clean"
        self._last_info = {"mode": mode, "changed": False, "fallback": False}
        if not text.strip():
            return ""
        if mode == "raw":
            # Ровно выход GigaAM: ни словаря, ни корректора, ни модели.
            return text
        if self.settings.lang != "ru":
            # LLM-режимы обучены и проверены на русском: на других языках не
            # запускаем их вовсе, иначе русский промпт поедет по английскому.
            if mode in LLM_MODES:
                self._notice_lang_once()
            return self._clean_with_sage(text) if self.corrector else text
        if mode == "clean" or not self.settings.llm_enabled:
            return self._clean_with_sage(text)
        result = self._edit_with_llm(text, mode)
        # Знаки и регистр — тоже правка: их добавление пользователь видит.
        self._last_info["changed"] = not _same_text(result, text)
        return result

    def _notice_lang_once(self) -> None:
        if self._lang_notice_shown:
            return
        self._lang_notice_shown = True
        self._emit("editor_notice", t("editor_lang_only_ru"))

    def _clean_with_sage(self, text: str) -> str:
        """Текущее поведение приложения: словарь → SAGE → словарь."""
        try:
            if self.settings.lang == "ru":
                self.glossary.reload_if_changed()
                prepared = self.glossary.apply(text)
            else:
                prepared = text
            fixed = self.corrector.correct(prepared) if self.corrector else prepared
        except Exception as exc:  # noqa: BLE001
            self._emit("error", f"Корректор: {exc}")
            fixed = text
        if self.settings.lang == "ru":
            fixed = self.glossary.apply(fixed)
        return fixed

    def _editor(self) -> LlmEditor:
        if self.editor is None:
            self.editor = LlmEditor(self.settings)
        return self.editor

    # --- жизненный цикл редактора

    def editor_status(self) -> tuple[str, str]:
        """(состояние, текст ошибки) — для настроек и трея."""
        if self.editor_state != "error":
            self.editor_error = ""
        return self.editor_state, self.editor_error

    def apply_editor_state(self, state: str, error: str = "") -> None:
        """Внешнее состояние (например, «выгружена») без загрузки модели."""
        self.editor_state = state
        self.editor_error = error

    def ensure_editor(self, force: bool = False) -> LlmEditor | None:
        """Загружает модель, если она нужна и может подняться.

        None означает «работать без неё»: нет весов, ошибка загрузки, OOM.
        Повторять попытку после ошибки автоматически нельзя — иначе каждая
        диктовка будет снова упираться в ту же стену.
        """
        if not editor_available():
            self.editor_state = "missing"
            self._emit("editor_error", t("editor_missing"))
            return None
        editor = self._editor()
        if editor.loaded:
            self.editor_state = "ready"
            return editor
        if self.editor_state == "error" and not force:
            return None
        self.editor_state = "loading"
        self._emit("editor_loading", t("editor_loading"))
        try:
            editor.ensure_loaded()
        except Exception as exc:  # noqa: BLE001
            self._editor_failed(exc)
            return None
        self.editor_state = "ready"
        self.editor_error = ""
        self._last_editor_use = time.monotonic()
        self._emit("editor_ready", t("editor_ready"))
        return editor

    def _editor_failed(self, exc: Exception) -> None:
        self.editor_state = "error"
        self.editor_error = str(exc)
        # После OOM память надо освободить, иначе не поднимется даже SAGE-путь.
        if self.editor is not None:
            self.editor.unload()
        self._emit("editor_error", self._friendly_error(exc))
    def _friendly_error(self, exc: Exception) -> str:
        if _is_oom(exc):
            return t("editor_oom")
        return t("editor_failed", error=str(exc)[:200])

    def unload_editor(self, force: bool = False) -> bool:
        """Выгрузка. Во время генерации не трогаем модель: пусть доделает."""
        if self._editor_busy and not force:
            self._emit("editor_busy_notice", t("editor_busy"))
            return False
        if self.editor is not None:
            self.editor.unload()
        self.editor_state = "unloaded" if editor_available() else "missing"
        self.editor_error = ""
        self._emit("editor_unloaded", t("editor_unloaded"))
        return True

    def maybe_auto_unload(self, now: float | None = None) -> bool:
        """Выгружает простаивающую модель. 0 минут — выгрузка отключена."""
        minutes = int(self.settings.auto_unload_minutes or 0)
        if minutes <= 0:
            return False
        if self.editor is None or not self.editor.loaded or self._editor_busy:
            return False
        idle = (time.monotonic() if now is None else now) - self._last_editor_use
        if idle < minutes * 60:
            return False
        return self.unload_editor()

    def _edit_with_llm(self, text: str, mode: str) -> str:
        """Natural/Polish/Developer. При любой проблеме — деградация до SAGE."""
        self._editor_busy += 1
        try:
            editor = self.ensure_editor()
            if editor is None:
                reason = "missing" if not editor_available() else "error"
                return self._fallback(text, reason)
            # Одна генерация за раз: две параллельные просто не влезут в память.
            with self._editor_lock:
                return self._edit_pieces(editor, text, mode)
        except Exception as exc:  # noqa: BLE001
            self._editor_failed(exc)
            return self._fallback(text, "oom" if _is_oom(exc) else "error")
        finally:
            self._editor_busy -= 1
            self._last_editor_use = time.monotonic()

    def _fallback(self, text: str, reason: str = "error") -> str:
        """Запасной путь: SAGE, если он есть. Иначе — распознанный текст."""
        self._last_info["fallback"] = True
        self._last_info["fallback_reason"] = reason
        if self.corrector is not None:
            return self._clean_with_sage(text)
        return text

    def _edit_pieces(self, editor: LlmEditor, text: str, mode: str) -> str:
        """Длинный текст режется по границам предложений — иначе он не влезет."""
        limit = max(200, int(self.settings.editor_max_chars))
        pieces = [_tidy(editor.edit(part, mode)) for part in _parts(text, limit)]
        fixed = " ".join(piece for piece in pieces if piece).strip()
        if not fixed or reject_output(text, fixed):
            # Пустой или раздутый ответ — не правка. Возвращаем то, что было.
            return text
        if self.settings.lang == "ru":
            fixed = self.glossary.apply(fixed)
        return fixed

    def shutdown(self) -> None:
        self.stop()
        self._jobs.put(None)
        if self._capture is not None:
            self._capture.join(timeout=5)
        if self._corrector_thread is not None:
            self._corrector_thread.join(timeout=5)
        self.unload_editor(force=True)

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
        self._notice_job = None
        self._reprint_done = None
        # Пока модель грузится или скачивается, служебные сообщения её не перебивают.
        self._editor_busy = False
        self._downloading = False
        # Чем закончилась обработка: «изменено», «правок не нужно» или «оставлен SAGE».
        self._final_note = ""
        self._settings_window = None
        self._notice_restore = ""
        self._download_percent = 0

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
        root.bind("<Key>", self._on_edit_key)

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

        # Короткая подпись режима: справа места нет (там горячая клавиша и кнопки).
        self.mode_label = tk.Label(
            header, text=self._mode_text(), font=FONT_HINT, bg=PANEL, fg=MUTED
        )
        self.mode_label.pack(side="left", padx=(10, 0))

        self.close_button = tk.Label(header, text="✕", font=FONT_HINT, bg=PANEL, fg=MUTED, cursor="hand2")
        self.close_button.pack(side="right", padx=(10, 0))
        self.close_button.bind("<Button-1>", lambda _event: self.hide())

        self.edit_button = tk.Label(
            header, text=t("edit"), font=FONT_HINT, bg=PANEL, fg=MUTED, cursor="hand2"
        )
        self.edit_button.pack(side="right", padx=(10, 0))
        # Ждём, пока нажатие закончится: перестройка окна внутри обработки
        # Button-1 у Tk иногда оставляет кнопку «зажатой».
        self.edit_button.bind("<Button-1>", lambda _event: self.root.after_idle(self.edit_last_text))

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
        self.text.bind("<<Modified>>", self._on_text_modified)

        for widget in (self.canvas, self.content, header, self.state_label, self.dot):
            widget.bind("<Button-1>", self._drag_start)
            widget.bind("<B1-Motion>", self._drag_move)

        self._set_state("boot", t("loading_models"))
        self.text.insert("1.0", t("loading_hint"), "hint")

    def _readonly_key(self, event: tk.Event) -> str | None:
        if self.state == "editing":
            # Ctrl+C и Ctrl+A остаются у Tk: скопировать и выделить помогает.
            if event.state & 0x4 and event.keysym.lower() not in {"c", "a", "x"}:
                return "break"
            return None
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
            "notice": MUTED,
            "editing": ACCENT,
            "recording": ACCENT,
            "finishing": ACCENT,
            "correcting": ACCENT,
            "printing": OK,
            "done": OK,
            "error": "#E06C5A",
        }
        self.dot.itemconfigure(self.dot_id, fill=colors.get(state, MUTED))
        self.state_label.configure(text=label)
        if state in {"recording", "finishing", "correcting", "printing", "editing"}:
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
        if self.state == "editing":
            self.text.focus_set()

    def focus(self) -> None:
        """Показ окна и фокус ввода: без него нажатия после показа уходят в чужое окно."""
        self.show()
        try:
            self.root.focus_force()
        except tk.TclError:
            pass

    def hide(self) -> None:
        hide_now = True
        if self.state == "editing":
            # Свернуть окно посреди правки — значит потерять её молча.
            revised = self._edited_text()
            self._leave_editing()
            if revised and revised != self._last_text:
                # Сначала показываем, что именно уйдёт в буфер, потом прячем.
                hide_now = False
                self._start_reprint(revised, on_done=self._withdraw)
            else:
                self._set_state("idle", t("ready"))
        if self.state == "recording":
            self.stop_recording()
        if hide_now:
            self._withdraw()

    def _withdraw(self) -> None:
        self._cancel_jobs()
        self.root.withdraw()
        self._shown = False

    def toggle(self) -> None:
        if self.state == "editing":
            # Горячая клавиша во время правки ещё и сохраняет правку: иначе она
            # молча потеряется, ведь возврата к предыдущей версии нет.
            self.finish_edit()
            self.start_recording()
            return
        if self.state == "recording":
            self.stop_recording()
            return
        self.start_recording()

    # --- запись

    def start_recording(self) -> None:
        if self.state == "boot" or self.engine.asr is None:
            self.show()
            return
        self.focus()
        self._cancel_jobs()
        self._final_note = ""
        self.text.delete("1.0", "end")
        self._typer_pending = ""
        self._refresh_height()
        demo = self.settings.demo_file
        if demo is not None:
            # Демо-режим никогда не откатывается на микрофон: если файл не
            # читается, лучше честная ошибка, чем запись живой комнаты.
            if not Path(demo).is_file():
                self._set_state("error", t("demo_error", path=demo))
                return
            try:
                self.engine.start_demo(demo)
            except Exception as exc:
                self._set_state("error", t("demo_error", path=f"{demo} ({exc})"))
            return
        try:
            self.engine.start(self.settings.input_device)
        except Exception as exc:
            self._set_state("error", t("mic_error", error=exc))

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
                    hint = getattr(self, "startup_hint", "")
                    if hint:
                        self.startup_hint = ""
                        self.root.after(600, lambda: self.notify(hint))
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
                self._final_note = self._final_label(event.info or {})
                self._start_reprint(event.text)
            case "error":
                self._set_state("error", event.text)
            case "fatal":
                self._set_state("error", t("load_failed"))
                self._show_fatal(event.text)
            # --- загрузка редактора: идёт в фоне, окно не блокирует
            case "editor_loading":
                self._editor_busy = True
                self.refresh_settings_window()
                if self.state in STATUS_BUSY:
                    self.state_label.configure(text=event.text)
                else:
                    self.show()
                    self._set_state("correcting", event.text)
            case "editor_ready":
                self._editor_busy = False
                self.refresh_settings_window()
                if self.state == "correcting":
                    self._set_state("correcting", t("correcting"))
                elif self.state not in STATUS_BUSY:
                    self.notify(event.text)
            case "editor_error":
                self._editor_busy = False
                self.refresh_settings_window()
                # Ошибка загрузки приходит в состоянии «правлю текст», хотя
                # править уже нечего: возвращаем спокойный вид.
                if self.state == "correcting":
                    self._set_state("idle", t("ready"))
                self.notify(event.text)
            case "editor_progress":
                # Прогресс виден в настройках; окно диктовки не трогаем, чтобы
                # не сбить запись или правку.
                self._download_percent = event.info.get("percent", 0)
                self.refresh_settings_window()
            case "editor_download_done":
                self._editor_busy = False
                self.refresh_settings_window()
                self.notify(t("editor_downloaded"))
            case "editor_download_error":
                self._editor_busy = False
                self.notify(t("editor_download_failed", error=event.text))
            case "editor_notice":
                self.notify(event.text)
            case "editor_busy_notice":
                self.notify(event.text)
            case "editor_unloaded":
                self.refresh_settings_window()
                self.notify(event.text, show_window=False)

    def _show_fatal(self, message: str) -> None:
        if self._fatal_shown:
            return
        self._fatal_shown = True
        from tkinter import messagebox

        self.show()
        messagebox.showerror(t("app"), message, parent=self.root)

    def notify(self, text: str, show_window: bool = True) -> None:
        """Служебное сообщение в шапке, не ломая текущее действие.

        Во время записи и обработки состояние менять нельзя: иначе следующее
        нажатие горячей клавиши начнёт новую диктовку и сотрёт надиктованное.
        """
        if self.state == "editing":
            return
        if show_window and not self._shown:
            self.show()
        if self._notice_job is not None:
            self.root.after_cancel(self._notice_job)
            self._notice_job = None
        if self.state in STATUS_BUSY:
            self._notice_restore = self.state_label.cget("text")
            self.state_label.configure(text=text)
        else:
            self._notice_restore = ""
            self._set_state("notice", text)
        self._notice_job = self.root.after(4000, self._clear_notice)

    def _clear_notice(self) -> None:
        self._notice_job = None
        if self.state in STATUS_BUSY:
            if self._notice_restore:
                self.state_label.configure(text=self._notice_restore)
            self._notice_restore = ""
            return
        if self.state == "notice":
            self._set_state("idle", t("ready"))

    # --- режимы

    def _mode_text(self) -> str:
        mode = self.settings.mode if self.settings.mode in MODES else "clean"
        text = MODE_SHORT[mode]
        if mode in LLM_MODES:
            reason = mode_reason(self.settings, mode)
            if reason:
                return f"· {text} ({reason})"
        return f"· {text}"

    def refresh_mode_label(self) -> None:
        if getattr(self, "mode_label", None) is not None:
            self.mode_label.configure(text=self._mode_text())

    def refresh_settings_window(self) -> None:
        window = getattr(self, "_settings_window", None)
        if window is None:
            return
        try:
            window.refresh()
        except tk.TclError:
            self._settings_window = None

    def open_settings_window(self) -> None:
        window = getattr(self, "_settings_window", None)
        if window is not None:
            try:
                window.top.deiconify()
                window.top.lift()
                window.refresh()
                return
            except tk.TclError:
                self._settings_window = None
        self._settings_window = SettingsWindow(self)

    def set_mode(self, mode: str) -> None:
        if mode not in MODES:
            return
        if mode not in visible_modes(self.settings):
            reason = mode_reason(self.settings, mode) or t("why_llm_off")
            self.notify(f"{t(f'mode_{mode}')}: {reason}", show_window=False)
            return
        self.settings.mode = mode
        remember_mode(self.settings)
        self.refresh_mode_label()
        self.refresh_settings_window()
        if mode in LLM_MODES and not editor_available():
            self.notify(t("editor_missing"), show_window=False)
        else:
            self.notify(t("mode_changed", mode=t(f"mode_{mode}")), show_window=False)

    def toggle_llm(self) -> None:
        enabled = not self.settings.llm_enabled
        self.settings.llm_enabled = enabled
        reset_mode = False
        if not enabled:
            # Выключили — сразу отдать видеопамять распознаванию.
            self.engine.unload_editor(force=True)
            if self.settings.mode in LLM_MODES:
                self.settings.mode = "clean"
                reset_mode = True
        remember_mode(self.settings)
        self.refresh_mode_label()
        self.refresh_settings_window()
        if enabled:
            message = t("mode_llm_on") if editor_available() else t("editor_missing")
        else:
            message = t("mode_llm_off") if reset_mode else t("mode_llm_off_keep")
        self.notify(message, show_window=False)
    def apply_settings(self) -> None:
        """Одна точка применения настроек: сохранить, показать, освободить память."""
        if not self.settings.llm_enabled:
            # AI выключили в любом месте — модель больше не нужна в памяти.
            self.engine.unload_editor(force=True)
        if self.settings.mode not in visible_modes(self.settings):
            self.settings.mode = "clean"
        remember_mode(self.settings)
        self.refresh_mode_label()
        self.refresh_settings_window()

    def unload_editor_action(self) -> None:
        self.engine.unload_editor()
        self.notify(t("editor_unloaded"), show_window=False)

    def start_editor_download(self) -> None:
        """Скачивание весов — только по явному выбору пользователя, фоном.

        Прогресс показывается в окне настроек: окно диктовки не трогаем, чтобы
        не сбить запись и не показать «правится» там, где ничего не правится.
        """
        if self._downloading:
            self.notify(t("editor_downloading"), show_window=False)
            return
        self._downloading = True
        self._download_percent = 0
        self.refresh_settings_window()

        def work() -> None:
            try:
                ok = download_editor(
                    lambda percent: self.events.put(
                        Event("editor_progress", "", {"percent": percent})
                    )
                )
                self.events.put(Event("editor_download_done" if ok else "editor_download_error", ""))
            except Exception as exc:  # noqa: BLE001
                self.events.put(Event("editor_download_error", str(exc)))
            finally:
                self._downloading = False

        threading.Thread(target=work, name="editor-download", daemon=True).start()

    # --- правка текста в окне

    def edit_last_text(self) -> None:
        """После «Готово» текст можно поправить прямо здесь: правка снова уходит в буфер."""
        if self.state != "done":
            self.text.configure(cursor="arrow")
            self.notify(t("edit_after_done"))
            return
        self._cancel_jobs()
        self.text.configure(cursor="xterm", insertwidth=2)
        self.edit_button.configure(text=t("edit_done"), fg=ACCENT)
        self._set_state("editing", t("editing"))
        self._refresh_height()
        self.text.focus_set()

    def finish_edit(self) -> None:
        if self.state != "editing":
            return
        revised = self._edited_text()
        self._leave_editing()
        if not revised:
            self.state = "done"
            self._set_state("idle", t("empty"))
            return
        # Перепечатка показывает, что именно уйдёт: текст мог сильно поменяться.
        self._start_reprint(revised)

    def _edited_text(self) -> str:
        return " ".join(self.text.get("1.0", "end-1c").split())

    def _leave_editing(self) -> None:
        self.state = "done"
        self.text.configure(cursor="arrow", insertwidth=0)
        self.edit_button.configure(text=t("edit"), fg=MUTED)
        self.text.tag_remove("sel", "1.0", "end")
        self.root.focus_set()

    def _on_text_modified(self, _event: tk.Event) -> None:
        if not self.text.edit_modified():
            return
        # Сброс флага внутри обработчика Tk тут же шлёт событие заново: только
        # отложенно, иначе окно крутится на нём бесконечно.
        self.root.after_idle(lambda: self.text.edit_modified(False))
        if self.state == "editing":
            self._refresh_height()

    def _on_edit_key(self, event: tk.Event) -> str | None:
        if self.state != "editing":
            return None
        if event.keysym == "Escape":
            self.finish_edit()
            return "break"
        if (event.state & 0x4) and event.keysym.lower() in {"r", "return", "s"}:
            self.finish_edit()
            return "break"
        return None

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

    def _start_reprint(self, target: str, on_done=None) -> None:
        self._cancel_jobs()
        self.text.delete("1.0", "end")
        self.text.configure(fg=TEXT)
        self._target = target
        self._pos = 0
        self._reprint_done = on_done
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
        # Концовка перепечатки: правка в окне опирается на последнее слово в шапке.
        self.state = "done"
        self.dot.itemconfigure(self.dot_id, fill=OK)
        self.state_label.configure(text=self._final_note or t("done"), fg=MUTED)
        self._refresh_height()
        on_done, self._reprint_done = self._reprint_done, None
        if on_done is not None:
            on_done()

    def _final_label(self, info: dict) -> str:
        """Что написать в шапке по итогу обработки.

        Три честных состояния: текст изменён, проверен и правок не требует,
        либо AI не справилась и оставлен результат SAGE.
        """
        if info.get("fallback"):
            if info.get("fallback_reason") == "oom":
                return t("editor_oom")
            return t("mode_fallback")
        if info.get("mode") in LLM_MODES:
            return t("mode_changed_text") if info.get("changed") else t("mode_unchanged")
        return t("done")

    # --- служебное

    def _cancel_jobs(self) -> None:
        for name in ("_typer_job", "_shine_job", "_reprint_job"):
            job = getattr(self, name)
            if job is not None:
                self.root.after_cancel(job)
                setattr(self, name, None)
        self._reprint_done = None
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
        if self.state == "editing":
            self.finish_edit()
            return "break"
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
        elif action == "llm_toggle":
            self.toggle_llm()
        elif action == "download_editor":
            self.start_editor_download()
        elif action == "unload_editor":
            self.unload_editor_action()
        elif action == "settings":
            self.open_settings_window()
        elif action.startswith("mode:"):
            self.set_mode(action.split(":", 1)[1])

    def quit(self) -> None:
        try:
            self._cancel_jobs()
            self.engine.shutdown()
        finally:
            self.root.destroy()

# ---------------------------------------------------------------- настройки


class SettingsWindow:
    """Окно «AI и обработка»: профиль, модель, режимы.

    Ничего технического: пользователь видит, что включено, что скачано,
    сколько модель занимает на диске и что произойдёт при выборе режима.
    """

    def __init__(self, app: App) -> None:
        self.app = app
        self.caps = detect_capabilities()
        self.top = tk.Toplevel(app.root)
        self.top.title(t("settings_title"))
        self.top.configure(bg=PANEL)
        self.top.resizable(False, True)
        self.top.minsize(460, 520)
        self.top.attributes("-topmost", True)
        self.top.protocol("WM_DELETE_WINDOW", self.close)
        self._build()
        self.refresh()

    # --- сборка

    def _label(self, parent, text: str, size: int = 10, color: str = TEXT) -> tk.Label:
        return tk.Label(parent, text=text, bg=PANEL, fg=color, font=("Segoe UI", size), anchor="w")

    def _radio(self, parent, text: str, variable, value, command) -> tk.Radiobutton:
        return tk.Radiobutton(
            parent, text=text, variable=variable, value=value, command=command,
            bg=PANEL, fg=TEXT, selectcolor=PANEL_EDGE, activebackground=PANEL,
            activeforeground=TEXT, highlightthickness=0, bd=0, anchor="w",
            font=("Segoe UI", 10),
        )

    def _check(self, parent, text: str, variable, command) -> tk.Checkbutton:
        return tk.Checkbutton(
            parent, text=text, variable=variable, command=command,
            bg=PANEL, fg=TEXT, selectcolor=PANEL_EDGE, activebackground=PANEL,
            activeforeground=TEXT, highlightthickness=0, bd=0, anchor="w",
            font=("Segoe UI", 10),
        )

    def _button(self, parent, text: str, command) -> tk.Button:
        return tk.Button(
            parent, text=text, command=command, bg=PANEL_EDGE, fg=TEXT,
            activebackground=ACCENT, activeforeground=PANEL, relief="flat", bd=0,
            padx=12, pady=6, font=("Segoe UI", 9), cursor="hand2",
        )

    def _build(self) -> None:
        root = tk.Frame(self.top, bg=PANEL, padx=18, pady=16)
        root.pack(fill="both", expand=True)

        self._label(root, t("settings_profile"), 11).pack(fill="x")
        self.profile_var = tk.StringVar(value=self.app.settings.profile)
        for profile in PROFILES:
            self._radio(root, t(f"profile_{profile}"), self.profile_var, profile,
                        self._on_profile).pack(fill="x")

        tk.Frame(root, bg=PANEL_EDGE, height=1).pack(fill="x", pady=10)

        self.llm_var = tk.BooleanVar(value=self.app.settings.llm_enabled)
        self._check(root, t("settings_ai"), self.llm_var, self._on_llm).pack(fill="x")

        self._label(root, t("settings_model"), 11).pack(fill="x", pady=(12, 2))
        self.model_label = self._label(root, "", 10, MUTED)
        self.model_label.pack(fill="x")
        self.device_label = self._label(root, "", 9, MUTED)
        self.device_label.pack(fill="x")
        self.lang_label = self._label(root, "", 9, MUTED)
        self.lang_label.pack(fill="x")

        buttons = tk.Frame(root, bg=PANEL)
        buttons.pack(fill="x", pady=(8, 0))
        self.download_button = self._button(buttons, t("settings_download"), self.app.start_editor_download)
        self.load_button = self._button(buttons, t("settings_load"), self._load_now)
        self.unload_button = self._button(buttons, t("settings_unload"), self.app.unload_editor_action)
        for button in (self.download_button, self.load_button, self.unload_button):
            button.pack(side="left", padx=(0, 8))

        tk.Frame(root, bg=PANEL_EDGE, height=1).pack(fill="x", pady=10)

        self._label(root, t("settings_default_mode"), 11).pack(fill="x")
        self.mode_var = tk.StringVar(value=self.app.settings.mode)
        self.mode_boxes: list[tuple[str, tk.Radiobutton]] = []
        for mode in MODES:
            widget = self._radio(root, t(f"mode_{mode}"), self.mode_var, mode, self._on_mode)
            widget.pack(fill="x")
            self.mode_boxes.append((mode, widget))

        self._label(root, t("settings_modes"), 11).pack(fill="x", pady=(12, 2))
        self.mode_vars: dict[str, tk.BooleanVar] = {}
        self.mode_checks: list[tuple[str, tk.Checkbutton]] = []
        for mode in LLM_MODES:
            variable = tk.BooleanVar(value=mode in self.app.settings.visible_modes)
            self.mode_vars[mode] = variable
            widget = self._check(root, t(f"mode_{mode}"), variable, self._on_visible)
            widget.pack(fill="x")
            self.mode_checks.append((mode, widget))
        self.hint_label = self._label(root, "", 9, ACCENT)
        self.hint_label.pack(fill="x")

        self._label(root, t("settings_autounload"), 11).pack(fill="x", pady=(12, 2))
        self.unload_var = tk.IntVar(value=int(self.app.settings.auto_unload_minutes))
        row = tk.Frame(root, bg=PANEL)
        row.pack(fill="x")
        for minutes, label in ((0, t("settings_autounload_never")), (5, "5"), (15, "15"), (30, "30")):
            text = label if minutes == 0 else t("settings_autounload_min", minutes=minutes)
            self._radio(row, text, self.unload_var, minutes, self._on_unload).pack(side="left", padx=(0, 12))

        tk.Frame(root, bg=PANEL_EDGE, height=1).pack(fill="x", pady=12)
        self._button(root, t("settings_close"), self.close).pack(anchor="e")

    # --- изменения

    def _on_profile(self) -> None:
        apply_profile(self.app.settings, self.profile_var.get())
        self.app.apply_settings()
        self.profile_var.set(self.app.settings.profile)
        self.llm_var.set(self.app.settings.llm_enabled)

    def _on_llm(self) -> None:
        wanted = bool(self.llm_var.get())
        if wanted == self.app.settings.llm_enabled:
            return
        self.app.settings.profile = "custom"
        self.app.toggle_llm()

    def _on_mode(self) -> None:
        self.app.set_mode(self.mode_var.get())

    def _on_visible(self) -> None:
        settings = self.app.settings
        picked = [mode for mode, variable in self.mode_vars.items() if variable.get()]
        settings.visible_modes = tuple(mode for mode in MODES if mode in ("raw", "clean") or mode in picked)
        settings.profile = "custom"
        self.app.apply_settings()

    def _on_unload(self) -> None:
        self.app.settings.auto_unload_minutes = int(self.unload_var.get())
        self.app.apply_settings()

    def _load_now(self) -> None:
        """Загрузка в фоне: 15 секунд в главном потоке — это замершее окно."""
        self.app.refresh_settings_window()

        def work() -> None:
            self.app.engine.ensure_editor(force=True)
            self.app.events.put(Event("editor_progress", "", {"percent": 0}))

        threading.Thread(target=work, name="editor-load", daemon=True).start()

    # --- обновление

    def refresh(self) -> None:
        if not self.top.winfo_exists():
            return
        settings = self.app.settings
        self.profile_var.set(settings.profile)
        self.llm_var.set(settings.llm_enabled)
        self.mode_var.set(settings.mode)
        self.unload_var.set(int(settings.auto_unload_minutes))
        for mode, variable in self.mode_vars.items():
            variable.set(mode in settings.visible_modes)

        shown = visible_modes(settings)
        for mode, widget in self.mode_boxes:
            reason = mode_reason(settings, mode)
            enabled = mode in shown
            widget.configure(state="normal" if enabled else "disabled")
            name = t(f"mode_{mode}")
            # Причина видна всегда, когда режим недоступен: иначе непонятно, чего не хватает.
            widget.configure(
                text=t("mode_unavailable", name=name, reason=reason) if reason else name
            )

        state, error = self.app.engine.editor_status()
        if not editor_available():
            state = "missing"
        size = editor_disk_size()
        if self.app._downloading:
            self.model_label.configure(
                text=t("settings_downloading", percent=int(self.app._download_percent))
            )
        else:
            status = {
                "missing": t("settings_model_missing"),
                "unloaded": t("settings_model_unloaded"),
                "loading": t("settings_model_loading"),
                "ready": t("settings_model_ready"),
                "error": t("settings_model_error", error=error[:120] or "?"),
            }.get(state, t("settings_model_missing"))
            if state in {"missing", "unloaded"}:
                status = f"{status} — {size:.1f} GB"
            self.model_label.configure(text=status)

        if self.caps.get("cuda"):
            self.device_label.configure(
                text=t("settings_device", device=self.caps.get("gpu", "GPU"),
                       free=self.caps.get("vram_free_gb", 0))
            )
        else:
            self.device_label.configure(text=t("settings_device_cpu"))
        self.lang_label.configure(text="" if settings.lang == "ru" else t("settings_lang_note"))
        # Если выбран режим, которому нужна модель, а её нет — говорим прямо.
        needs_model = (
            settings.mode in LLM_MODES
            and settings.llm_enabled
            and settings.lang == "ru"
            and not editor_available()
        )
        self.hint_label.configure(text=t("settings_need_model") if needs_model else "")

        busy = self.app._downloading
        if state == "ready":
            self.download_button.configure(state="disabled")
            self.load_button.configure(state="disabled")
            self.unload_button.configure(state="disabled" if busy else "normal")
        elif state == "loading" or busy:
            self.download_button.configure(state="disabled")
            self.load_button.configure(state="disabled")
            self.unload_button.configure(state="disabled")
        else:
            has_weights = editor_available()
            self.download_button.configure(state="disabled" if has_weights else "normal")
            self.load_button.configure(state="normal" if has_weights else "disabled")
            self.unload_button.configure(state="disabled")

    def close(self) -> None:
        self.app._settings_window = None
        try:
            self.top.destroy()
        except tk.TclError:
            pass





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


def pick_device(app: App, device: int) -> None:
    remember_device(app.settings, device)
    name = app.settings.input_device_name or f"#{device}"
    if app.state in {"recording", "finishing", "correcting", "printing"}:
        # Микрофон читается при старте записи: текущая сессия доживает на старом.
        app.notify(t("mic_next_time", name=name))
    else:
        app.notify(t("mic_changed", name=name))


def mic_menu(app: App):
    """Подменю трея: пункт на каждый микрофон, галочка на выбранном."""
    import pystray

    devices = list_input_devices()
    devices = [(index, name) for index, name in devices if name]
    if not devices:
        return pystray.Menu(lambda: [pystray.MenuItem(t("mic_none"), None, enabled=False)])
    items = [
        pystray.MenuItem(
            name,
            # pystray проверяет число аргументов у действия: лишний default
            # привязки он считает ошибкой, поэтому индекс замыкается в фабрике.
            _device_action(app, index),
            checked=_device_checked(app, index),
            radio=True,
        )
        for index, name in devices
    ]
    return pystray.Menu(lambda: items)


def _device_action(app: App, index: int):
    def action(icon=None, item=None) -> None:
        pick_device(app, index)

    return action


def _device_checked(app: App, index: int):
    def checked(item=None) -> bool:
        return app.settings.input_device == index

    return checked


def _mode_action(app: App, mode: str):
    def action(icon=None, item=None) -> None:
        app.actions.put(f"mode:{mode}")

    return action


def _mode_checked(app: App, mode: str):
    def checked(item=None) -> bool:
        return app.settings.mode == mode

    return checked


def mode_menu(app: App):
    """Подменю трея: только те режимы, что доступны сейчас."""
    import pystray

    def items():
        if not app.settings.llm_enabled:
            yield pystray.MenuItem(t("mode_ai_off_hint"), None, enabled=False)
            yield pystray.Menu.SEPARATOR
        for mode in visible_modes(app.settings):
            reason = mode_reason(app.settings, mode)
            yield pystray.MenuItem(
                t("mode_unavailable", name=t(f"mode_{mode}"), reason=reason) if reason else t(f"mode_{mode}"),
                _mode_action(app, mode),
                checked=_mode_checked(app, mode),
                radio=True,
            )

    return pystray.Menu(lambda: list(items()))


def _toggle_llm_action(app: App):
    def action(icon=None, item=None) -> None:
        app.actions.put("llm_toggle")

    return action


def _llm_checked(app: App):
    def checked(item=None) -> bool:
        return bool(app.settings.llm_enabled)

    return checked


def _download_action(app: App):
    def action(icon=None, item=None) -> None:
        app.actions.put("download_editor")

    return action


def _unload_action(app: App):
    def action(icon=None, item=None) -> None:
        app.actions.put("unload_editor")

    return action


def editor_menu(app: App):
    """Подменю модели: что с ней сейчас и что с ней можно сделать."""
    import pystray

    def items():
        state, error = app.engine.editor_status()
        if not editor_available():
            # Размер и папка — фактические: пользователь должен понимать, что качает.
            size_text = "3.8 ГБ" if _LANG == "ru" else "3.8 GB"
            yield pystray.MenuItem(t("settings_model_missing"), None, enabled=False)
            yield pystray.MenuItem(
                t("tray_download_editor", size=size_text), _download_action(app)
            )
            yield pystray.MenuItem(str(EDITOR_DIR), None, enabled=False)
            return
        label = {
            "ready": t("settings_model_ready"),
            "loading": t("settings_model_loading"),
            "error": t("settings_model_error", error=error[:40] or "?"),
        }.get(state, t("settings_model_unloaded"))
        yield pystray.MenuItem(label, None, enabled=False)
        yield pystray.Menu.SEPARATOR
        yield pystray.MenuItem(t("tray_unload_editor"), _unload_action(app))
        return

    return pystray.Menu(lambda: list(items()))


def start_tray(app: App):
    import pystray

    icon = pystray.Icon(
        "dictation",
        tray_icon(),
        t("app"),
        menu=pystray.Menu(
            pystray.MenuItem(t("tray_settings"), lambda: app.actions.put("settings")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("tray_dictate"), lambda: app.actions.put("toggle"), default=True),
            pystray.MenuItem(t("tray_show"), lambda: app.actions.put("show")),
            pystray.MenuItem(t("tray_hide"), lambda: app.actions.put("hide")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("tray_mode"), mode_menu(app)),
            pystray.MenuItem(t("tray_llm"), _toggle_llm_action(app), checked=_llm_checked(app)),
            pystray.MenuItem(t("tray_editor"), editor_menu(app)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(t("tray_mic"), mic_menu(app)),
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
    parser.add_argument("--mic", metavar="NAME", help="input device name or index, remembered for next runs")
    parser.add_argument("--list-mics", action="store_true", help="list input devices and exit")
    parser.add_argument("--mode", choices=MODES, help="text processing mode, remembered for next runs")
    parser.add_argument("--no-llm", action="store_true", help="disable AI editing: natural/polish/developer fall back to SAGE")
    parser.add_argument("--download-editor", action="store_true", help="download the editing model (3.8 GB) and exit")
    parser.add_argument("--editor-status", action="store_true", help="show whether the editing model is installed")
    parser.add_argument("--profile", choices=PROFILES, help="basic (no AI), extended (with AI) or custom")
    args = parser.parse_args(argv)

    if args.compare:
        kinds = [kind.strip() for kind in args.kinds.split(",") if kind.strip() in CORRECTOR_MODELS]
        return compare_correctors(Path(args.compare), kinds)

    if args.corrector in ("qwen", "vikhr"):
        # Старый флаг оставляем рабочим, но предупреждаем: для правки текста
        # теперь есть режимы, и они используют другую, проверенную модель.
        print(
            "Warning: --corrector qwen/vikhr is legacy; use --mode natural|polish|developer "
            "with Qwen3-1.7B instead",
            file=sys.stderr,
        )

    if args.list_mics:
        # Все входы с индексами: индекс — то, что принимает --mic.
        devices = input_devices()
        if not devices:
            print(t("mic_none"))
        for index, name in devices:
            print(f"{index:>3}  {name}")
        return 0

    if args.editor_status:
        size = editor_disk_size()
        state = "installed" if editor_available() else "missing"
        print(f"{EDITOR_REPO}: {state}, {size:.2f} GB, dir {EDITOR_DIR}")
        if editor_available():
            print(f"device: {LlmEditor.choose_device()}")
        return 0

    if args.download_editor:
        set_language("en")
        print(f"Downloading {EDITOR_REPO} to {EDITOR_DIR}")

        def progress(percent: int) -> None:
            print(f"  {percent:3d}%", flush=True)

        ok = download_editor(progress)
        print("done" if ok else "failed")
        return 0 if ok else 1

    settings = Settings()
    settings.lang = args.lang
    set_language(settings.lang)
    if args.demo is not None:
        # Демо-файл проверяем сразу: без него приложение не должно молча
        # переключаться на микрофон.
        demo_path = Path(args.demo).expanduser()
        if not demo_path.is_file():
            print(f"Demo file not found: {args.demo}", file=sys.stderr)
            return 2
        settings.demo_file = str(demo_path.resolve())
    if args.corrector:
        settings.corrector_kind = args.corrector
    settings.save_sessions = args.save_sessions
    settings.opaque = args.opaque
    if args.no_correct:
        settings.corrector_enabled = False

    stored = load_user_settings()
    load_mode_choice(settings)
    suggest_hint = ""
    if args.profile:
        apply_profile(settings, args.profile)
        settings.profile_suggested = True
        remember_mode(settings)
    elif "profile" not in stored:
        # Первый запуск: предложить конфигурацию по железу, но ничего не качать.
        profile, reason = suggest_profile(detect_capabilities())
        apply_profile(settings, profile)
        settings.profile_suggested = True
        remember_mode(settings)
        if profile == "basic":
            suggest_hint = t("profile_suggested", reason=t(f"prof_reason_{reason}"))
    # Явные флаги сильнее профиля: `--profile extended --no-llm` значит «без AI».
    if args.mode:
        settings.mode = args.mode
    if args.no_llm:
        settings.llm_enabled = False
    if settings.mode not in visible_modes(settings):
        # Режим недоступен в этой конфигурации (например, Natural при --lang en):
        # не оставляем интерфейс в состоянии «выбрано то, чего нет».
        settings.mode = "clean"
    if args.mode or args.no_llm:
        remember_mode(settings)

    load_device_choice(settings)
    if args.mic:
        devices = input_devices()
        if args.mic.strip().isdigit():
            index = int(args.mic)
        else:
            index = match_device(devices, args.mic)
        if index is None or not any(index == item for item, _ in devices):
            print(f"Unknown microphone: {args.mic}", file=sys.stderr)
            for item, name in devices:
                print(f"{item:>3}  {name}", file=sys.stderr)
            return 2
        remember_device(settings, index)
        print(f"Microphone: {settings.input_device_name or index} ({index})")
    apply_stored_device(settings)

    _dpi_awareness()
    if _already_running():
        print(t("already_running"))
        return 0
    app = App(settings)
    if suggest_hint:
        # Показываем после загрузки моделей, не открывая окно сами:
        # иначе автозапуск настроек перебивает стартовый экран.
        app.startup_hint = suggest_hint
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


