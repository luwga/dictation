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
import os
import queue
import re
import sys
import threading
import time
import tkinter as tk
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

import winpaste
from dictation_ui import widgets
from dictation_ui.settings_window import SettingsWindow
from dictation_ui.theme import (
    configure_from_settings,
    rounded_points,
    theme as ui_theme,
    ui_language,
)

# ---------------------------------------------------------------- настройки

APP_VERSION = "0.3.0"
PRODUCT_URL = "https://github.com/luwga/dictation"
DEFAULT_HOTKEY = "ctrl+alt+d"

HOTKEY_VK = 0x44  # клавиша D: код виртуальной клавиши не зависит от раскладки
WINDOW_WIDTH = 740
WINDOW_MAX_LINES = 9
WINDOW_MIN_LINES = 2
BOTTOM_MARGIN = 96

TRANSPARENT_KEY = "#010203"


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
    # Мастер первого запуска пройден (или явно пропущен).
    onboarding_done: bool = False

    # --- оформление
    # system | light | dark. Система означает «как в Windows».
    theme: str = "system"
    # Масштаб интерфейса поверх системного DPI: 1.0 — как в Windows.
    ui_scale: float = 1.0
    # auto | on | off. auto следует настройке Windows «показывать анимации».
    animations: str = "auto"

    # --- язык интерфейса
    # auto | ru | en. auto — на языке диктовки, как было до появления настройки.
    ui_lang: str = "auto"

    # --- поведение
    launch_at_startup: bool = False
    # Показывать окно при старте; по умолчанию приложение живёт в трее.
    show_window_on_start: bool = False
    # Горячая клавиша в разборе не хранится: пара (модификаторы, клавиша)
    # вычисляется из строки, чтобы файл настроек оставался читаемым.
    hotkey: str = "ctrl+alt+d"
    # Применять ли личный словарь в режиме Clean.
    clean_use_glossary: bool = True
    # Диктовки сохраняются в .sessions/ — выключено по умолчанию.
    save_sessions: bool = False
    # Что делать с готовым текстом: вставлять в активное окно (paste) или
    # только копировать в буфер (copy). По умолчанию — copy: включать
    # автоматическую вставку без ведома пользователя нельзя.
    paste_mode: str = "copy"
    # Спрашивали ли пользователя о вставке. Нужно, чтобы обновление с 0.1.0
    # задало вопрос один раз, а не включало вставку молча.
    paste_mode_asked: bool = False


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
STATUS_BUSY = {'recording', 'finishing', 'correcting', 'printing', 'editing', 'pasting'}

