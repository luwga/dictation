"""Тесты режимов обработки: Raw, Clean, Natural, Polish, Developer.

Проверяются правила, которые нельзя нарушать: Raw не трогает текст, Clean не
запускает LLM, LLM не выдумывает числа и термины, при любой ошибке текст
сохраняется. Модели не грузятся — вместо них заглушки, поэтому тесты идут за
десятую долю секунды и работают без видеокарты.

    python -m pytest tests -q
"""

from __future__ import annotations

import json
import queue
import sys
import threading
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import dictation as d  # noqa: E402

CASES_FILE = PROJECT_ROOT / "experiments" / "dataset" / "cases.json"


# ---------------------------------------------------------------- заглушки


class StubCorrector:
    """Вместо SAGE: помечает текст, чтобы было видно, что модель вызвали."""

    label = "stub-sage"

    def __init__(self, fn=None):
        self.calls = 0
        self.fn = fn or (lambda text: text)

    def correct(self, text: str) -> str:
        self.calls += 1
        return self.fn(text)


class StubEditor:
    """Вместо Qwen: запомнинает вызовы и умеет падать по команде."""

    label = "stub-editor"

    def __init__(self, fn=None, fail_load: bool = False, fail_run: bool = False):
        self.calls: list[tuple[str, str]] = []
        self.fn = fn or (lambda text, mode: text)
        self.fail_load = fail_load
        self.fail_run = fail_run
        self._loaded = False
        self.unloaded = 0

    @property
    def loaded(self) -> bool:
        return self._loaded

    def ensure_loaded(self) -> None:
        if self.fail_load:
            raise RuntimeError("модель не поднялась")
        self._loaded = True

    def edit(self, text: str, mode: str) -> str:
        self.calls.append((mode, text))
        if self.fail_run:
            raise RuntimeError("генерация сорвалась")
        return self.fn(text, mode)

    def unload(self) -> None:
        self._loaded = False
        self.unloaded += 1


def make_engine(mode: str = "clean", llm_enabled: bool = True) -> d.Engine:
    settings = d.Settings()
    settings.mode = mode
    settings.llm_enabled = llm_enabled
    engine = d.Engine(settings, queue.Queue())
    engine.corrector = StubCorrector()
    return engine


def types_of(events: queue.Queue) -> list[str]:
    kinds = []
    while not events.empty():
        kinds.append(events.get_nowait().kind)
    return kinds


# ---------------------------------------------------------------- Raw


def test_raw_returns_asr_text_untouched() -> None:
    engine = make_engine("raw")
    engine.editor = StubEditor()
    raw = "ну короче я запушил в гитхаб но сиай упал"
    assert engine._process_text(raw) == raw
    assert engine.corrector.calls == 0
    assert engine.editor.calls == []


def test_raw_ignores_llm_switch() -> None:
    engine = make_engine("raw", llm_enabled=True)
    engine.editor = StubEditor(fn=lambda text, mode: "ИСПОРЧЕНО")
    assert engine._process_text("текст") == "текст"
    assert engine.editor.calls == []


# ---------------------------------------------------------------- Clean


def test_clean_uses_sage_and_never_llm() -> None:
    engine = make_engine("clean")
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    engine.editor = StubEditor()
    result = engine._process_text("привет")
    assert result.endswith("[sage]")
    assert engine.corrector.calls == 1
    assert engine.editor.calls == [], "Clean не должен трогать LLM"


def test_clean_applies_glossary() -> None:
    engine = make_engine("clean")
    engine.corrector = StubCorrector(lambda text: "я запушил в гитхаб")
    assert "GitHub" in engine._process_text("я запушил в гитхаб")


def test_clean_failure_keeps_text() -> None:
    engine = make_engine("clean")

    def boom(_text: str) -> str:
        raise RuntimeError("sage упал")

    engine.corrector = StubCorrector(boom)
    result = engine._process_text("важный текст")
    assert "важный текст" in result
    assert "error" in types_of(engine.events)


# ---------------------------------------------------------------- LLM-режимы


@pytest.mark.parametrize("mode", ["natural", "polish", "developer"])
def test_llm_modes_route_to_editor(mode: str) -> None:
    engine = make_engine(mode)
    engine.editor = StubEditor(lambda text, m: f"<{m}>")
    assert engine._process_text("текст") == f"<{mode}>"
    assert engine.editor.calls[0][0] == mode
    assert engine.corrector.calls == 0