# Почему текст остался в буфере вместо вставки. Ключи причин приходят из
# winpaste.decide_paste и winpaste.PasteOutcome.
PASTE_REASONS = {
    "mode_copy",
    "no_target",
    "own_target",
    "closed",
    "no_foreground",
    "switched",
    "focus",
    "elevated",
    "clipboard_busy",
    "sendinput",
    "empty",
    "unavailable",
}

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
        "editing": "Правка текста",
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
        "mode_fallback": "AI не справилась, оставлен текст SAGE",
        "profile_basic": "Базовый: GigaAM + SAGE, без AI",
        "profile_extended": "Расширенный: ещё Natural, Polish, Developer",
        "profile_custom": "Пользовательский",
        "profile_short_basic": "Базовый",
        "profile_short_extended": "Расширенный",
        "profile_short_custom": "Свой",
        "profile_suggested": "Подобрана базовая конфигурация: {reason}. AI-редактирование можно включить в настройках",
        "prof_reason_videocard-missing": "видеокарта NVIDIA не найдена",
        "prof_reason_low-vram": "свободной видеопамяти мало",
        "prof_reason_low-ram": "мало оперативной памяти",
        "prof_reason_tight-vram": "видеопамяти впритык",
        "prof_reason_ok": "памяти достаточно",
        "settings_title": "AI и обработка",
        "settings_profile": "Конфигурация",
        "settings_ai": "AI-редактирование (Natural, Polish, Developer)",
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
        "settings_autounload_never": "никогда",
        "settings_autounload_min": "{minutes} мин",
        "settings_close": "Закрыть",
        "brand_tagline": "Локальная диктовка",
        "settings_header_kicker": "Настройки",
        "settings_autosave": "Изменения сохраняются сразу",
        "settings_lang_note": "AI-режимы доступны только для русского языка",
        "tray_settings": "Настройки…",
        "settings_device": "Устройство: {device}, свободно {free} ГБ видеопамяти",
        "settings_device_cpu": "Видеокарта NVIDIA не найдена: AI-редактирование будет очень медленным",
        "mode_unavailable": "{name} ({reason})",
        "editor_downloaded": "Модель редактирования скачана",
        "editor_download_failed": "Не удалось скачать модель редактирования: {error}",
        "editor_downloading": "Идёт скачивание модели редактирования",
        "tray_quit": "Выход",
        "already_running": "Диктовка уже запущена: ищите иконку в трее.",

        # --- окно диктовки: подвал и действия
        "footer_boot": "Загружаю модели. Первый запуск скачивает веса.",
        "footer_recording": "Говорите. Esc или то же сочетание остановит запись.",
        "footer_finishing": "Останавливаю запись.",
        "footer_correcting": "Исправляю знаки и ошибки.",
        "footer_printing": "Печатаю текст.",
        "footer_done": "Текст уже в буфере обмена.",
        "footer_editing": "Правьте текст, Esc или Ctrl+Enter сохранит.",
        "footer_error": "Проверьте микрофон и попробуйте снова.",
        "footer_mode_unavailable": "Режим недоступен: {reason}",
        "action_copy": "Копировать",
        "action_edit": "Править",
        "action_retry": "Ещё раз",
        "action_settings": "Настройки",
        "action_refresh": "Обновить список",
        "copied_again": "Текст скопирован",
        "unexpected_error": "Внутренняя ошибка: {error}",
        "corrector_ready": "Корректор загружен",
        "editor_download_idle": "Скачивание не идёт",
        "editor_cancelling": "Отменяю скачивание",
        "editor_download_cancelled": "Скачивание отменено, его можно продолжить позже",
        "scale_applies_later": "Масштаб применится, когда диктовка закончится",

        # --- настройки: навигация
        "nav_group_app": "Приложение",
        "nav_group_processing": "Обработка",
        "nav_group_system": "Система",
        "nav_general": "Основные",
        "nav_general_hint": "Запуск, поведение и язык.",
        "nav_microphone": "Микрофон",
        "nav_microphone_hint": "Какое устройство слушает и работает ли оно.",
        "nav_ai": "AI и модели",
        "nav_ai_hint": "Qwen нужен для Natural, Polish и Developer. Raw и Clean работают без него.",
        "nav_modes": "Режимы",
        "nav_modes_hint": "Что показывать в интерфейсе и как обрабатывается текст.",
        "nav_hotkeys": "Горячие клавиши",
        "nav_hotkeys_hint": "Сочетание, которое начинает и останавливает диктовку.",
        "nav_appearance": "Внешний вид",
        "nav_appearance_hint": "Тема, масштаб и анимации.",
        "nav_advanced": "Дополнительно",
        "nav_advanced_hint": "Диагностика, версии и сброс настроек.",

        # --- настройки: основные
        "settings_behaviour": "Запуск и поведение",
        "settings_behaviour_hint": "Что происходит при входе в Windows и при запуске приложения.",
        "settings_autostart": "Запускать вместе с Windows",
        "settings_autostart_hint": "Приложение будет ждать в трее после входа.",
        "settings_autostart_failed": "Не удалось создать ярлык в автозагрузке",
        "settings_show_on_start": "Показывать окно при запуске",
        "settings_show_on_start_hint": "Иначе приложение запускается молча и живёт в трее.",
        "settings_history": "Сохранять историю диктовок",
        "settings_history_hint": "Аудио и текст попадут в папку приложения. По умолчанию выключено.",
        "settings_default_mode_hint": "С него начинается каждая диктовка.",
        "settings_modes_hidden_hint": "Часть режимов скрыта. Включить их можно в разделе «Режимы».",
        "settings_language": "Язык",
        "settings_language_hint": "Язык интерфейса и язык распознавания это разные настройки.",
        "settings_ui_language": "Язык интерфейса",
        "settings_lang_auto": "Как язык диктовки",
        "settings_dictation_language": "Язык диктовки",
        "settings_language_restart_hint": "Смена языка диктовки применится после перезапуска: модель распознавания загружается при старте.",
        "settings_setup": "Мастер настройки",
        "settings_run_wizard": "Пройти мастер настройки заново",

        # --- настройки: микрофон
        "settings_no_microphone": "Микрофон не найден",
        "settings_no_microphone_hint": "Подключите микрофон или гарнитуру и обновите список.",
        "settings_microphone": "Устройство записи",
        "settings_microphone_hint": "Выбор запоминается по имени: после переподключения гарнитуры индекс меняется.",
        "settings_mic_default": "Системный по умолчанию",
        "settings_mic_live_hint": "Проверка записи: скажите пару слов и посмотрите на индикатор.",
        "settings_mic_test": "Проверить микрофон",
        "settings_mic_testing": "Проверяю…",
        "settings_mic_testing_hint": "Говорите обычным голосом.",
        "settings_mic_test_heard": "Слышно хорошо",
        "settings_mic_test_silent": "Тишина: проверьте, что микрофон включён и не занят другим приложением",
        "settings_mic_test_error": "Не удалось записать: {error}",
        "settings_mic_system": "Будет использован микрофон по умолчанию",
        "settings_mic_behaviour": "Если микрофона нет",
        "settings_mic_missing_hint": "Диктовка не начнётся, вместо этого появится понятное сообщение. Текст и настройки не теряются.",

        # --- настройки: AI и модели
        "settings_ai_title": "Нейросеть для редактирования",
        "settings_ai_hint": "Natural, Polish и Developer переписывают текст. Без весов приложение работает в Raw и Clean.",
        "settings_ai_switch_hint": "Выключение сразу освобождает видеопамять.",
        "settings_no_gpu": "Видеокарта NVIDIA не найдена",
        "settings_model_loaded_hint": "Модель в памяти, первый ответ будет быстрым.",
        "settings_model_missing_hint": "Сначала скачайте веса. Ничего не скачивается без вашего согласия.",
        "settings_model_disabled_hint": "Редактирование выключено, режимы Natural, Polish и Developer скрыты.",
        "settings_cancel_download": "Отменить скачивание",
        "settings_profile_hint": "Базовый профиль работает на любой машине. Расширенный включает Qwen.",
        "profile_custom_hint": "Своя комбинация: модель и режимы включаются вручную.",
        "settings_memory": "Память",
        "settings_memory_hint": "Модель выгружается после простоя и освобождает видеопамять.",

        # --- настройки: режимы
        "settings_modes_hint": "Raw и Clean доступны всегда. Остальные можно скрыть.",
        "settings_modes_raw_note": "Скрыть можно только AI-режимы.",
        "settings_clean_options": "Исправление текста",
        "settings_clean_options_hint": "Эти настройки влияют на обработку сразу.",
        "settings_clean_glossary": "Использовать личный словарь терминов",
        "settings_clean_glossary_hint": "Словарь возвращает терминам латинский вид: «гитхаб» становится «GitHub». Работает в Clean и в AI-режимах.",
        "settings_corrector": "Исправлять ошибки распознавания (SAGE)",
        "settings_corrector_hint": "Выключение освобождает память, но Clean станет почти как Raw.",
        "settings_lang_note_hint": "Для других языков остаются Raw и Clean.",
        "settings_modes_legend": "Что делает каждый режим",
        "settings_modes_legend_hint": "Коротко, чтобы выбрать осознанно.",
        "mode_desc_raw": "Текст распознавания без правок.",
        "mode_desc_clean": "Знаки, регистр и ошибки распознавания исправляет SAGE.",
        "mode_desc_natural": "Устная речь становится письменной. Qwen переписывает формулировки.",
        "mode_desc_polish": "Структура и формулировки аккуратнее, смысл сохраняется.",
        "mode_desc_developer": "Термины и код латиницей, технические названия не переводятся.",

        # --- настройки: горячие клавиши
        "settings_hotkey": "Сочетание клавиш",
        "settings_hotkey_hint": "Работает в любом приложении, пока Dictation запущена.",
        "settings_hotkey_press": "Нажмите новое сочетание",
        "settings_hotkey_reset": "Сбросить по умолчанию",
        "settings_hotkey_test": "Проверить",
        "settings_hotkey_test_hint": "Нажмите сочетание при открытом окне диктовки",
        "settings_hotkey_conflict_hint": "Сочетания, которые забирает Windows, отключены. Другие программы могут занимать свои: если клавиши не срабатывают, выберите другое.",
        "settings_hotkey_invalid": "Сочетание не распознано",
        "settings_hotkey_applied": "Горячая клавиша: {combo}",
        "hotkey_invalid": "Не удалось разобрать сочетание",
        "hotkey_window_key": "Сочетания с клавишей Windows заняты системой",
        "hotkey_reserved": "{combo} уже занято Windows",
        "hotkey_needs_modifier": "Нужен Ctrl или Alt, иначе сочетание будет мешать набору текста",

        # --- настройки: внешний вид
        "settings_theme": "Тема",
        "settings_theme_hint": "Тёмная, светлая или как в Windows.",
        "settings_theme_system": "Как в Windows",
        "settings_theme_light": "Светлая",
        "settings_theme_dark": "Тёмная",
        "settings_scale": "Масштаб интерфейса",
        "settings_scale_hint": "Увеличивает текст и элементы поверх системного масштаба.",
        "settings_scale_note": "На маленьком экране 125% может не поместиться.",
        "settings_motion": "Анимации",
        "settings_motion_hint": "Индикатор записи и переходы.",
        "settings_motion_auto": "Как в Windows",
        "settings_motion_on": "Включены",
        "settings_motion_off": "Выключены",

        # --- настройки: дополнительно
        "settings_diagnostics": "Диагностика",
        "settings_diagnostics_hint": "Отчёт без аудио и текстов: версии, железо, состояние моделей.",
        "settings_diag_save": "Сохранить отчёт",
        "settings_diag_copy": "Скопировать",
        "settings_open_logs": "Открыть журналы",
        "settings_path_settings": "Настройки",
        "settings_path_logs": "Журналы",
        "settings_path_models": "Модели",
        "settings_diag_saved": "Отчёт сохранён: {path}",
        "settings_diag_copied": "Отчёт скопирован",
        "settings_about": "О приложении",
        "settings_about_hint": "Версия и ссылки.",
        "settings_about_version": "версия {version}",
        "settings_open_releases": "Страница релизов",
        "settings_open_readme": "Документация",
        "settings_reset": "Сброс",
        "settings_reset_hint": "Осторожно: действия ниже необратимы.",
        "settings_reset_button": "Сбросить настройки",
        "settings_remove_model": "Удалить модель (3,8 ГБ)",
        "settings_reset_note": "Сброс вернёт значения по умолчанию. Мастер настройки можно пройти заново.",
        "settings_reset_confirm": "Вернуть все настройки к значениям по умолчанию?",
        "settings_reset_done": "Настройки сброшены",
        "settings_remove_model_confirm": "Удалить веса Qwen3-1.7B? Их можно скачать снова.",
        "settings_remove_model_done": "Модель удалена",

        # --- мастер первого запуска
        "wizard_title": "Настройка",
        "wizard_step_welcome": "Приветствие",
        "wizard_step_hardware": "Компьютер",
        "wizard_step_profile": "Конфигурация",
        "wizard_step_microphone": "Микрофон",
        "wizard_step_install": "Компоненты",
        "wizard_step_finish": "Готово",
        "wizard_back": "Назад",
        "wizard_next": "Далее",
        "wizard_skip": "Пропустить",
        "wizard_finish": "Готово",
        "wizard_welcome_title": "Давайте настроим диктовку",
        "wizard_welcome_subtitle": "Несколько минут, и можно говорить.",
        "wizard_welcome_body": "Dictation слушает микрофон по горячей клавише, распознаёт речь и кладёт готовый текст в буфер обмена. Дальше его можно вставить в любое приложение.",
        "wizard_welcome_local": "Всё считается на этом компьютере: аудио и текст никуда не отправляются. Для распознавания нужна видеокарта NVIDIA с драйвером CUDA, это проверим на следующем шаге.",
        "wizard_welcome_hotkey": "Горячая клавиша {combo} начинает и останавливает запись. Приложение живёт в трее.",
        "wizard_checking": "Смотрю, что установлено…",
        "wizard_hardware_title": "Что на этом компьютере",
        "wizard_hardware_subtitle": "Ничего не скачивается, только проверка.",
        "wizard_gpu": "Видеокарта",
        "wizard_vram": "Видеопамять",
        "wizard_vram_value": "{free} из {total} ГБ свободно",
        "wizard_no_cuda": "не найдена",
        "wizard_ram": "Оперативная память",
        "wizard_gb": "{value} ГБ",
        "wizard_disk": "Свободно на диске",
        "wizard_mics": "Микрофоны",
        "wizard_mic_count": "найдено: {count}",
        "wizard_editor_model": "Модель редактирования",
        "wizard_installed_gb": "{size:.1f} ГБ установлено",
        "wizard_not_installed": "не скачана",
        "wizard_hardware_note": "Конфигурацию выбираете вы: приложение только советует, исходя из свободной памяти.",
        "wizard_recommendation": "Рекомендация: {reason}",
        "wizard_profile_title": "Выберите конфигурацию",
        "wizard_profile_subtitle": "Это можно изменить в любой момент.",
        "wizard_recommended": "Рекомендуем",
        "wizard_profile_basic_body": "GigaAM и SAGE. Режимы Raw и Clean. Работает без Qwen и лишней памяти.",
        "wizard_profile_extended_body": "Всё из базового плюс Qwen3-1.7B. Режимы Natural, Polish, Developer. Нужно около 5 ГБ видеопамяти.",
        "wizard_profile_custom_body": "Соберите сами: включите AI и выберите режимы.",
        "wizard_profile_hint_basic": "Самый безопасный выбор: работает на любой машине, где запускается распознавание.",
        "wizard_profile_hint_extended": "Нужно около 5 ГБ свободной видеопамяти. Если её меньше, текст не потеряется: сработает запасной путь через SAGE.",
        "wizard_profile_hint_custom": "После мастера загляните в раздел «Режимы» и включите нужное.",
        "wizard_mic_title": "Микрофон",
        "wizard_mic_subtitle": "Проверим, что вас слышно.",
        "wizard_mic_none": "Микрофоны не найдены",
        "wizard_mic_none_hint": "Подключите микрофон или гарнитуру и вернитесь на этот шаг. Настроить можно и позже.",
        "wizard_mic_hint": "Выберите устройство и нажмите «Проверить микрофон».",
        "wizard_mic_listen": "Говорите: записываю 1,5 секунды.",
        "wizard_install_title": "Компоненты",
        "wizard_install_subtitle": "Распознавание уже загружается в фоне.",
        "wizard_component_asr": "Распознавание GigaAM",
        "wizard_component_corrector": "Корректор SAGE",
        "wizard_component_editor": "Qwen3-1.7B для AI-режимов",
        "wizard_component_ready": "готово",
        "wizard_component_loading": "загружается",
        "wizard_component_auto_note": "Эти два компонента готовятся автоматически при первом запуске, это около 850 МБ.",
        "wizard_install_optional": "Дополнительно",
        "wizard_install_optional_hint": "AI-редактирование необязательно. Ничего не скачивается без вашего нажатия.",
        "wizard_editor_note": "Qwen3-1.7B, около 3,8 ГБ. Нужен для Natural, Polish и Developer. Можно скачать позже в настройках.",
        "wizard_finish_title": "Всё готово",
        "wizard_finish_subtitle": "Проверьте, что получилось.",
        "wizard_summary_profile": "Конфигурация",
        "wizard_summary_mode": "Режим",
        "wizard_summary_editor": "AI-модель",
        "wizard_summary_mic": "Микрофон",
        "wizard_finish_hotkey": "Нажмите {combo}, чтобы начать диктовку.",
        "wizard_finish_hint": "Окно диктовки можно перетащить. Esc скрывает его, текст остаётся в буфере обмена.",

        # --- автоматическая вставка
        "pasting": "Вставляю в {app}…",
        "pasting_hint": "Фокус переходит в {app}. Не переключайте окна.",
        "footer_pasting": "Вставляю текст в активное окно.",
        "pasted_title": "Текст вставлен",
        "pasted_footer": "Вставлено в «{app}». Буфер обмена остался вашим.",
        "pasted_footer_lost": "Вставлено в «{app}». Не все форматы прежнего буфера удалось восстановить.",
        "pasted_footer_unrestored": "Вставлено в «{app}». Прежний буфер обмена мог не восстановиться — проверьте его.",
        "paste_copied_title": "Текст в буфере",
        "paste_reason_no_target": "Вставлять некуда: диктовка началась в окне Dictation. Текст скопирован.",
        "paste_reason_own_target": "В собственное окно текст не вставляется. Текст скопирован.",
        "paste_reason_closed": "Исходное окно закрыто. Текст скопирован.",
        "paste_reason_no_foreground": "Активное окно не определено. Текст скопирован.",
        "paste_reason_switched": "Вы переключились в другое приложение, вставка отменена. Текст скопирован.",
        "paste_reason_focus": "Не удалось вернуть фокус в исходное окно. Текст скопирован.",
        "paste_reason_elevated": "Исходное приложение запущено с правами администратора, Windows запрещает вставку туда. Текст скопирован.",
        "paste_reason_clipboard_busy": "Буфер обмена занят другой программой. Текст скопирован.",
        "paste_reason_sendinput": "Windows не принял нажатие клавиш. Текст скопирован.",
        "paste_reason_empty": "Пустой текст не вставляется. Текст скопирован.",
        "paste_reason_unavailable": "Автоматическая вставка недоступна в этой системе. Текст скопирован.",
        "paste_reason_failed": "Не удалось вставить текст. Текст скопирован.",
        "paste_prompt_title": "Куда девается текст",
        "paste_prompt_body": "Dictation может сразу вставлять готовый текст туда, где вы печатали. На мгновение он записывает текст в буфер обмена и сразу возвращает прежнее содержимое.",
        "paste_prompt_paste": "Вставлять сразу",
        "paste_prompt_paste_hint": "Текст появляется в активном окне: Telegram, браузер, Word. Если окно закрыто или вы переключились, текст останется в буфере.",
        "paste_prompt_copy": "Только копировать",
        "paste_prompt_copy_hint": "Текст всегда остаётся в буфере обмена, вставляете его сами через Ctrl+V.",
        "paste_prompt_later_hint": "Можно изменить в любой момент: Настройки → Вставка.",
        "paste_choice_paste": "Автоматическая вставка включена",
        "paste_choice_copy": "Готовый текст будет копироваться в буфер",
        "nav_pasting": "Вставка",
        "nav_pasting_hint": "Куда попадает готовый текст.",
        "settings_paste_title": "Результат диктовки",
        "settings_paste_hint": "Что делать с готовым текстом.",
        "settings_paste_paste": "Вставлять в активное окно",
        "settings_paste_copy": "Только копировать",
        "settings_paste_state_on": "Текст вставляется туда, где вы начали диктовку. Буфер обмена возвращается к прежнему содержимому.",
        "settings_paste_state_off": "Текст остаётся в буфере обмена. Вставляйте его сами через Ctrl+V.",
        "settings_paste_how": "Как это работает",
        "settings_paste_how_hint": "Три правила, которые защищают ваши окна и буфер.",
        "settings_paste_how_target": "Целевое окно запоминается в момент нажатия горячей клавиши, до появления окна Dictation.",
        "settings_paste_how_focus": "Если вы намеренно переключились в другое приложение, текст не вставляется: он копируется.",
        "settings_paste_how_clipboard": "Буфер обмена сохраняется перед вставкой и восстанавливается после. Растровые изображения и метафайлы Windows восстановить не позволяет.",
        "settings_paste_test": "Проверка вставки",
        "settings_paste_test_hint": "Проверяет механизм на этом компьютере.",
        "settings_paste_test_button": "Проверить вставку",
        "settings_paste_test_note": "Откроется тестовое поле: приложение вставит в него текст тем же способом, что и в чужое окно.",
        "settings_paste_test_title": "Проверка вставки",
        "settings_paste_test_message": "Через секунду сюда будет вставлен текст. Не переключайте окна.",
        "settings_paste_test_payload": "Проверка вставки: привет, мир!",
        "settings_paste_test_wait": "Вставляю…",
        "settings_paste_test_ok": "Вставка работает, буфер обмена восстановлен.",
        "settings_paste_test_failed": "Вставка не сработала. Попробуйте ещё раз или выберите «Только копировать».",
        "settings_paste_test_restore_failed": "Буфер обмена восстановить не удалось.",
        "wizard_step_pasting": "Вставка",
        "wizard_pasting_title": "Куда девать готовый текст",
        "wizard_pasting_subtitle": "Это главное решение, его можно изменить позже.",
        "wizard_pasting_paste": "Вставлять сразу",
        "wizard_pasting_paste_body": "После диктовки текст появляется в том окне, где вы печатали: Telegram, браузер, Word, Notepad. Буфер обмена остаётся вашим.",
        "wizard_pasting_copy": "Только копировать",
        "wizard_pasting_copy_body": "Текст попадает в буфер обмена, вставляете его сами. Подходит, если вы часто копируете что-то ещё.",
        "wizard_pasting_note": "Если исходное окно закрыто или вы переключились, текст не потеряется: он окажется в буфере обмена.",
        "settings_model_verified_sha": "Файлы модели сверены с первоисточником по контрольным суммам.",
        "settings_model_verified_local": "Хеши сохранены, но с первоисточником не сверены.",
        "settings_model_verified_size": "Проверены только размеры файлов. Кнопка ниже сверяет их по контрольным суммам.",
        "settings_model_verify_action": "Проверить файлы",
        "settings_model_verifying": "Сверяю файлы модели с первоисточником. Это займёт до минуты.",
        "model_verify_ok": "Файлы модели совпали с первоисточником",
        "model_verify_failed": "Файлы модели не совпали с первоисточником: {problems}",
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
        "editing": "Edit text",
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
        "mode_fallback": "AI failed, SAGE text kept",
        "profile_basic": "Basic: GigaAM + SAGE, no AI",
        "profile_extended": "Extended: plus Natural, Polish, Developer",
        "profile_custom": "Custom",
        "profile_short_basic": "Basic",
        "profile_short_extended": "Extended",
        "profile_short_custom": "Custom",
        "profile_suggested": "Basic configuration selected: {reason}. You can enable AI editing in settings",
        "prof_reason_videocard-missing": "no NVIDIA GPU found",
        "prof_reason_low-vram": "not much free VRAM",
        "prof_reason_low-ram": "not much RAM",
        "prof_reason_tight-vram": "VRAM is tight",
        "prof_reason_ok": "enough memory",
        "settings_title": "AI and processing",
        "settings_profile": "Configuration",
        "settings_ai": "AI editing (Natural, Polish, Developer)",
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
        "settings_autounload_never": "never",
        "settings_autounload_min": "{minutes} min",
        "settings_close": "Close",
        "brand_tagline": "Local dictation",
        "settings_header_kicker": "Settings",
        "settings_autosave": "Changes are saved as you go",
        "settings_lang_note": "AI modes are available for Russian only",
        "tray_settings": "Settings…",
        "settings_device": "Device: {device}, {free} GB of video memory free",
        "settings_device_cpu": "No NVIDIA GPU found: AI editing will be very slow",
        "mode_unavailable": "{name} ({reason})",
        "editor_downloaded": "Editing model downloaded",
        "editor_download_failed": "Could not download the editing model: {error}",
        "editor_downloading": "Editing model download in progress",
        "tray_quit": "Quit",
        "already_running": "Dictation is already running: look for the tray icon.",

        # --- dictation window: footer and actions
        "footer_boot": "Loading models. The first run downloads the weights.",
        "footer_recording": "Speak. Esc or the same shortcut stops the recording.",
        "footer_finishing": "Stopping the recording.",
        "footer_correcting": "Fixing punctuation and recognition errors.",
        "footer_printing": "Typing the text.",
        "footer_done": "The text is already in the clipboard.",
        "footer_editing": "Edit the text, Esc or Ctrl+Enter saves.",
        "footer_error": "Check the microphone and try again.",
        "footer_mode_unavailable": "Mode is not available: {reason}",
        "action_copy": "Copy",
        "action_edit": "Edit",
        "action_retry": "Try again",
        "action_settings": "Settings",
        "action_refresh": "Refresh list",
        "copied_again": "Text copied",
        "unexpected_error": "Internal error: {error}",
        "corrector_ready": "Corrector loaded",
        "editor_download_idle": "Nothing is downloading",
        "editor_cancelling": "Cancelling the download",
        "editor_download_cancelled": "Download cancelled, it can be resumed later",
        "scale_applies_later": "The scale applies once dictation finishes",

        # --- settings: navigation
        "nav_group_app": "Application",
        "nav_group_processing": "Processing",
        "nav_group_system": "System",
        "nav_general": "General",
        "nav_general_hint": "Startup, behaviour and language.",
        "nav_microphone": "Microphone",
        "nav_microphone_hint": "Which device listens and whether it works.",
        "nav_ai": "AI and models",
        "nav_ai_hint": "Qwen powers Natural, Polish and Developer. Raw and Clean work without it.",
        "nav_modes": "Modes",
        "nav_modes_hint": "What appears in the interface and how the text is processed.",
        "nav_hotkeys": "Shortcuts",
        "nav_hotkeys_hint": "The combination that starts and stops dictation.",
        "nav_appearance": "Appearance",
        "nav_appearance_hint": "Theme, scale and animations.",
        "nav_advanced": "Advanced",
        "nav_advanced_hint": "Diagnostics, versions and reset.",

        # --- settings: general
        "settings_behaviour": "Startup and behaviour",
        "settings_behaviour_hint": "What happens when Windows signs in and when the app starts.",
        "settings_autostart": "Start with Windows",
        "settings_autostart_hint": "The app waits in the tray after sign in.",
        "settings_autostart_failed": "Could not create the startup shortcut",
        "settings_show_on_start": "Show the window on start",
        "settings_show_on_start_hint": "Otherwise the app starts silently and lives in the tray.",
        "settings_history": "Keep dictation history",
        "settings_history_hint": "Audio and text are saved to the app folder. Off by default.",
        "settings_default_mode_hint": "Every dictation starts in this mode.",
        "settings_modes_hidden_hint": "Some modes are hidden. Enable them in the Modes section.",
        "settings_language": "Language",
        "settings_language_hint": "Interface language and recognition language are separate settings.",
        "settings_ui_language": "Interface language",
        "settings_lang_auto": "Same as dictation",
        "settings_dictation_language": "Dictation language",
        "settings_language_restart_hint": "A new dictation language applies after a restart: the recognition model loads at startup.",
        "settings_setup": "Setup wizard",
        "settings_run_wizard": "Run the setup wizard again",

        # --- settings: microphone
        "settings_no_microphone": "No microphone found",
        "settings_no_microphone_hint": "Connect a microphone or headset and refresh the list.",
        "settings_microphone": "Recording device",
        "settings_microphone_hint": "The choice is remembered by name: the index changes after a headset reconnects.",
        "settings_mic_default": "System default",
        "settings_mic_live_hint": "Recording test: say a few words and watch the meter.",
        "settings_mic_test": "Test the microphone",
        "settings_mic_testing": "Testing…",
        "settings_mic_testing_hint": "Speak in a normal voice.",
        "settings_mic_test_heard": "Loud and clear",
        "settings_mic_test_silent": "Silence: check that the microphone is on and not busy in another app",
        "settings_mic_test_error": "Could not record: {error}",
        "settings_mic_system": "The system default microphone will be used",
        "settings_mic_behaviour": "When there is no microphone",
        "settings_mic_missing_hint": "Dictation will not start; a plain explanation appears instead. Text and settings are not lost.",

        # --- settings: AI and models
        "settings_ai_title": "Editing model",
        "settings_ai_hint": "Natural, Polish and Developer rewrite the text. Without the weights the app stays on Raw and Clean.",
        "settings_ai_switch_hint": "Turning it off frees video memory immediately.",
        "settings_no_gpu": "No NVIDIA GPU found",
        "settings_model_loaded_hint": "The model is in memory, the first answer will be quick.",
        "settings_model_missing_hint": "Download the weights first. Nothing is downloaded without your consent.",
        "settings_model_disabled_hint": "Editing is off, so Natural, Polish and Developer are hidden.",
        "settings_cancel_download": "Cancel the download",
        "settings_profile_hint": "The basic profile works on any machine. Extended adds Qwen.",
        "profile_custom_hint": "Your own mix: the model and the modes are switched on by hand.",
        "settings_memory": "Memory",
        "settings_memory_hint": "The model is unloaded after idle time and frees video memory.",

        # --- settings: modes
        "settings_modes_hint": "Raw and Clean are always available. The rest can be hidden.",
        "settings_modes_raw_note": "Only AI modes can be hidden.",
        "settings_clean_options": "Text correction",
        "settings_clean_options_hint": "These settings change processing immediately.",
        "settings_clean_glossary": "Use the personal terms dictionary",
        "settings_clean_glossary_hint": "The dictionary restores Latin spelling for terms: a Russian phonetic spelling becomes GitHub. Works in Clean and in AI modes.",
        "settings_corrector": "Fix recognition errors (SAGE)",
        "settings_corrector_hint": "Turning it off frees memory, but Clean becomes almost Raw.",
        "settings_lang_note_hint": "Other languages keep Raw and Clean.",
        "settings_modes_legend": "What each mode does",
        "settings_modes_legend_hint": "Short, so the choice is informed.",
        "mode_desc_raw": "The recognised text, untouched.",
        "mode_desc_clean": "SAGE fixes punctuation, capitalisation and recognition errors.",
        "mode_desc_natural": "Spoken speech becomes written text. Qwen rephrases it.",
        "mode_desc_polish": "Tidier structure and wording, the meaning stays.",
        "mode_desc_developer": "Terms and code in Latin script, technical names are not translated.",

        # --- settings: shortcuts
        "settings_hotkey": "Key combination",
        "settings_hotkey_hint": "Works in any application while Dictation is running.",
        "settings_hotkey_press": "Press the new combination",
        "settings_hotkey_reset": "Reset to default",
        "settings_hotkey_test": "Test",
        "settings_hotkey_test_hint": "Press the combination while the dictation window is open",
        "settings_hotkey_conflict_hint": "Combinations reserved by Windows are refused. Other apps can claim theirs: if the keys do nothing, pick another.",
        "settings_hotkey_invalid": "The combination was not recognised",
        "settings_hotkey_applied": "Shortcut: {combo}",
        "hotkey_invalid": "Could not parse the combination",
        "hotkey_window_key": "Combinations with the Windows key belong to the system",
        "hotkey_reserved": "{combo} is already used by Windows",
        "hotkey_needs_modifier": "Ctrl or Alt is required, otherwise the shortcut interferes with typing",

        # --- settings: appearance
        "settings_theme": "Theme",
        "settings_theme_hint": "Dark, light, or follow Windows.",
        "settings_theme_system": "Follow Windows",
        "settings_theme_light": "Light",
        "settings_theme_dark": "Dark",
        "settings_scale": "Interface scale",
        "settings_scale_hint": "Enlarges text and controls on top of the system scale.",
        "settings_scale_note": "On a small screen 125% may not fit.",
        "settings_motion": "Animations",
        "settings_motion_hint": "The recording indicator and transitions.",
        "settings_motion_auto": "Follow Windows",
        "settings_motion_on": "On",
        "settings_motion_off": "Off",

        # --- settings: advanced
        "settings_diagnostics": "Diagnostics",
        "settings_diagnostics_hint": "A report without audio or text: versions, hardware, model state.",
        "settings_diag_save": "Save the report",
        "settings_diag_copy": "Copy",
        "settings_open_logs": "Open the logs",
        "settings_path_settings": "Settings",
        "settings_path_logs": "Logs",
        "settings_path_models": "Models",
        "settings_diag_saved": "Report saved: {path}",
        "settings_diag_copied": "Report copied",
        "settings_about": "About",
        "settings_about_hint": "Version and links.",
        "settings_about_version": "version {version}",
        "settings_open_releases": "Releases page",
        "settings_open_readme": "Documentation",
        "settings_reset": "Reset",
        "settings_reset_hint": "Careful: the actions below cannot be undone.",
        "settings_reset_button": "Reset the settings",
        "settings_remove_model": "Delete the model (3.8 GB)",
        "settings_reset_note": "A reset restores the defaults. The setup wizard can be run again.",
        "settings_reset_confirm": "Restore all settings to their defaults?",
        "settings_reset_done": "Settings reset",
        "settings_remove_model_confirm": "Delete the Qwen3-1.7B weights? They can be downloaded again.",
        "settings_remove_model_done": "Model deleted",

        # --- first run wizard
        "wizard_title": "Setup",
        "wizard_step_welcome": "Welcome",
        "wizard_step_hardware": "Computer",
        "wizard_step_profile": "Configuration",
        "wizard_step_microphone": "Microphone",
        "wizard_step_install": "Components",
        "wizard_step_finish": "Done",
        "wizard_back": "Back",
        "wizard_next": "Next",
        "wizard_skip": "Skip",
        "wizard_finish": "Done",
        "wizard_welcome_title": "Let us set up dictation",
        "wizard_welcome_subtitle": "A couple of minutes and you can start talking.",
        "wizard_welcome_body": "Dictation listens to the microphone on a shortcut, recognises speech and puts the finished text into the clipboard. From there you can paste it into any application.",
        "wizard_welcome_local": "Everything runs on this computer: audio and text are never sent anywhere. Recognition needs an NVIDIA GPU with the CUDA driver, which the next step checks.",
        "wizard_welcome_hotkey": "The shortcut {combo} starts and stops the recording. The app lives in the tray.",
        "wizard_checking": "Looking at what is installed…",
        "wizard_hardware_title": "What this computer has",
        "wizard_hardware_subtitle": "Nothing is downloaded, this is only a check.",
        "wizard_gpu": "Graphics card",
        "wizard_vram": "Video memory",
        "wizard_vram_value": "{free} of {total} GB free",
        "wizard_no_cuda": "not found",
        "wizard_ram": "System memory",
        "wizard_gb": "{value} GB",
        "wizard_disk": "Free disk space",
        "wizard_mics": "Microphones",
        "wizard_mic_count": "found: {count}",
        "wizard_editor_model": "Editing model",
        "wizard_installed_gb": "{size:.1f} GB installed",
        "wizard_not_installed": "not downloaded",
        "wizard_hardware_note": "You choose the configuration: the app only advises, based on free memory.",
        "wizard_recommendation": "Recommendation: {reason}",
        "wizard_profile_title": "Choose a configuration",
        "wizard_profile_subtitle": "This can be changed at any time.",
        "wizard_recommended": "Recommended",
        "wizard_profile_basic_body": "GigaAM and SAGE. Raw and Clean. Works without Qwen and without extra memory.",
        "wizard_profile_extended_body": "Everything from basic plus Qwen3-1.7B. Natural, Polish, Developer. Needs about 5 GB of video memory.",
        "wizard_profile_custom_body": "Build it yourself: switch AI on and pick the modes.",
        "wizard_profile_hint_basic": "The safest choice: works on any machine where recognition runs.",
        "wizard_profile_hint_extended": "Needs about 5 GB of free video memory. With less, nothing is lost: the text falls back to SAGE.",
        "wizard_profile_hint_custom": "After the wizard, open the Modes section and enable what you need.",
        "wizard_mic_title": "Microphone",
        "wizard_mic_subtitle": "Let us check that you are heard.",
        "wizard_mic_none": "No microphones found",
        "wizard_mic_none_hint": "Connect a microphone or headset and come back to this step. You can also configure it later.",
        "wizard_mic_hint": "Pick a device and press Test the microphone.",
        "wizard_mic_listen": "Speak: recording for 1.5 seconds.",
        "wizard_install_title": "Components",
        "wizard_install_subtitle": "Recognition is already loading in the background.",
        "wizard_component_asr": "GigaAM recognition",
        "wizard_component_corrector": "SAGE corrector",
        "wizard_component_editor": "Qwen3-1.7B for AI modes",
        "wizard_component_ready": "ready",
        "wizard_component_loading": "loading",
        "wizard_component_auto_note": "These two are prepared automatically on the first run, about 850 MB.",
        "wizard_install_optional": "Optional",
        "wizard_install_optional_hint": "AI editing is optional. Nothing is downloaded without your click.",
        "wizard_editor_note": "Qwen3-1.7B, about 3.8 GB. Needed for Natural, Polish and Developer. Can be downloaded later in settings.",
        "wizard_finish_title": "All set",
        "wizard_finish_subtitle": "Check what you ended up with.",
        "wizard_summary_profile": "Configuration",
        "wizard_summary_mode": "Mode",
        "wizard_summary_editor": "AI model",
        "wizard_summary_mic": "Microphone",
        "wizard_finish_hotkey": "Press {combo} to start dictating.",
        "wizard_finish_hint": "The dictation window can be dragged. Esc hides it and the text stays in the clipboard.",

        # --- automatic paste
        "pasting": "Pasting into {app}…",
        "pasting_hint": "Focus moves to {app}. Do not switch windows.",
        "footer_pasting": "Pasting the text into the active window.",
        "pasted_title": "Text pasted",
        "pasted_footer": "Pasted into \"{app}\". Your clipboard is untouched.",
        "pasted_footer_lost": "Pasted into \"{app}\". Not every format from your previous clipboard could be restored.",
        "pasted_footer_unrestored": "Pasted into \"{app}\". Your previous clipboard may not have been restored — please check it.",
        "paste_copied_title": "Text is in the clipboard",
        "paste_reason_no_target": "Nowhere to paste: dictation started in the Dictation window. The text was copied.",
        "paste_reason_own_target": "Dictation never pastes into its own window. The text was copied.",
        "paste_reason_closed": "The original window was closed. The text was copied.",
        "paste_reason_no_foreground": "The active window could not be determined. The text was copied.",
        "paste_reason_switched": "You switched to another application, so the paste was cancelled. The text was copied.",
        "paste_reason_focus": "Could not return focus to the original window. The text was copied.",
        "paste_reason_elevated": "The original application runs as administrator, and Windows blocks input from here. The text was copied.",
        "paste_reason_clipboard_busy": "Another program is holding the clipboard. The text was copied.",
        "paste_reason_sendinput": "Windows refused the keystroke. The text was copied.",
        "paste_reason_empty": "Empty text is not pasted. The text was copied.",
        "paste_reason_unavailable": "Automatic paste is not available on this system. The text was copied.",
        "paste_reason_failed": "Could not paste the text. The text was copied.",
        "paste_prompt_title": "Where does the text go",
        "paste_prompt_body": "Dictation can paste the finished text right where you were typing. For a moment it puts the text on the clipboard and restores the previous contents immediately after.",
        "paste_prompt_paste": "Paste it",
        "paste_prompt_paste_hint": "The text appears in the active window: Telegram, a browser, Word. If the window is closed or you switched, the text stays in the clipboard.",
        "paste_prompt_copy": "Only copy it",
        "paste_prompt_copy_hint": "The text always stays in the clipboard and you paste it yourself with Ctrl+V.",
        "paste_prompt_later_hint": "Can be changed any time: Settings → Pasting.",
        "paste_choice_paste": "Automatic paste is on",
        "paste_choice_copy": "The finished text will be copied to the clipboard",
        "nav_pasting": "Pasting",
        "nav_pasting_hint": "Where the finished text goes.",
        "settings_paste_title": "Dictation result",
        "settings_paste_hint": "What happens to the finished text.",
        "settings_paste_paste": "Paste into the active window",
        "settings_paste_copy": "Only copy",
        "settings_paste_state_on": "The text is pasted where you started dictating. The clipboard returns to its previous contents.",
        "settings_paste_state_off": "The text stays in the clipboard. Paste it yourself with Ctrl+V.",
        "settings_paste_how": "How it works",
        "settings_paste_how_hint": "Three rules that protect your windows and your clipboard.",
        "settings_paste_how_target": "The target window is remembered when you press the shortcut, before the Dictation window appears.",
        "settings_paste_how_focus": "If you deliberately switched to another application, nothing is pasted: the text is copied instead.",
        "settings_paste_how_clipboard": "The clipboard is saved before the paste and restored after it. Bitmaps and metafiles cannot be restored, because Windows does not allow copying them from another process.",
        "settings_paste_test": "Paste check",
        "settings_paste_test_hint": "Tests the mechanism on this computer.",
        "settings_paste_test_button": "Check pasting",
        "settings_paste_test_note": "A test field opens and the app pastes into it the same way it pastes into another window.",
        "settings_paste_test_title": "Paste check",
        "settings_paste_test_message": "In a second the text will be pasted here. Do not switch windows.",
        "settings_paste_test_payload": "Paste check: hello, world!",
        "settings_paste_test_wait": "Pasting…",
        "settings_paste_test_ok": "Pasting works and the clipboard was restored.",
        "settings_paste_test_failed": "Pasting did not work. Try again or choose Only copy.",
        "settings_paste_test_restore_failed": "The clipboard could not be restored.",
        "wizard_step_pasting": "Pasting",
        "wizard_pasting_title": "Where the finished text should go",
        "wizard_pasting_subtitle": "This is the main choice, and it can be changed later.",
        "wizard_pasting_paste": "Paste it",
        "wizard_pasting_paste_body": "After dictation the text appears in the window where you were typing: Telegram, a browser, Word, Notepad. Your clipboard stays yours.",
        "wizard_pasting_copy": "Only copy it",
        "wizard_pasting_copy_body": "The text goes to the clipboard and you paste it yourself. Useful if you copy other things often.",
        "wizard_pasting_note": "If the original window is closed or you switched, nothing is lost: the text lands in the clipboard.",
        "settings_model_verified_sha": "The model files were checked against the upstream checksums.",
        "settings_model_verified_local": "Hashes are stored, but they were not checked against upstream.",
        "settings_model_verified_size": "Only file sizes were checked. The button below compares the files against the upstream checksums.",
        "settings_model_verify_action": "Check the files",
        "settings_model_verifying": "Comparing the model files with upstream. This can take up to a minute.",
        "model_verify_ok": "The model files match upstream",
        "model_verify_failed": "The model files do not match upstream: {problems}",
    },
}