def test_prompt_kind_per_mode() -> None:
    assert d.MODE_PROMPT_KIND["natural"] == "detailed"
    assert d.MODE_PROMPT_KIND["polish"] == "detailed"
    assert d.MODE_PROMPT_KIND["developer"] == "short"
    # Подробный промпт содержит общие правила, короткий — только задачу.
    assert "Ты — редактор, а не автор" in d.editor_prompt("natural")
    assert "Ты — редактор, а не автор" not in d.editor_prompt("developer")


def test_editor_prompt_rejects_clean_and_raw() -> None:
    for mode in ("clean", "raw"):
        with pytest.raises(ValueError):
            d.editor_prompt(mode)


def test_llm_disabled_uses_sage() -> None:
    engine = make_engine("natural", llm_enabled=False)
    engine.editor = StubEditor()
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    assert engine._process_text("текст").endswith("[sage]")
    assert engine.editor.calls == []


def test_missing_model_falls_back_to_sage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "editor_available", lambda: False)
    engine = make_engine("natural")
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    result = engine._process_text("текст")
    assert result.endswith("[sage]")
    assert "editor_error" in types_of(engine.events)


def test_load_error_falls_back_to_sage() -> None:
    engine = make_engine("polish")
    engine.editor = StubEditor(fail_load=True)
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    assert engine._process_text("текст").endswith("[sage]")
    assert "editor_error" in types_of(engine.events)


def test_generation_error_keeps_text() -> None:
    engine = make_engine("developer")
    engine.editor = StubEditor(fail_run=True)
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    assert engine._process_text("важный текст").endswith("[sage]")
    assert "editor_error" in types_of(engine.events)


def test_oversized_output_rejected() -> None:
    engine = make_engine("natural")
    engine.editor = StubEditor(lambda text, mode: text * 3)
    assert engine._process_text("короткий текст") == "короткий текст"


def test_empty_text_skips_everything() -> None:
    for mode in d.MODES:
        engine = make_engine(mode)
        engine.editor = StubEditor()
        assert engine._process_text("") == ""
        assert engine.editor.calls == []
        assert engine.corrector.calls == 0


def test_whitespace_text_is_not_sent_to_model() -> None:
    engine = make_engine("natural")
    engine.editor = StubEditor()
    assert engine._process_text("   ").strip() == ""
    assert engine.editor.calls == []


def test_long_text_is_chunked() -> None:
    engine = make_engine("policy" if False else "polish")
    engine.settings.editor_max_chars = 200
    engine.editor = StubEditor(lambda text, mode: text.strip(" .") + ".")
    text = " ".join(f"Предложение номер {index} с некоторым количеством слов внутри." for index in range(12))
    result = engine._process_text(text)
    assert len(engine.editor.calls) > 1, "длинный текст должен резаться на куски"
    assert result.count("Предложение") == 12


def test_glossary_applied_after_llm() -> None:
    engine = make_engine("natural")
    engine.editor = StubEditor(lambda text, mode: "я запушил в гитхаб и посмотрел докер")
    result = engine._process_text("я запушил в гитхаб и посмотрел докер")
    assert "GitHub" in result
    assert "Docker" in result


def test_mode_switch_between_jobs() -> None:
    engine = make_engine("raw")
    engine.editor = StubEditor(lambda text, mode: f"<{mode}>")
    engine.corrector = StubCorrector(lambda text: text.upper())
    assert engine._process_text("важный текст") == "важный текст"
    engine.settings.mode = "clean"
    assert engine._process_text("важный текст") == "ВАЖНЫЙ ТЕКСТ"
    engine.settings.mode = "natural"
    assert engine._process_text("важный текст") == "<natural>"


def test_short_phrase_may_grow_a_little() -> None:
    """Короткую фразу можно превратить в «Привет!», но не раздуть втрое."""
    engine = make_engine("natural")
    engine.editor = StubEditor(lambda text, mode: "Привет!")
    assert engine._process_text("привет") == "Привет!"
    engine.editor = StubEditor(lambda text, mode: text * 4)
    assert engine._process_text("привет") == "привет"


def test_repeated_requests() -> None:
    engine = make_engine("natural")
    engine.editor = StubEditor(lambda text, mode: text + "!")
    first = engine._process_text("раз")
    second = engine._process_text("два")
    assert (first, second) == ("раз!", "два!")
    assert len(engine.editor.calls) == 2