_LANG = "ru"


def set_language(lang: str) -> None:
    """Интерфейс говорит на языке диктовки: ru, en, а для multi — английский."""
    global _LANG
    _LANG = lang if lang in STRINGS else "en"


def apply_ui_language(settings: Settings) -> None:
    """Язык интерфейса: выбранный в настройках или язык диктовки."""
    set_language(ui_language(settings))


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
    payload = json.dumps(values, ensure_ascii=False, indent=2) + "\n"
    # Write beside the target and swap atomically. A power cut in the middle of
    # a direct write used to leave half a JSON file, which was then read as
    # "no settings" and overwritten by the next save.
    temporary = USER_SETTINGS_FILE.with_name(USER_SETTINGS_FILE.name + ".tmp")
    try:
        temporary.write_text(payload, encoding="utf-8")
        os.replace(temporary, USER_SETTINGS_FILE)
    finally:
        try:
            temporary.unlink()
        except OSError:
            pass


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
    """Сохраняет всё, что должно пережить перезапуск, одним снимком.

    Сохраняется выбор пользователя (`visible_modes`), а не вычисленный набор:
    иначе выключение AI навсегда затирает отметки режимов в интерфейсе.
    """
    values = load_user_settings()
    values.update(settings_snapshot(settings))
    save_user_settings(values)


def settings_snapshot(settings: Settings) -> dict:
    """Словарь настроек для файла. Один список ключей на чтение и запись."""
    return {
        "mode": settings.mode,
        "llm_enabled": bool(settings.llm_enabled),
        "profile": settings.profile,
        "visible_modes": list(settings.visible_modes),
        "auto_unload_minutes": int(settings.auto_unload_minutes),
        "profile_suggested": bool(settings.profile_suggested),
        "onboarding_done": bool(settings.onboarding_done),
        "theme": settings.theme,
        "ui_scale": float(settings.ui_scale),
        "animations": settings.animations,
        "ui_lang": settings.ui_lang,
        "launch_at_startup": bool(settings.launch_at_startup),
        "show_window_on_start": bool(settings.show_window_on_start),
        "hotkey": settings.hotkey,
        "clean_use_glossary": bool(settings.clean_use_glossary),
        "save_sessions": bool(settings.save_sessions),
        "lang": settings.lang,
        "paste_mode": settings.paste_mode,
        "paste_mode_asked": bool(settings.paste_mode_asked),
    }


def _stored_choice(values: dict, key: str, allowed: tuple[str, ...], default: str) -> str:
    value = values.get(key)
    return value if isinstance(value, str) and value in allowed else default


def _stored_float(values: dict, key: str, default: float, low: float, high: float) -> float:
    value = values.get(key)
    if isinstance(value, bool):
        return default
    if isinstance(value, (int, float)):
        number = float(value)
    elif isinstance(value, str):
        try:
            number = float(value.replace(",", "."))
        except ValueError:
            return default
    else:
        return default
    return min(high, max(low, number))


def load_mode_choice(settings: Settings) -> None:
    """Читает настройки. Файл может быть от любой прошлой версии.

    Неизвестные ключи игнорируются, отсутствующие остаются значениями по
    умолчанию: обновление поверх v0.1.0 не должно ничего ломать.
    """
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
    settings.onboarding_done = bool(values.get("onboarding_done"))
    settings.theme = _stored_choice(values, "theme", ("system", "light", "dark"), settings.theme)
    settings.ui_scale = _stored_float(values, "ui_scale", settings.ui_scale, 0.8, 2.0)
    settings.animations = _stored_choice(values, "animations", ("auto", "on", "off"), settings.animations)
    settings.ui_lang = _stored_choice(values, "ui_lang", ("auto", "ru", "en"), settings.ui_lang)
    for key in ("launch_at_startup", "show_window_on_start", "clean_use_glossary", "save_sessions"):
        value = values.get(key)
        if isinstance(value, bool):
            setattr(settings, key, value)
    hotkey = values.get("hotkey")
    if isinstance(hotkey, str) and parse_hotkey(hotkey):
        settings.hotkey = hotkey
    settings.lang = _stored_choice(values, "lang", ("ru", "en", "multi"), settings.lang)
    # Новые версии не должны включать автоматическую вставку задним числом:
    # без явного значения режим остаётся «только копировать», а вопрос
    # пользователю задаёт paste_mode_asked = False.
    settings.paste_mode = _stored_choice(values, "paste_mode", ("paste", "copy"), settings.paste_mode)
    asked = values.get("paste_mode_asked")
    settings.paste_mode_asked = asked if isinstance(asked, bool) else False
    # Режим мог остаться от конфигурации, где он был доступен: не показываем
    # выбранным то, чего в интерфейсе нет.
    if settings.mode not in visible_modes(settings):
        settings.mode = "clean"


# --- горячая клавиша

MODIFIER_ORDER = ("ctrl", "alt", "shift", "win")
MODIFIER_LABEL = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"}
VK_NAMES = {
    "space": 0x20,
    "enter": 0x0D,
    "return": 0x0D,
    "tab": 0x09,
    "backspace": 0x08,
    "esc": 0x1B,
    "escape": 0x1B,
    "insert": 0x2D,
    "delete": 0x2E,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "left": 0x25,
    "up": 0x26,
    "right": 0x27,
    "down": 0x28,
    "`": 0xC0,
    "~": 0xC0,
    "-": 0xBD,
    "=": 0xBB,
    "[": 0xDB,
    "]": 0xDD,
    "\\": 0xDC,
    ";": 0xBA,
    "'": 0xDE,
    ",": 0xBC,
    ".": 0xBE,
    "/": 0xBF,
}
VK_LABELS = {
    0x20: "Space",
    0x0D: "Enter",
    0x09: "Tab",
    0x08: "Backspace",
    0x1B: "Esc",
    0x2D: "Insert",
    0x2E: "Delete",
    0x24: "Home",
    0x23: "End",
    0x21: "PageUp",
    0x22: "PageDown",
    0x25: "Left",
    0x26: "Up",
    0x27: "Right",
    0x28: "Down",
}
for _index in range(1, 25):
    VK_NAMES[f"f{_index}"] = 0x6F + _index
    VK_LABELS[0x6F + _index] = f"F{_index}"

# Комбинации, которые забирает Windows или другое приложение: назначить их
# значит сделать горячую клавишу непредсказуемой.
RESERVED_HOTKEYS = {
    "ctrl+alt+delete",
    "alt+f4",
    "alt+tab",
    "alt+space",
    "ctrl+esc",
    "ctrl+shift+esc",
}