def test_worker_loop_emits_final_with_mode() -> None:
    engine = make_engine("natural")
    engine.editor = StubEditor(lambda text, mode: text + " [llm]")
    engine._jobs.put((engine._session, "текст"))
    engine._jobs.put(None)
    worker = threading.Thread(target=engine._corrector_loop)
    worker.start()
    worker.join(timeout=5)
    events = []
    while not engine.events.empty():
        events.append(engine.events.get_nowait())
    finals = [event for event in events if event.kind == "final"]
    assert finals and finals[0].text.endswith("[llm]")
    assert finals[0].info.get("mode") == "natural"


# ---------------------------------------------------------------- устройство и настройки


def test_device_choice_without_gpu(monkeypatch: pytest.MonkeyPatch) -> None:
    import torch

    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    assert d.LlmEditor.choose_device() == "cpu"


def test_editor_root_prefers_main_then_alt(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    alt = tmp_path / "alt"
    alt.mkdir()
    for name in d.EDITOR_REQUIRED:
        (alt / name).write_text("{}", encoding="utf-8")
    monkeypatch.setattr(d, "EDITOR_DIR", tmp_path / "missing")
    monkeypatch.setattr(d, "EDITOR_ALT_DIRS", (alt,))
    assert d.editor_root() == alt
    assert d.editor_available() is True


def test_editor_root_none_when_nothing_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "EDITOR_DIR", tmp_path / "missing")
    monkeypatch.setattr(d, "EDITOR_ALT_DIRS", (tmp_path / "also-missing",))
    assert d.editor_root() is None
    assert d.editor_available() is False
    assert d.editor_disk_size() == 0.0


def test_mode_is_persisted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(d, "USER_DIR", tmp_path)
    settings = d.Settings()
    settings.mode = "developer"
    settings.llm_enabled = True
    d.remember_mode(settings)

    restored = d.Settings()
    d.load_mode_choice(restored)
    assert restored.mode == "developer"
    assert restored.llm_enabled is True


def test_hidden_mode_is_not_restored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Режим, которого нет в интерфейсе (AI выключен), не должен остаться выбранным."""
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"mode": "developer", "llm_enabled": False}), encoding="utf-8")
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", path)
    settings = d.Settings()
    d.load_mode_choice(settings)
    assert settings.mode == "clean"
    assert d.visible_modes(settings) == ("raw", "clean")


def test_unknown_stored_mode_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"mode": "telepathy"}), encoding="utf-8")
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", path)
    settings = d.Settings()
    settings.mode = "clean"
    d.load_mode_choice(settings)
    assert settings.mode == "clean"


# ---------------------------------------------------------------- промпты и данные


def test_prompts_match_experiments() -> None:
    """Промпты приложения обязаны совпадать с теми, на которых сняты замеры."""
    prompts = pytest.importorskip("experiments.harness.prompts")
    for mode in d.LLM_MODES:
        kind = d.MODE_PROMPT_KIND[mode]
        assert d.editor_prompt(mode) == prompts.system_prompt(mode, kind), f"промпт {mode} разошёлся"


def test_dataset_pipeline_preserves_numbers_and_terms() -> None:
    """Сквозная проверка на 70 кейсах: числа не теряются и не появляются."""
    if not CASES_FILE.exists():
        pytest.skip("датасет экспериментов недоступен")
    data = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    engine = make_engine("natural")
    engine.editor = StubEditor(lambda text, mode: text)  # «идеальная» модель: не меняет
    import re

    for case in data["cases"]:
        raw = case["raw"]
        result = engine._process_text(raw)
        assert sorted(set(re.findall(r"\d+", raw))) == sorted(set(re.findall(r"\d+", result))), case["id"]


def test_dataset_clean_mode_never_calls_llm() -> None:
    if not CASES_FILE.exists():
        pytest.skip("датасет экспериментов недоступен")
    data = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    engine = make_engine("clean")
    engine.corrector = StubCorrector(lambda text: text)
    engine.editor = StubEditor()
    for case in data["cases"]:
        engine._process_text(case["raw"])
    assert engine.editor.calls == []
    assert engine.corrector.calls == len(data["cases"])


def test_dataset_llm_mode_forbidden_facts_not_introduced() -> None:
    """Если модель не меняет текст, запрещённые кейсом факты появиться не могут."""
    if not CASES_FILE.exists():
        pytest.skip("датасет экспериментов недоступен")
    data = json.loads(CASES_FILE.read_text(encoding="utf-8"))
    engine = make_engine("developer")
    engine.editor = StubEditor(lambda text, mode: text)
    for case in data["cases"]:
        result = engine._process_text(case["raw"])
        for forbidden in case.get("must_not_add") or []:
            assert forbidden.lower() not in result.lower(), f"{case['id']}: добавлено {forbidden!r}"