def parse_hotkey(text: str | None) -> tuple[frozenset[str], int] | None:
    """Разбирает "ctrl+alt+d" в (модификаторы, код клавиши). None — не разобрать."""
    if not isinstance(text, str) or not text.strip():
        return None
    parts = [part.strip().lower() for part in text.split("+") if part.strip()]
    if len(parts) < 2:
        return None
    aliases = {"control": "ctrl", "windows": "win", "meta": "win", "cmd": "win", "option": "alt"}
    modifiers: set[str] = set()
    key: str | None = None
    for part in parts:
        part = aliases.get(part, part)
        if part in MODIFIER_ORDER:
            modifiers.add(part)
            continue
        if key is not None:
            return None
        key = part
    if key is None or not modifiers:
        return None
    key_code = VK_NAMES.get(key)
    if key_code is None:
        if len(key) == 1 and key.isalnum():
            key_code = ord(key.upper())
        else:
            return None
    return frozenset(modifiers), key_code


def format_hotkey(spec: tuple[frozenset[str], int] | None) -> str:
    if spec is None:
        return ""
    modifiers, key_code = spec
    labels = [MODIFIER_LABEL[name] for name in MODIFIER_ORDER if name in modifiers]
    labels.append(VK_LABELS.get(key_code, chr(key_code).upper() if 32 < key_code < 127 else f"VK{key_code:02X}"))
    return "+".join(labels)


def hotkey_problem(spec: tuple[frozenset[str], int] | None) -> str | None:
    """Почему сочетание не подходит. None — подходит."""
    if spec is None:
        return t("hotkey_invalid")
    modifiers, _ = spec
    label = format_hotkey(spec)
    if "win" in modifiers:
        return t("hotkey_window_key")
    if label.lower() in RESERVED_HOTKEYS:
        return t("hotkey_reserved", combo=label)
    if not (modifiers & {"ctrl", "alt"}):
        # Shift+клавиша перехватывает обычный набор текста в любом приложении.
        return t("hotkey_needs_modifier")
    return None


def current_hotkey(settings: Settings) -> tuple[frozenset[str], int]:
    """Действующая комбинация: испорченная строка в файле не должна ломать запуск."""
    return parse_hotkey(settings.hotkey) or (frozenset({"ctrl", "alt"}), HOTKEY_VK)


def change_hotkey(settings: Settings, spec: tuple[frozenset[str], int]) -> bool:
    """Записывает комбинацию, если она допустима."""
    if hotkey_problem(spec) is not None:
        return False
    settings.hotkey = "+".join(part.lower() for part in format_hotkey(spec).split("+"))
    remember_mode(settings)
    return True


# --- автозапуск, журнал, диагностика

STARTUP_DIR = (
    Path(os.environ.get("APPDATA", str(PROJECT_ROOT)))
    / "Microsoft" / "Windows" / "Start Menu" / "Programs" / "Startup"
)
STARTUP_SHORTCUT = STARTUP_DIR / "Dictation.lnk"
LOG_DIR = USER_DIR / "logs"
LOG_FILE = LOG_DIR / "dictation.log"


def autostart_enabled() -> bool:
    return STARTUP_SHORTCUT.is_file()


def set_autostart(enabled: bool) -> bool:
    """Включает и выключает запуск вместе с Windows.

    Ярлык в папке «Автозагрузка» умеет создавать только WScript.Shell, поэтому
    вызов идёт через PowerShell без окна. False означает «не получилось», и
    настройку тогда не сохраняем: обещать то, что не работает, нельзя.
    """
    import subprocess

    try:
        if not enabled:
            STARTUP_SHORTCUT.unlink(missing_ok=True)
            return not STARTUP_SHORTCUT.exists()
        STARTUP_DIR.mkdir(parents=True, exist_ok=True)
        interpreter = Path(sys.executable)
        windowless = interpreter.with_name("pythonw.exe")
        if windowless.is_file():
            interpreter = windowless
        script = Path(__file__).resolve()
        command = (
            "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:DICTATION_LNK);"
            "$s.TargetPath=$env:DICTATION_TARGET;"
            "$s.Arguments=$env:DICTATION_ARGS;"
            "$s.WorkingDirectory=$env:DICTATION_DIR;"
            "$s.Description='Dictation';"
            "$s.Save()"
        )
        environment = dict(
            os.environ,
            DICTATION_LNK=str(STARTUP_SHORTCUT),
            DICTATION_TARGET=str(interpreter),
            DICTATION_ARGS=f'"{script}"',
            DICTATION_DIR=str(script.parent),
        )
        subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", command],
            capture_output=True,
            env=environment,
            timeout=30,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        return STARTUP_SHORTCUT.is_file()
    except Exception:  # noqa: BLE001
        return False


def setup_logging() -> Path | None:
    """Журнал в файл: pythonw не имеет консоли, без него ошибки исчезают.

    Ротация на месте, чтобы папка настроек не росла бесконечно.
    """
    import logging
    from logging.handlers import RotatingFileHandler

    try:
        LOG_DIR.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(LOG_FILE, maxBytes=1_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
        root_logger = logging.getLogger("dictation")
        root_logger.setLevel(logging.INFO)
        if not root_logger.handlers:
            root_logger.addHandler(handler)
        return LOG_FILE
    except Exception:  # noqa: BLE001
        return None


def free_disk_gb(path: Path | None = None) -> float:
    """Сколько места осталось на диске, в гигабайтах."""
    import shutil

    try:
        return round(shutil.disk_usage(path or PROJECT_ROOT).free / 1024**3, 1)
    except OSError:
        return 0.0


def collect_diagnostics(settings: Settings, editor_state: tuple[str, str] = ("", ""), errors: list[str] | None = None) -> dict:
    """Снимок состояния для письма в поддержку: без аудио и без текстов."""
    caps = detect_capabilities()
    state, error = editor_state
    report = {
        "app": "Dictation",
        "version": APP_VERSION,
        "python": sys.version.split()[0],
        "executable": sys.executable,
        "platform": sys.platform,
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "capabilities": caps,
        "disk_free_gb": free_disk_gb(),
        "models": {
            "asr": settings.asr_model,
            "corrector": settings.corrector_kind if settings.corrector_enabled else "off",
            "editor_installed": editor_available(),
            "editor_disk_gb": round(editor_disk_size(), 2),
            "editor_state": state,
            "editor_error": error[:300],
            "editor_verification": editor_verification(),
        },
        "settings": settings_snapshot(settings),
        "hotkey": format_hotkey(current_hotkey(settings)),
        "autostart": autostart_enabled(),
        "recent_errors": list(errors or [])[-10:],
    }
    return report


def format_diagnostics(report: dict) -> str:
    """Человекочитаемый отчёт: его можно приложить к сообщению об ошибке."""
    caps = report.get("capabilities", {})
    models = report.get("models", {})
    lines = [
        f"Dictation {report.get('version')}",
        f"Generated: {report.get('timestamp')}",
        "",
        "System",
        f"  Platform: {report.get('platform')}",
        f"  Python: {report.get('python')}",
        f"  Executable: {report.get('executable')}",
        f"  Free disk: {report.get('disk_free_gb')} GB",
        "",
        "Hardware",
        f"  GPU: {caps.get('gpu') or 'not detected'}",
        f"  CUDA available: {caps.get('cuda')}",
        f"  VRAM: {caps.get('vram_free_gb')} free of {caps.get('vram_total_gb')} GB",
        f"  RAM: {caps.get('ram_gb')} GB",
        "",
        "Models",
        f"  Recognition: {models.get('asr')}",
        f"  Corrector: {models.get('corrector')}",
        f"  Editing model installed: {models.get('editor_installed')} ({models.get('editor_disk_gb')} GB)",
        f"  Editing model state: {models.get('editor_state') or 'unknown'}",
        f"  Editing model verification: {models.get('editor_verification') or 'size'}",
    ]
    if models.get("editor_error"):
        lines.append(f"  Editing model error: {models['editor_error']}")
    lines += ["", "Settings"]
    for key, value in sorted((report.get("settings") or {}).items()):
        lines.append(f"  {key}: {value}")
    lines.append(f"  hotkey: {report.get('hotkey')}")
    lines.append(f"  autostart: {report.get('autostart')}")
    errors = report.get("recent_errors") or []
    lines += ["", "Recent errors"]
    lines += [f"  {item}" for item in errors] or ["  none"]
    return "\n".join(lines) + "\n"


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

# Доверенные контрольные суммы берутся у первоисточника весов. Приложение
# качает с ModelScope, но те же файлы опубликованы в HuggingFace, и его API
# отдаёт sha256 для больших файлов и git-sha1 для мелких. Хеш хранится в
# манифесте: при каждом запуске 4 ГБ заново не пересчитываются.
TRUSTED_SOURCE = "huggingface"
TRUSTED_TREE_URL = "https://huggingface.co/api/models/{repo}/tree/main?recursive=true"
TRUSTED_CACHE_NAME = ".trusted.json"


def _http_json(url: str, timeout: float = 20.0):
    import urllib.request

    request = urllib.request.Request(url, headers={"User-Agent": f"Dictation/{APP_VERSION}"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _git_blob_sha1(data: bytes) -> str:
    import hashlib

    return hashlib.sha1(b"blob %d\x00" % len(data) + data).hexdigest()


def _digest_file(path: Path, algorithm: str = "sha256") -> str:
    import hashlib

    digest = hashlib.sha256() if algorithm == "sha256" else hashlib.sha1()
    if algorithm != "sha256":
        digest.update(b"blob %d\x00" % path.stat().st_size)
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _index_shards(root: Path) -> list[str]:
    """Какие шарды перечислены в индексе весов."""
    try:
        data = json.loads((root / "model.safetensors.index.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    weights = data.get("weight_map") if isinstance(data, dict) else None
    return sorted(set(weights.values())) if isinstance(weights, dict) else []


def trusted_hashes(repo: str = EDITOR_REPO, *, refresh: bool = False, max_age_hours: float = 24.0) -> dict[str, dict]:
    """Контрольные суммы из первоисточника: {name: {"size", "sha256"|"sha1"}}.

    Результат кэшируется на диск на сутки. Нет сети — нет доверенных значений:
    проверка деградирует до размера и структуры, но не превращается в отказ.
    """
    cache = MODEL_CACHE / TRUSTED_CACHE_NAME
    try:
        cached = json.loads(cache.read_text(encoding="utf-8"))
        fetched = float(cached.get("fetched", 0))
        files = cached.get("files")
        if (
            not refresh
            and isinstance(files, dict)
            and time.time() - fetched < max_age_hours * 3600
        ):
            return {str(name): dict(entry) for name, entry in files.items() if isinstance(entry, dict)}
    except (OSError, ValueError):
        pass
    try:
        tree = _http_json(TRUSTED_TREE_URL.format(repo=repo))
    except Exception:  # noqa: BLE001
        return {}
    files: dict[str, dict] = {}
    for entry in tree if isinstance(tree, list) else []:
        if not isinstance(entry, dict):
            continue
        name = str(entry.get("path") or "")
        size = entry.get("size")
        if not name or not isinstance(size, int):
            continue
        lfs = entry.get("lfs") or {}
        sha256 = str(lfs.get("oid") or "")
        if len(sha256) == 64:
            files[name] = {"size": size, "sha256": sha256}
            continue
        sha1 = str(entry.get("oid") or "")
        if len(sha1) == 40:
            files[name] = {"size": size, "sha1": sha1}
    if files:
        try:
            cache.write_text(
                json.dumps({"repo": repo, "fetched": time.time(), "files": files}, ensure_ascii=False),
                encoding="utf-8",
            )
        except OSError:
            pass
    return files


def file_digest(path: Path, trusted: dict | None) -> dict:
    """Считает тот хеш, который есть в доверенном списке."""
    entry = trusted or {}
    if entry.get("sha1"):
        return {"size": path.stat().st_size, "sha1": _digest_file(path, "sha1")}
    return {"size": path.stat().st_size, "sha256": _digest_file(path, "sha256")}


def read_manifest(root: Path) -> dict[str, int]:
    try:
        data = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    files = data.get("files") if isinstance(data, dict) else None
    if not isinstance(files, dict):
        return {}
    return {str(name): int(size) for name, size in files.items() if isinstance(size, int)}


def manifest_meta(root: Path) -> dict:
    """Манифест целиком: размеры, хеши и отметка о проверке."""
    try:
        data = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def write_manifest(
    root: Path,
    sizes: dict[str, int],
    hashes: dict[str, dict] | None = None,
    *,
    verified: bool = False,
    source: str = "",
) -> None:
    payload: dict = {"repo": EDITOR_REPO, "files": sizes}
    if hashes:
        payload["hashes"] = hashes
        payload["verified"] = bool(verified)
        payload["source"] = source
        payload["verified_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
    try:
        (root / MANIFEST_NAME).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def verify_editor_files(
    root: Path | None = None,
    *,
    trusted: dict[str, dict] | None = None,
    write: bool = True,
) -> dict:
    """Сверяет файлы модели с доверенными хешами и запоминает результат.

    Возвращает {"ok": нет расхождений, "verified": сверено с первоисточником,
    "problems": [...], "checked": сколько файлов, "root": путь}.
    """
    root = root or editor_root()
    if root is None:
        return {"ok": False, "verified": False, "problems": ["модель не установлена"], "checked": 0, "root": ""}
    if trusted is None:
        trusted = trusted_hashes()
    names = sorted(set(EDITOR_FILES) | set(read_manifest(root)))
    problems: list[str] = []
    hashes: dict[str, dict] = {}
    matched = 0
    for name in names:
        path = root / name
        if not path.is_file():
            problems.append(f"{name}: файла нет")
            continue
        entry = trusted.get(name)
        if entry and isinstance(entry.get("size"), int) and entry["size"] != path.stat().st_size:
            problems.append(f"{name}: размер {path.stat().st_size} вместо {entry['size']}")
            continue
        digest = file_digest(path, entry)
        hashes[name] = digest
        if entry:
            expected = entry.get("sha256") or entry.get("sha1")
            actual = digest.get("sha256") or digest.get("sha1")
            if expected and actual and expected != actual:
                problems.append(f"{name}: контрольная сумма не совпала")
                continue
            matched += 1
    verified = bool(trusted) and matched == len([name for name in names if name in trusted]) and not problems
    if write and hashes:
        sizes = {name: digest["size"] for name, digest in hashes.items() if "size" in digest}
        write_manifest(root, sizes, hashes, verified=verified, source=TRUSTED_SOURCE if trusted else "")
    return {
        "ok": not problems,
        "verified": verified,
        "problems": problems,
        "checked": len(hashes),
        "root": str(root),
    }


def editor_verification() -> str:
    """Как проверена модель: sha256, локальные хеши или только размер."""
    root = editor_root()
    if root is None:
        return "missing"
    meta = manifest_meta(root)
    if meta.get("verified"):
        return "trusted"
    if isinstance(meta.get("hashes"), dict) and meta["hashes"]:
        return "local"
    return "size"


def editor_root() -> Path | None:
    """Папка с целыми весами редактора.

    Неполный набор моделью не считается: пустые файлы, отсутствующий шард из
    индекса или размер, разошедшийся с манифестом, — это «не скачана».
    Проверенные хеши не пересчитываются при каждом запуске: они лежат в
    манифесте, а размеры сверяются здесь же.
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


def _download_file(url: str, destination: Path, expected: int, on_chunk=None, cancel=None) -> bool:
    """Скачивание с докачкой по кускам: обрыв стоит одного куска, а не файла.

    Открытый диапазон (`-C -`) этот сервер не отдаёт — запрос висит, поэтому
    куски запрашиваются явно (`-r start-end`) и дописываются в конец файла.
    Отмена проверяется между кусками: уже скачанное остаётся на диске и
    продолжит качаться при следующей попытке.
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
            if cancel is not None and cancel.is_set():
                part.unlink(missing_ok=True)
                return False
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


def download_editor(on_progress=None, cancel=None) -> bool:
    """Скачивает веса редактора. Только по явной просьбе пользователя.

    Недокачанный файл НЕ удаляется: следующий запуск продолжит с того же места,
    а маркер `.downloading` не даёт приложению принять половину набора за модель.
    `cancel` — threading.Event: отмена оставляет недокачанное на диске.
    """
    EDITOR_DIR.mkdir(parents=True, exist_ok=True)
    marker = EDITOR_DIR / DOWNLOADING_NAME
    marker.write_text(EDITOR_REPO, encoding="utf-8")
    total = len(EDITOR_FILES)
    sizes: dict[str, int] = {}
    completed = False
    try:
        for index, name in enumerate(EDITOR_FILES, 1):
            if cancel is not None and cancel.is_set():
                return False
            destination = EDITOR_DIR / name
            url = MODELSCOPE_URL.format(repo=EDITOR_REPO, name=name)
            expected = _remote_size(url)
            if not _download_file(url, destination, expected, cancel=cancel):
                return False
            sizes[name] = destination.stat().st_size
            if on_progress is not None:
                on_progress(int(index * 100 / total))
        # Сверка с первоисточником идёт сразу после скачивания: результат
        # ложится в манифест, поэтому 4 ГБ не пересчитываются при каждом старте.
        try:
            verify_editor_files(EDITOR_DIR, write=True)
        except Exception:  # noqa: BLE001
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
        use_glossary = self.settings.lang == "ru" and self.settings.clean_use_glossary
        try:
            if use_glossary:
                self.glossary.reload_if_changed()
                prepared = self.glossary.apply(text)
            else:
                prepared = text
            fixed = self.corrector.correct(prepared) if self.corrector else prepared
        except Exception as exc:  # noqa: BLE001
            self._emit("error", f"Корректор: {exc}")
            fixed = text
        if use_glossary:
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

    def set_corrector_enabled(self, enabled: bool) -> bool:
        """Включает и выключает SAGE на ходу.

        Выключение освобождает память сразу, включение грузит модель в фоне:
        SAGE весит немного, но загрузка занимает секунды и не должна вешать
        интерфейс.
        """
        if not enabled:
            self.corrector = None
            return True
        if self.corrector is not None or self.settings.lang != "ru":
            return True

        def work() -> None:
            try:
                self._emit("status", t("status_corrector", kind=self.settings.corrector_kind))
                self.corrector = make_corrector(self.settings)
                self._emit("editor_notice", t("corrector_ready"))
            except Exception as exc:  # noqa: BLE001
                self.corrector = None
                self._emit("error", t("corrector_failed", error=str(exc)[:160]))

        threading.Thread(target=work, name="corrector-load", daemon=True).start()
        return True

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
        if self.settings.lang == "ru" and self.settings.clean_use_glossary:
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
        self._wizard = None
        self._notice_restore = ""
        self._download_percent = 0
        # Последние ошибки: попадают в диагностический отчёт.
        self._recent_errors: list[str] = []
        # Слушатель горячей клавиши назначается из main(): окно его перезапускает.
        self.hotkey_listener = None
        self.tray_icon = None
        # Пока настройки перехватывают сочетание, горячая клавиша молчит.
        self.capturing_hotkey = False
        self._download_cancel: threading.Event | None = None
        self._pending_scale = False
        # Вставка в чужое окно: куда, нужно ли и чем закончилась.
        self._paste_target: winpaste.PasteTarget | None = None
        self._paste_pending = False
        self._paste_reason_pending = ""
        self._pasting = False
        self._last_paste: winpaste.PasteOutcome | None = None
        self._prompt_job: str | None = None
        self._paste_prompt = None

        self.root = tk.Tk()
        ui_theme.init(self.root)
        configure_from_settings(self.settings)
        apply_ui_language(self.settings)
        self._build_window()
        self.root.report_callback_exception = self._on_callback_exception
        self._poll()
        threading.Thread(target=self.engine.load, name="loader", daemon=True).start()

    # --- сборка окна

    def _build_window(self) -> None:
        """Одно плавающее окно: состояние, форма волны, текст, подвал.

        Собирается по ролям цвета из `dictation_ui.theme`: ни один цвет здесь
        не задан строкой, поэтому смена темы перерисовывает окно целиком.
        """
        root = self.root
        root.withdraw()
        root.overrideredirect(True)
        root.attributes("-topmost", True)
        if self.settings.opaque:
            background = ui_theme.color("window")
            root.configure(bg=background)
        else:
            background = TRANSPARENT_KEY
            root.attributes("-alpha", 0.96)
            try:
                root.attributes("-transparentcolor", TRANSPARENT_KEY)
            except tk.TclError:
                pass
            root.configure(bg=background)
        root.bind("<Escape>", self._on_escape)
        root.bind("<Key>", self._on_edit_key)

        self._width = ui_theme.px(WINDOW_WIDTH)
        self._inset = ui_theme.px(14)
        self._text_padx = ui_theme.px(2)
        self._text_width = self._width - 2 * self._inset - 2 * self._text_padx

        self.shell = tk.Canvas(root, bg=background, highlightthickness=0, bd=0)
        self.shell.pack(fill="both", expand=True)
        self.shell.bind("<Configure>", self._on_configure)
        self.shell.bind("<Button-1>", self._drag_start)
        self.shell.bind("<B1-Motion>", self._drag_move)

        surface = ui_theme.color("surface")
        self.content = tk.Frame(self.shell, bg=surface, bd=0, highlightthickness=0)
        self.content.place(x=self._inset, y=self._inset)

        # --- шапка: состояние слева, горячая клавиша и кнопки справа
        self.header = tk.Frame(self.content, bg=surface)
        header = self.header
        header.pack(fill="x")
        header.bind("<Button-1>", self._drag_start)
        header.bind("<B1-Motion>", self._drag_move)

        self.dot = widgets.StatusDot(header, size=10, bg=surface)
        self.dot.pack(side="left", pady=(0, ui_theme.px(1)))
        self.dot.bind("<Button-1>", self._drag_start)

        self.state_label = widgets.label(header, t("loading"), font="h1", bg=surface)
        self.state_label.pack(side="left", padx=(ui_theme.px(9), 0))
        self.state_label.bind("<Button-1>", self._drag_start)
        self.state_label.bind("<B1-Motion>", self._drag_move)

        self.mode_label = widgets.label(
            header, self._mode_text(), font="mono", color="accent", bg=surface
        )
        self.mode_label.pack(side="left", padx=(ui_theme.px(12), 0))
        self.mode_label.configure(cursor="hand2")
        self.mode_label.bind("<Button-1>", lambda _event: self.open_settings_window("modes"))
        self.mode_label.bind("<B1-Motion>", self._drag_move)

        self.close_button = widgets.IconButton(
            header, "close", self.hide, size=28, tooltip="close", bg=surface
        )
        self.close_button.pack(side="right")
        self.edit_button = widgets.IconButton(
            header, "edit", lambda: self.root.after_idle(self.edit_last_text),
            size=28, tooltip="edit", bg=surface,
        )
        self.edit_button.pack(side="right", padx=(ui_theme.px(4), 0))
        self.hotkey_label = tk.Label(
            header, text=format_hotkey(current_hotkey(self.settings)), font=ui_theme.font("mono"),
            fg=ui_theme.color("text_secondary"), bg=ui_theme.color("surface_alt"),
            padx=ui_theme.px(7), pady=ui_theme.px(2), bd=0,
        )
        self.hotkey_label.pack(side="right", padx=(0, ui_theme.px(10)))

        # --- форма волны: единственный визуальный мотив продукта
        self.waveform = widgets.Waveform(self.content, height=22, bg=surface)
        self.waveform.pack(fill="x", pady=(ui_theme.px(7), ui_theme.px(7)))

        # --- текст. Высота в строках маленькая намеренно: pack отдаёт место по
        # запросу, и Text с умолчанием в 24 строки выдавил бы подвал за край.
        self.font = ui_theme.font("dictation")
        self.line_height = self.font.metrics("linespace")
        self.text = tk.Text(
            self.content,
            wrap="word",
            font=self.font,
            height=WINDOW_MIN_LINES,
            bg=surface,
            fg=ui_theme.color("text"),
            bd=0,
            relief="flat",
            padx=self._text_padx,
            pady=ui_theme.px(4),
            insertwidth=0,
            highlightthickness=0,
            spacing1=ui_theme.px(4),
            spacing3=ui_theme.px(4),
            selectbackground=ui_theme.color("accent_soft"),
            selectforeground=ui_theme.color("text"),
            cursor="arrow",
        )
        for sequence in ("<BackSpace>", "<Delete>", "<Return>", "<KP_Enter>"):
            self.text.bind(sequence, lambda _event: "break")
        self.text.bind("<Key>", self._readonly_key)
        self.text.bind("<<Modified>>", self._on_text_modified)
        self.text.bind("<Button-1>", lambda _event: self.focus(), add="+")

        # --- подвал: что происходит и что можно сделать дальше.
        # Упакован до текста, чтобы место досталось ему первому.
        self.footer = tk.Frame(self.content, bg=surface)
        self.footer.pack(fill="x", side="bottom", pady=(ui_theme.px(8), 0))
        self._footer_rule = tk.Frame(self.footer, bg=ui_theme.color("border"), height=1)
        self._footer_rule.pack(fill="x", pady=(0, ui_theme.px(7)))
        self.footer_text = widgets.label(self.footer, "", font="caption", color="text_secondary", bg=surface, wrap=True)
        self.footer_text.pack(side="left", fill="x", expand=True)
        self.footer_actions = tk.Frame(self.footer, bg=surface)
        self.footer_actions.pack(side="right")

        self.text.pack(fill="both", expand=True, pady=(0, ui_theme.px(2)))
        self._configure_tags()

        self._footer_text = ""
        self._footer_buttons: list[widgets.Button] = []
        self._set_state("boot", t("loading_models"))
        self.text.insert("1.0", t("loading_hint"), "hint")

    def _configure_tags(self) -> None:
        palette = ui_theme.palette
        self.text.configure(
            bg=palette.surface,
            fg=palette.text,
            selectbackground=palette.accent_soft,
            selectforeground=palette.text,
        )
        self.text.tag_configure("draft", foreground=palette.text_secondary)
        self.text.tag_configure("final", foreground=palette.text)
        self.text.tag_configure("shine", background=palette.accent_soft, foreground=palette.accent)
        self.text.tag_configure("glow", background=palette.success_soft, foreground=palette.success)
        self.text.tag_configure("hint", foreground=palette.text_tertiary, font=ui_theme.font("body_large"))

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
        self._draw_shell(event.width, event.height)
        self._text_width = max(80, event.width - 2 * self._inset - 2 * self._text_padx)
        self.content.place(
            x=self._inset,
            y=self._inset,
            width=max(10, event.width - 2 * self._inset),
            height=max(10, event.height - 2 * self._inset),
        )

    def _draw_shell(self, width: int | None = None, height: int | None = None) -> None:
        """Рамка окна: тонкая граница в покое, акцентная во время записи."""
        if width is None:
            width = self.shell.winfo_width()
        if height is None:
            height = self.shell.winfo_height()
        if width <= 1 or height <= 1:
            return
        active = self.state in ("recording", "finishing", "correcting")
        self.shell.delete("plate")
        self.shell.create_polygon(
            rounded_points(0.5, 0.5, width - 0.5, height - 0.5, ui_theme.px(12)),
            fill=ui_theme.color("surface"),
            outline=ui_theme.color("accent") if active else ui_theme.color("border_strong"),
            width=ui_theme.px(2) if self.state == "recording" else 1,
            tags="plate",
        )
        self.shell.tag_lower("plate")

    # --- геометрия и состояния

    def _display_lines(self) -> int:
        """Считает строки по ширине шрифта: count() в Tk врёт на лету."""
        content = self.text.get("1.0", "end-1c")
        if not content.strip():
            return WINDOW_MIN_LINES
        width = getattr(self, "_text_width", 600)
        total = 0
        for paragraph in content.split("\n"):
            current = 0.0
            lines = 1
            for word in paragraph.split(" "):
                word_width = self.font.measure(word + " ")
                if current and current + word_width > width:
                    lines += 1
                    current = word_width
                else:
                    current += word_width
            total += lines
        return total

    def _wanted_height(self) -> int:
        lines = max(WINDOW_MIN_LINES, min(WINDOW_MAX_LINES, self._display_lines()))
        self.content.update_idletasks()
        chrome = (
            self._inset * 2
            + self.header.winfo_reqheight()
            + self.waveform.winfo_reqheight()
            + ui_theme.px(14)
            + self.footer.winfo_reqheight()
            + ui_theme.px(6)
            + ui_theme.px(8)
            + 2
        )
        # Tk adds spacing1/spacing3 to every display line and the Text widget
        # has its own vertical padding. Without those, the last hint line was
        # clipped by the footer on a fresh install.
        return chrome + lines * (self.line_height + ui_theme.px(8)) + ui_theme.px(8)

    def _place_window(self) -> None:
        height = self._wanted_height()
        width = self._width
        if self._user_pos is not None:
            x, y = self._user_pos
        else:
            screen_w = self.root.winfo_screenwidth()
            screen_h = self.root.winfo_screenheight()
            x = (screen_w - width) // 2
            y = max(0, screen_h - height - ui_theme.px(BOTTOM_MARGIN))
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
        self.root.geometry(f"{self._width}x{height}+{x}+{y}")
        self._height = height

    def _default_footer(self, state: str) -> tuple[str, list[tuple[str, Any, str]]]:
        """Что написать в подвале и какие кнопки предложить."""
        if state == "idle":
            mode = self.settings.mode if self.settings.mode in MODES else "clean"
            reason = mode_reason(self.settings, mode)
            if reason:
                return t("footer_mode_unavailable", reason=reason), [
                    (t("action_settings"), self.open_settings_window, "ghost")
                ]
            return t(f"mode_desc_{mode}"), []
        if state == "done":
            return t("footer_done"), [
                (t("action_copy"), self._copy_last_text, "ghost"),
                (t("action_edit"), self.edit_last_text, "ghost"),
            ]
        if state == "editing":
            return t("footer_editing"), []
        if state == "error":
            return t("footer_error"), [
                (t("action_settings"), self.open_settings_window, "ghost"),
                (t("action_retry"), self.start_recording, "secondary"),
            ]
        if state == "notice":
            return "", []
        if state == "pasting":
            return t("footer_pasting"), []
        return t(f"footer_{state}"), []

    def _set_footer(self, text: str, actions: list | None = None, tone: str = "text_secondary") -> None:
        self._footer_text = text or ""
        self.footer_text.configure(text=self._footer_text, fg=ui_theme.color(tone))
        for button in self._footer_buttons:
            button.destroy()
        self._footer_buttons.clear()
        surface = ui_theme.color("surface")
        for label, callback, kind in actions or []:
            button = widgets.Button(
                self.footer_actions, label, callback, kind=kind,
                height=28, padx=10, bg=surface,
            )
            button.pack(side="right", padx=(ui_theme.px(6), 0))
            self._footer_buttons.append(button)
        self._refresh_height()

    def _set_state(self, state: str, label: str, footer: str | None = None, actions: list | None = None) -> None:
        self.state = state
        self._show_header_meta(state in {"boot", "idle", "recording", "finishing", "correcting", "printing", "done"})
        color = ui_theme.state_color(state)
        self.dot.set_color(color)
        self.dot.set_pulse(state == "recording")
        busy = state in {"recording", "finishing", "correcting", "printing", "editing", "done", "error", "pasting"}
        self.state_label.configure(
            text=label,
            fg=ui_theme.color("text") if busy else ui_theme.color("text_secondary"),
        )
        self.waveform.set_mode(
            {
                "recording": "recording",
                "finishing": "working",
                "correcting": "working",
                "printing": "working",
                "pasting": "working",
                "boot": "working",
                "error": "error",
            }.get(state, "idle")
        )
        if footer is None and actions is None:
            footer, actions = self._default_footer(state)
        tone = "danger" if state == "error" else "text_secondary"
        self._set_footer(footer or "", actions, tone)
        self._draw_shell()
        if state == "idle" and self._pending_scale:
            self._pending_scale = False
            self.root.after(60, self._rebuild_for_scale)

    def _show_header_meta(self, visible: bool) -> None:
        """Mode and shortcut are useful in steady states, not in a long notice."""
        widgets = (
            (self.mode_label, "left", (ui_theme.px(12), 0)),
            (self.hotkey_label, "right", (0, ui_theme.px(10))),
        )
        for widget, side, padx in widgets:
            try:
                shown = bool(widget.winfo_manager())
                if visible and not shown:
                    if widget is self.mode_label:
                        widget.pack(side="left", after=self.state_label, padx=padx)
                    else:
                        widget.pack(side="right", padx=padx)
                elif not visible and shown:
                    widget.pack_forget()
            except tk.TclError:
                pass

    def _copy_last_text(self) -> None:
        text = self._last_text or self.text.get("1.0", "end-1c")
        if not text.strip():
            return
        if not copy_to_clipboard(text):
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        self.notify(t("copied_again"))

    def _apply_theme(self) -> None:
        """Перерисовать окно под новую тему, не трогая текст и состояние."""
        surface = ui_theme.color("surface")
        try:
            for frame in (self.header, self.content, self.footer, self.footer_actions):
                frame.configure(bg=surface)
            for label in (self.state_label, self.mode_label, self.hotkey_label, self.footer_text):
                label.configure(bg=surface)
            self.hotkey_label.configure(
                bg=ui_theme.color("surface_alt"), fg=ui_theme.color("text_secondary"),
            )
            self._footer_rule.configure(bg=ui_theme.color("border"))
            self.state_label.configure(
                fg=ui_theme.color("text") if self.state in STATUS_BUSY or self.state == "done" else ui_theme.color("text_secondary")
            )
            self.mode_label.configure(fg=self._mode_color())
            self.footer_text.configure(fg=ui_theme.color("danger" if self.state == "error" else "text_secondary"))
            self.text.configure(bg=surface, fg=ui_theme.color("text"), insertbackground=ui_theme.color("accent"))
            self._configure_tags()
        except tk.TclError:
            return
        # Canvas controls already repainted themselves on the theme event, but
        # they took their background from frames that were still in the old
        # palette at that moment. Repaint them once more now that the parent
        # surfaces have caught up.
        for control in [self.dot, self.waveform, self.close_button, self.edit_button, *self._footer_buttons]:
            try:
                control._restyle()
            except tk.TclError:
                pass
        self._draw_shell()
        self._refresh_height()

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
        if self._pasting:
            # Вставка занимает доли секунды; новая диктовка её не прерывает.
            return
        if self.state == "finishing":
            # Захват ещё дописывает последний хвост и сбрасывает состояние
            # распознавания. Второй старт в этот момент создал бы два потока
            # на одном ASR. Дождёмся перехода в correcting — оттуда новое
            # нажатие уже безопасно отменяет старую обработку.
            return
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
        if self.state == "finishing":
            return
        # Целевое окно запоминается до того, как мы покажем и сфокусируем своё:
        # иначе вставка всегда шла бы в собственное окно Dictation.
        self._remember_paste_target()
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
                decision = self._paste_decision()
                self._paste_pending = bool(decision and decision.should_paste)
                # Причина отказа нужна подвалу: окно могли закрыть, пока шла обработка.
                self._paste_reason_pending = decision.reason if decision and not decision.should_paste else ""
                self._start_reprint(event.text)
            case "error":
                self._remember_error(event.text)
                self._set_state("error", event.text)
            case "fatal":
                self._remember_error(event.text)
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
                self._remember_error(event.text)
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
                self._download_percent = 0
                self._editor_busy = False
                self.notify(t("editor_download_failed", error=event.text))
            case "editor_download_cancelled":
                self._download_percent = 0
                self._editor_busy = False
                self.refresh_settings_window()
                self.notify(t("editor_download_cancelled"), show_window=False)
            case "pasted":
                self._pasting = False
                self._last_paste = event.info.get("outcome")
                app_name = getattr(self._last_paste, "target_title", "") or ""
                if not getattr(self._last_paste, "clipboard_restored", True):
                    footer = t("pasted_footer_unrestored", app=app_name)
                    self._remember_error("paste: clipboard_not_restored")
                elif getattr(self._last_paste, "lost_formats", None):
                    footer = t("pasted_footer_lost", app=app_name)
                else:
                    footer = t("pasted_footer", app=app_name)
                self._set_state(
                    "done",
                    t("pasted_title"),
                    footer=footer,
                    actions=[(t("action_copy"), self._copy_last_text, "ghost")],
                )
            case "paste_failed":
                self._pasting = False
                outcome = event.info.get("outcome")
                reason = getattr(outcome, "reason", "failed") or "failed"
                self._remember_error(f"paste: {reason}")
                self._copy_result(event.info.get("text", ""), reason)
            case "editor_verified":
                result = event.info or {}
                self.refresh_settings_window()
                if result.get("ok") and result.get("verified"):
                    self.notify(t("model_verify_ok"))
                else:
                    problems = ", ".join(result.get("problems") or [])[:160] or "?"
                    self._remember_error(f"verify: {problems}")
                    self.notify(t("model_verify_failed", problems=problems))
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
            self._show_header_meta(False)
            self.state_label.configure(text=text)
        else:
            self._notice_restore = ""
            self._set_state("notice", text)
        self._notice_job = self.root.after(4000, self._clear_notice)

    def _clear_notice(self) -> None:
        self._notice_job = None
        if self.state in STATUS_BUSY:
            self._show_header_meta(self.state in {"recording", "finishing", "correcting", "printing"})
            if self._notice_restore:
                self.state_label.configure(text=self._notice_restore)
            self._notice_restore = ""
            return
        if self.state == "notice":
            self._set_state("idle", t("ready"))

    # --- режимы

    def _mode_text(self) -> str:
        mode = self.settings.mode if self.settings.mode in MODES else "clean"
        text = MODE_SHORT[mode].upper()
        if mode in LLM_MODES:
            reason = mode_reason(self.settings, mode)
            if reason:
                return f"· {text} — {reason}"
        return f"· {text}"

    def _mode_color(self) -> str:
        mode = self.settings.mode if self.settings.mode in MODES else "clean"
        if mode in LLM_MODES and mode_reason(self.settings, mode):
            return ui_theme.color("warning")
        return ui_theme.color("accent")

    def refresh_mode_label(self) -> None:
        label_widget = getattr(self, "mode_label", None)
        if label_widget is not None:
            label_widget.configure(text=self._mode_text(), fg=self._mode_color())
        hotkey_widget = getattr(self, "hotkey_label", None)
        if hotkey_widget is not None:
            hotkey_widget.configure(
                text=format_hotkey(current_hotkey(self.settings)),
                fg=ui_theme.color("text_secondary"), bg=ui_theme.color("surface_alt"),
            )

    def refresh_settings_window(self) -> None:
        window = getattr(self, "_settings_window", None)
        if window is None:
            return
        try:
            window.refresh()
        except tk.TclError:
            self._settings_window = None

    def open_settings_window(self, page: str | None = None) -> None:
        window = getattr(self, "_settings_window", None)
        if window is not None:
            try:
                window.top.deiconify()
                window.top.lift()
                if page:
                    window.show_page(page)
                window.refresh()
                return
            except tk.TclError:
                self._settings_window = None
        self._settings_window = SettingsWindow(self, page=page)

    def open_wizard(self) -> None:
        """Мастер первого запуска можно открыть заново из настроек."""
        from dictation_ui.wizard import SetupWizard

        wizard = getattr(self, "_wizard", None)
        if wizard is not None:
            try:
                wizard.top.deiconify()
                wizard.top.lift()
                return
            except tk.TclError:
                self._wizard = None
        self._wizard = SetupWizard(self, on_finish=self._on_wizard_finished)

    def _on_wizard_finished(self) -> None:
        self._wizard = None
        # Мастер мог включить AI, сменить микрофон и тему: окно это показывает.
        self.apply_settings()
        self._apply_theme()

    def ask_paste_mode(self) -> None:
        """Один раз спрашивает, вставлять готовый текст или только копировать.

        Нужно для обновления с 0.1.0: новая возможность не должна включаться
        молча, но и молча оставаться выключенной без объяснения нельзя.
        """
        if self.settings.paste_mode_asked:
            return
        prompt = getattr(self, "_paste_prompt", None)
        if prompt is not None:
            try:
                prompt.top.deiconify()
                prompt.top.lift()
                return
            except tk.TclError:
                self._paste_prompt = None
        from dictation_ui.paste_prompt import PastePrompt

        self._paste_prompt = PastePrompt(self, self._on_paste_mode)

    def _on_paste_mode(self, mode: str | None) -> None:
        self._paste_prompt = None
        if mode is None:
            # Закрыли без ответа: спросим при следующем запуске.
            return
        self.settings.paste_mode = mode
        self.settings.paste_mode_asked = True
        remember_mode(self.settings)
        self.refresh_settings_window()
        self.notify(
            t("paste_choice_paste") if mode == "paste" else t("paste_choice_copy"),
            show_window=False,
        )

    def set_paste_mode(self, mode: str) -> None:
        """Единственная точка смены режима: настройки, подсказки, мастер."""
        self.settings.paste_mode = mode if mode in ("paste", "copy") else "copy"
        self.settings.paste_mode_asked = True
        remember_mode(self.settings)
        self.refresh_settings_window()

    def _remember_error(self, text: str) -> None:
        if not text:
            return
        stamp = time.strftime("%H:%M:%S")
        self._recent_errors.append(f"{stamp} {text}")
        del self._recent_errors[:-10]

    def _on_callback_exception(self, exc_type, exc_value, exc_traceback) -> None:
        """Ошибка в обработчике Tk не должна исчезать молча."""
        import traceback

        message = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
        self._remember_error(str(exc_value) or exc_type.__name__)
        print(message, file=sys.stderr)
        self.notify(t("unexpected_error", error=str(exc_value)[:120]), show_window=False)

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

    def cancel_editor_download(self) -> None:
        """Отмена скачивания: уже скачанные куски остаются и продолжат качаться."""
        cancel = getattr(self, "_download_cancel", None)
        if not self._downloading or cancel is None:
            self.notify(t("editor_download_idle"), show_window=False)
            return
        cancel.set()
        self.notify(t("editor_cancelling"), show_window=False)

    def start_editor_download(self) -> None:
        """Скачивание весов — только по явному выбору пользователя, фоном.

        Прогресс показывается в окне настроек: окно диктовки не трогаем, чтобы
        не сбить запись и не показать «правится» там, где ничего не правится.
        """
        if self._downloading:
            self.notify(t("editor_downloading"), show_window=False)
            return
        cancel = threading.Event()
        self._download_cancel = cancel
        self._downloading = True
        self._download_percent = 0
        self.refresh_settings_window()

        def work() -> None:
            try:
                ok = download_editor(
                    lambda percent: self.events.put(
                        Event("editor_progress", "", {"percent": percent})
                    ),
                    cancel=cancel,
                )
                if ok:
                    kind = "editor_download_done"
                elif cancel.is_set():
                    kind = "editor_download_cancelled"
                else:
                    kind = "editor_download_error"
                self.events.put(Event(kind, ""))
            except Exception as exc:  # noqa: BLE001
                self.events.put(Event("editor_download_error", str(exc)))
            finally:
                self._downloading = False
                self._download_cancel = None

        threading.Thread(target=work, name="editor-download", daemon=True).start()

    # --- внешние действия и перестройка

    def restart_hotkey(self) -> None:
        listener = getattr(self, "hotkey_listener", None)
        restart = getattr(listener, "restart", None)
        if callable(restart):
            restart()

    def rebuild_tray(self) -> None:
        """Пересобрать меню трея после смены языка или списка микрофонов."""
        icon = getattr(self, "tray_icon", None)
        if icon is None:
            return
        try:
            icon.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            self.tray_icon = start_tray(self)
        except Exception as exc:  # noqa: BLE001
            self._remember_error(f"tray: {exc}")

    def _rebuild_for_scale(self) -> None:
        """Пересобрать окно под новый масштаб, сохранив текст и состояние."""
        if self.state in STATUS_BUSY:
            self._pending_scale = True
            self.notify(t("scale_applies_later"), show_window=False)
            return
        was_shown = self._shown
        text = self.text.get("1.0", "end-1c")
        state = self.state
        label = self.state_label.cget("text")
        self._cancel_jobs()
        self.shell.destroy()
        self._build_window()
        if text:
            self.text.delete("1.0", "end")
            self.text.insert("1.0", text, "hint" if state in ("idle", "boot") else "final")
        self._shown = False
        self._set_state(state, label)
        if was_shown:
            self.show()

    # --- правка текста в окне

    def edit_last_text(self) -> None:
        """После «Готово» текст можно поправить прямо здесь: правка снова уходит в буфер."""
        if self.state != "done":
            self.text.configure(cursor="arrow")
            self.notify(t("edit_after_done"))
            return
        self._cancel_jobs()
        self.text.configure(cursor="xterm", insertwidth=2)
        self.edit_button.set_icon("check")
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
        self.edit_button.set_icon("edit")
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
        self.text.configure(fg=ui_theme.color("text"))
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
        self._deliver(self._target)
        on_done, self._reprint_done = self._reprint_done, None
        if on_done is not None:
            on_done()

    # --- доставка текста: вставка или буфер

    def _remember_paste_target(self) -> None:
        """Запоминает окно, в котором пользователь начал диктовку."""
        self._paste_target = None
        self._paste_pending = False
        if self.settings.paste_mode != "paste" or self.settings.demo_file is not None:
            return
        target = winpaste.capture_target(os.getpid())
        if target is not None:
            self._paste_target = target

    def _paste_decision(self):
        if self.settings.paste_mode != "paste" or self.settings.demo_file is not None:
            return None
        return winpaste.decide_paste(
            mode=self.settings.paste_mode,
            target=self._paste_target,
            foreground=winpaste.describe_window(winpaste.foreground_window()),
            own_pid=os.getpid(),
            alive=winpaste.is_alive(self._paste_target),
        )

    def _paste_wanted(self) -> bool:
        decision = self._paste_decision()
        return bool(decision and decision.should_paste)

    def _deliver(self, text: str) -> None:
        """Отдаёт готовый текст в чужое окно или в буфер обмена."""
        if self._paste_pending:
            self._paste_pending = False
            self._paste_reason_pending = ""
            decision = self._paste_decision()
            if decision is not None and decision.should_paste and self._paste_target is not None:
                self._begin_paste(self._paste_target, text)
                return
            reason = decision.reason if decision is not None else "mode_copy"
            self._copy_result(text, reason)
            return
        reason, self._paste_reason_pending = self._paste_reason_pending, ""
        self._copy_result(text, reason)

    def _begin_paste(self, target: winpaste.PasteTarget, text: str) -> None:
        """Вставка идёт в фоновом потоке: окно не должно замирать."""
        self._pasting = True
        app_name = target.display_name()
        self._set_state(
            "pasting",
            t("pasting", app=app_name),
            footer=t("pasting_hint", app=app_name),
        )

        def work() -> None:
            outcome = winpaste.paste_text(target, text)
            self.events.put(Event("pasted" if outcome.ok else "paste_failed", text, {"outcome": outcome, "text": text}))

        threading.Thread(target=work, name="paste", daemon=True).start()

    def _copy_result(self, text: str, reason: str = "") -> None:
        self._last_paste = None
        if not copy_to_clipboard(text):
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
        if reason and reason != "mode_copy":
            self._set_state(
                "done",
                t("paste_copied_title"),
                footer=t(f"paste_reason_{reason}") if reason in PASTE_REASONS else t("paste_reason_failed"),
                actions=[
                    (t("action_copy"), self._copy_last_text, "ghost"),
                    (t("action_edit"), self.edit_last_text, "ghost"),
                ],
            )
            return
        # Концовка перепечатки: правка в окне опирается на последнее слово в шапке.
        self._set_state("done", self._final_note or t("done"))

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
            if self.capturing_hotkey:
                return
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

# ---------------------------------------------------------------- трей и клавиши


def tray_icon():
    """Значок в трее: параграф на кобальтовой плитке.

    Цвета фиксированы, а не из темы: значок живёт на панели задач и должен
    выглядеть одинаково в светлой и тёмной Windows. Знак параграфа — тот же
    знак, что и в мастере настроек, поэтому иконка и окна читаются как одно
    приложение, а не как случайный микрофон.
    """
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((1, 1, 62, 62), radius=16, fill="#2047C6")
    font = None
    for path in (r"C:\Windows\Fonts\georgiab.ttf", r"C:\Windows\Fonts\georgia.ttf"):
        try:
            font = ImageFont.truetype(path, 50)
            break
        except OSError:
            continue
    if font is not None:
        draw.text((32, 28), "¶", font=font, fill="#FFFFFF", anchor="mm")
    else:
        draw.rounded_rectangle((27, 15, 38, 34), radius=5, fill="#FFFFFF")
        draw.arc((19, 26, 46, 49), start=0, end=180, fill="#FFFFFF", width=3)
        draw.line((32, 49, 32, 54), fill="#FFFFFF", width=3)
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
    """Глобальная комбинация из настроек.

    Сравнение идёт по коду клавиши: с русской раскладкой буква 'd' даёт 'в',
    поэтому сравнивать символы нельзя. Класс умеет перезапускаться, чтобы
    смена комбинации в настройках работала без перезапуска приложения.
    """
    return HotkeyListener(app)


class HotkeyListener:
    """Слушатель глобальной комбинации. Перезапуск не требует перезапуска окна."""

    def __init__(self, app: App) -> None:
        self.app = app
        self._listener = None
        self.start()

    def start(self) -> None:
        from pynput import keyboard

        held: set[str] = set()
        fired = False

        def modifier(key) -> str | None:
            if key in (keyboard.Key.ctrl_l, keyboard.Key.ctrl_r, keyboard.Key.ctrl):
                return "ctrl"
            if key in (keyboard.Key.alt_l, keyboard.Key.alt_r, keyboard.Key.alt_gr, keyboard.Key.alt):
                return "alt"
            if key in (keyboard.Key.shift, keyboard.Key.shift_l, keyboard.Key.shift_r):
                return "shift"
            if key in (
                getattr(keyboard.Key, "cmd", None),
                getattr(keyboard.Key, "cmd_l", None),
                getattr(keyboard.Key, "cmd_r", None),
            ):
                return "win"
            return None

        def on_press(key):
            nonlocal fired
            name = modifier(key)
            if name is not None:
                held.add(name)
                return
            modifiers, key_code = current_hotkey(self.app.settings)
            if getattr(key, "vk", None) == key_code and modifiers <= held and not fired:
                fired = True
                self.app.actions.put("toggle")

        def on_release(key):
            nonlocal fired
            name = modifier(key)
            if name is not None:
                held.discard(name)
                return
            _, key_code = current_hotkey(self.app.settings)
            if getattr(key, "vk", None) == key_code:
                fired = False

        listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        listener.start()
        self._listener = listener

    def stop(self) -> None:
        listener, self._listener = self._listener, None
        if listener is not None:
            try:
                listener.stop()
            except Exception:  # noqa: BLE001
                pass

    def restart(self) -> None:
        self.stop()
        self.start()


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
    parser.add_argument("--lang", choices=("ru", "en", "multi"), default=None, help="dictation language")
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
    parser.add_argument("--verify-editor", action="store_true", help="recompute and verify the editing model checksums")
    parser.add_argument("--profile", choices=PROFILES, help="basic (no AI), extended (with AI) or custom")
    parser.add_argument("--setup", action="store_true", help="open the first run setup wizard")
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
        print(f"verification: {editor_verification()}")
        if editor_available():
            print(f"device: {LlmEditor.choose_device()}")
        return 0

    if args.verify_editor:
        set_language("en")
        result = verify_editor_files(write=True)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0 if result["ok"] else 1

    if args.download_editor:
        set_language("en")
        print(f"Downloading {EDITOR_REPO} to {EDITOR_DIR}")

        def progress(percent: int) -> None:
            print(f"  {percent:3d}%", flush=True)

        ok = download_editor(progress)
        print("done" if ok else "failed")
        return 0 if ok else 1

    stored = load_user_settings()
    settings = Settings()
    # Сохранённые настройки читаем до применения флагов: файл от любой прошлой
    # версии должен подхватываться, а явные флаги остаются сильнее файла.
    load_mode_choice(settings)
    if args.lang:
        settings.lang = args.lang
    apply_ui_language(settings)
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
    settings.save_sessions = settings.save_sessions or args.save_sessions
    settings.opaque = args.opaque
    if args.no_correct:
        settings.corrector_enabled = False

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
    setup_logging()
    app = App(settings)
    listener = start_hotkey(app)
    icon = start_tray(app)
    app.hotkey_listener = listener
    app.tray_icon = icon
    wizard_pending = bool(args.setup or not stored)
    if suggest_hint and not wizard_pending:
        # Показываем после загрузки моделей, не открывая окно сами:
        # иначе автозапуск настроек перебивает стартовый экран.
        app.startup_hint = suggest_hint
    if wizard_pending and hasattr(app, "open_wizard"):
        # Первый запуск: мастер объясняет приложение вместо панели настроек.
        app.root.after(250, app.open_wizard)
    elif settings.show_window_on_start and hasattr(app, "show"):
        app.root.after(400, app.show)
    # Обновление с 0.1.0: спросить про вставку один раз, не включая её молча.
    if (
        hasattr(app, "ask_paste_mode")
        and hasattr(app.root, "after")
        and stored
        and not wizard_pending
        and not settings.paste_mode_asked
    ):
        app.root.after(700, app.ask_paste_mode)
    try:
        app.root.mainloop()
    finally:
        try:
            listener.stop()
        except Exception:  # noqa: BLE001
            pass
        try:
            icon.stop()
        except Exception:  # noqa: BLE001
            pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
