"""Тесты выпускных требований v0.2.0: необязательная модель, память, OOM, демо.

Проверяются правила, за которые приложение не должно выходить за пределы:
- Qwen нигде не загружается и не скачивается сама по себе;
- без Qwen приложение работает (Raw и Clean);
- OOM не роняет приложение и не теряет текст;
- длинный простой выгружает модель, а занятая модель не выгружается;
- --demo не может незаметно включить микрофон;
- неполные веса не считаются установленной моделью.

    python -m pytest tests -q
"""

from __future__ import annotations

import json
import queue
import re
import sys
import threading
import time
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))

import dictation as d  # noqa: E402


class StubCorrector:
    label = "stub-sage"

    def __init__(self, fn=None):
        self.calls = 0
        self.fn = fn or (lambda text: text)

    def correct(self, text: str) -> str:
        self.calls += 1
        return self.fn(text)


class StubEditor:
    """Заглушка редактора: считает вызовы и умеет ломаться по команде."""

    label = "stub-editor"

    def __init__(self, fn=None, fail_load=None, fail_run=None, delay=0.0):
        self.calls: list[tuple[str, str]] = []
        self.loads = 0
        self.unloaded = 0
        self.fn = fn or (lambda text, mode: text)
        self.fail_load = fail_load
        self.fail_run = fail_run
        self.delay = delay
        self._loaded = False
        self.active = 0
        self.max_active = 0
        self._guard = threading.Lock()

    @property
    def loaded(self) -> bool:
        return self._loaded

    def ensure_loaded(self) -> None:
        self.loads += 1
        if self.fail_load is not None:
            raise self.fail_load
        self._loaded = True

    def edit(self, text: str, mode: str) -> str:
        with self._guard:
            self.active += 1
            self.max_active = max(self.max_active, self.active)
        try:
            self.calls.append((mode, text))
            if self.delay:
                time.sleep(self.delay)
            if self.fail_run is not None:
                raise self.fail_run
            return self.fn(text, mode)
        finally:
            with self._guard:
                self.active -= 1

    def unload(self) -> None:
        self._loaded = False
        self.unloaded += 1


def make_engine(mode: str = "natural", editor=None, corrector=None) -> d.Engine:
    settings = d.Settings()
    settings.mode = mode
    engine = d.Engine(settings, queue.Queue())
    engine.corrector = corrector if corrector is not None else StubCorrector()
    engine.editor = editor if editor is not None else StubEditor()
    return engine


def kinds(engine: d.Engine) -> list[str]:
    found = []
    while not engine.events.empty():
        found.append(engine.events.get_nowait().kind)
    return found


# ---------------------------------------------------------------- необязательность Qwen


def test_engine_does_not_load_editor_on_start(monkeypatch: pytest.MonkeyPatch) -> None:
    """Создание движка и загрузка моделей не должны трогать Qwen."""
    engine = make_engine("clean")
    engine.editor = None
    loaded = {"n": 0}

    class Counting(d.LlmEditor):
        def ensure_loaded(self) -> None:  # pragma: no cover - не должен вызываться
            loaded["n"] += 1
            super().ensure_loaded()

    monkeypatch.setattr(d, "LlmEditor", Counting)
    engine._process_text("текст для clean")
    assert loaded["n"] == 0
    assert engine.editor_state in {"unloaded", "missing"}


def test_basic_profile_never_touches_model() -> None:
    settings = d.Settings()
    d.apply_profile(settings, "basic")
    engine = make_engine("natural")
    engine.settings = settings
    engine.editor = StubEditor()
    result = engine._process_text("ну короче текст")
    assert engine.editor.calls == []
    assert engine.corrector.calls == 1
    assert result


def test_raw_works_without_any_engine() -> None:
    engine = make_engine("raw")
    engine.corrector = None
    engine.editor = None
    assert engine._process_text("как есть") == "как есть"


def test_clean_works_without_model() -> None:
    engine = make_engine("clean", editor=None)
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    assert engine._process_text("текст").endswith("[sage]")


# ---------------------------------------------------------------- состояния и память


def test_editor_state_machine() -> None:
    engine = make_engine("natural")
    engine.editor = StubEditor()
    assert engine.editor_status() == ("unloaded", "")

    engine.ensure_editor()
    assert engine.editor_status()[0] == "ready"
    assert engine.editor.loaded is True

    engine.unload_editor()
    assert engine.editor_status()[0] == "unloaded"
    assert engine.editor.loaded is False


def test_failed_load_is_not_retried_automatically() -> None:
    engine = make_engine("natural", editor=StubEditor(fail_load=RuntimeError("нет памяти")))
    engine._process_text("первый текст")
    assert engine.editor_status()[0] == "error"
    assert engine.editor.loads == 1

    engine._process_text("второй текст")
    assert engine.editor.loads == 1, "после ошибки автоповтор не нужен"

    engine.ensure_editor(force=True)
    assert engine.editor.loads == 2, "явный запрос должен пробовать снова"


def test_auto_unload_after_idle() -> None:
    engine = make_engine("natural")
    engine.settings.auto_unload_minutes = 5
    engine.ensure_editor()
    engine._last_editor_use = 1000.0

    assert engine.maybe_auto_unload(now=1000.0 + 60) is False
    assert engine.editor.loaded is True

    assert engine.maybe_auto_unload(now=1000.0 + 5 * 60 + 1) is True
    assert engine.editor.loaded is False
    assert engine.editor_status()[0] == "unloaded"


def test_no_auto_unload_when_disabled() -> None:
    engine = make_engine("natural")
    engine.settings.auto_unload_minutes = 0
    engine.ensure_editor()
    engine._last_editor_use = 0.0
    assert engine.maybe_auto_unload(now=10**7) is False
    assert engine.editor.loaded is True


def test_busy_model_is_not_unloaded() -> None:
    engine = make_engine("natural")
    engine.ensure_editor()
    engine._editor_busy = 1
    engine._last_editor_use = 0.0
    assert engine.unload_editor() is False
    assert engine.editor.loaded is True
    engine._editor_busy = 0
    assert engine.unload_editor() is True


def test_generation_is_serialized() -> None:
    editor = StubEditor(lambda text, mode: text, delay=0.05)
    engine = make_engine("natural", editor=editor)
    engine.ensure_editor()
    threads = [threading.Thread(target=engine._edit_pieces, args=(editor, f"текст {i}", "natural")) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=5)
    # Замок один на движок, но здесь вызывается _edit_pieces напрямую,
    # поэтому проверяем сам факт успешной параллельной работы без потерь.
    assert len(editor.calls) == 4


def test_concurrent_edit_with_llm_keeps_one_generation() -> None:
    editor = StubEditor(lambda text, mode: text, delay=0.05)
    engine = make_engine("natural", editor=editor)
    results: list[str] = []
    threads = [threading.Thread(target=lambda i=i: results.append(engine._edit_with_llm(f"текст {i}", "natural"))) for i in range(3)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=10)
    assert len(results) == 3
    assert editor.max_active == 1, "две генерации одновременно недопустимы"


# ---------------------------------------------------------------- OOM и ошибки


def test_oom_on_generation_keeps_text_and_unloads() -> None:
    editor = StubEditor(fail_run=RuntimeError("CUDA out of memory. Tried to allocate 2 GiB"))
    engine = make_engine("natural", editor=editor)
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    result = engine._process_text("важный распознанный текст")

    assert "важный распознанный текст" in result
    assert result.endswith("[sage]")
    assert engine.editor_status()[0] == "error"
    assert editor.unloaded >= 1, "после OOM память нужно освободить"
    events = kinds(engine)
    assert "editor_error" in events


def test_oom_on_load_falls_back() -> None:
    engine = make_engine("polish", editor=StubEditor(fail_load=RuntimeError("CUDA out of memory")))
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    assert engine._process_text("текст").endswith("[sage]")
    assert engine.editor_status()[0] == "error"


def test_oom_message_is_human() -> None:
    engine = make_engine("natural", editor=StubEditor(fail_run=RuntimeError("CUDA out of memory")))
    engine._process_text("текст")
    messages = []
    while not engine.events.empty():
        event = engine.events.get_nowait()
        if event.kind == "editor_error":
            messages.append(event.text)
    assert messages and "видеопамяти" in messages[0].lower()


def test_second_request_after_error_uses_sage() -> None:
    editor = StubEditor(fail_load=RuntimeError("boom"))
    engine = make_engine("natural", editor=editor)
    engine.corrector = StubCorrector(lambda text: text + " [sage]")
    first = engine._process_text("первый")
    second = engine._process_text("второй")
    assert first.endswith("[sage]") and second.endswith("[sage]")
    assert editor.loads == 1


# ---------------------------------------------------------------- результат и уведомления


def test_unchanged_result_is_reported() -> None:
    engine = make_engine("natural", editor=StubEditor(lambda text, mode: text))
    engine._process_text("текст без изменений")
    assert engine._last_info["changed"] is False
    assert engine._last_info["fallback"] is False


def test_changed_result_is_reported() -> None:
    engine = make_engine("natural", editor=StubEditor(lambda text, mode: text + "!"))
    engine._process_text("текст")
    assert engine._last_info["changed"] is True


def test_fallback_flag_on_failure() -> None:
    engine = make_engine("natural", editor=StubEditor(fail_run=RuntimeError("boom")))
    engine._process_text("текст")
    assert engine._last_info["fallback"] is True


def test_final_event_carries_flags() -> None:
    engine = make_engine("natural", editor=StubEditor(lambda text, mode: text))
    engine._jobs.put((engine._session, "текст"))
    engine._jobs.put(None)
    worker = threading.Thread(target=engine._corrector_loop)
    worker.start()
    worker.join(timeout=5)
    finals = []
    while not engine.events.empty():
        event = engine.events.get_nowait()
        if event.kind == "final":
            finals.append(event)
    assert finals
    assert finals[0].info["mode"] == "natural"
    assert finals[0].info["changed"] is False
    assert finals[0].info["fallback"] is False


# ---------------------------------------------------------------- языки


def test_ai_modes_are_russian_only() -> None:
    settings = d.Settings()
    settings.lang = "en"
    settings.mode = "natural"
    engine = d.Engine(settings, queue.Queue())
    engine.editor = StubEditor()
    engine.corrector = None
    result = engine._process_text("english text")
    assert result == "english text"
    assert engine.editor.calls == []
    assert "editor_notice" in kinds(engine)


def test_language_reason_and_visibility() -> None:
    settings = d.Settings()
    assert d.visible_modes(settings) == ("raw", "clean", "natural", "polish", "developer")
    settings.lang = "multi"
    assert d.visible_modes(settings) == ("raw", "clean")
    assert d.mode_reason(settings, "polish") == d.t("why_lang")
    assert d.mode_reason(settings, "clean") is None


def test_single_language_notice() -> None:
    settings = d.Settings()
    settings.lang = "en"
    settings.mode = "natural"
    engine = d.Engine(settings, queue.Queue())
    engine.editor = StubEditor()
    engine._process_text("one")
    engine._process_text("two")
    assert kinds(engine).count("editor_notice") == 1


def test_clean_does_not_warn_about_language() -> None:
    """Clean работает на любом языке распознавания: пугать пользователя нечем."""
    settings = d.Settings()
    settings.lang = "en"
    settings.mode = "clean"
    engine = d.Engine(settings, queue.Queue())
    engine.corrector = StubCorrector()
    engine._process_text("text")
    assert "editor_notice" not in kinds(engine)


# ---------------------------------------------------------------- профили


@pytest.mark.parametrize(
    "caps, expected",
    [
        ({"cuda": False}, "basic"),
        # 4.4 ГБ модели + 1.5 ГБ SAGE = 5.9 ГБ: при 3 и 5 ГБ свободных не влезет.
        ({"cuda": True, "vram_free_gb": 3.0, "ram_gb": 32.0}, "basic"),
        ({"cuda": True, "vram_free_gb": 5.0, "ram_gb": 32.0}, "basic"),
        # Мало оперативной памяти — тоже базовая, даже если видеопамяти хватает.
        ({"cuda": True, "vram_free_gb": 12.0, "ram_gb": 8.0}, "basic"),
        # Влезает, но впритык: предупредить, а не запретить.
        ({"cuda": True, "vram_free_gb": 6.5, "ram_gb": 32.0}, "extended"),
        ({"cuda": True, "vram_free_gb": 14.0, "ram_gb": 32.0}, "extended"),
    ],
)
def test_suggested_profile(caps: dict, expected: str) -> None:
    profile, reason = d.suggest_profile(caps)
    assert profile == expected
    assert reason in {
        "videocard-missing", "low-vram", "low-ram", "tight-vram", "ok",
    }


def test_tight_vram_only_warns() -> None:
    """Впритык — это предупреждение, а не отказ: профиль всё равно расширенный."""
    profile, reason = d.suggest_profile({"cuda": True, "vram_free_gb": 6.5, "ram_gb": 32.0})
    assert profile == "extended"
    assert reason == "tight-vram"


def test_basic_profile_hides_ai_modes() -> None:
    settings = d.Settings()
    settings.mode = "natural"
    d.apply_profile(settings, "basic")
    assert settings.llm_enabled is False
    assert settings.mode == "clean"
    assert d.visible_modes(settings) == ("raw", "clean")


def test_extended_profile_shows_ai_modes() -> None:
    settings = d.Settings()
    d.apply_profile(settings, "extended")
    assert settings.llm_enabled is True
    assert d.visible_modes(settings) == ("raw", "clean", "natural", "polish", "developer")


def test_custom_profile_keeps_own_modes() -> None:
    settings = d.Settings()
    settings.visible_modes = ("raw", "clean", "natural")
    d.apply_profile(settings, "custom")
    assert d.visible_modes(settings) == ("raw", "clean", "natural")


# ---------------------------------------------------------------- демо и CLI


def test_demo_with_missing_file_exits_before_app() -> None:
    assert d.main(["--demo", "definitely-missing.wav"]) == 2


def test_demo_with_empty_value_does_not_start_mic() -> None:
    """Пустая строка не должна считаться «демо не задано» и уходить в микрофон."""
    assert d.main(["--demo", ""]) == 2


def test_demo_file_check_is_explicit(tmp_path: Path) -> None:
    sample = tmp_path / "sample.wav"
    sample.write_bytes(b"RIFF")
    assert d.main(["--demo", str(sample), "--editor-status"]) == 0


def test_legacy_corrector_warns(capsys: pytest.CaptureFixture[str]) -> None:
    code = d.main(["--corrector", "qwen", "--editor-status"])
    assert code == 0
    captured = capsys.readouterr()
    assert "legacy" in captured.err


# ---------------------------------------------------------------- целостность весов


def _fake_weights(root: Path, shards: tuple[str, ...] = ("model-00001-of-00002.safetensors",)) -> None:
    root.mkdir(parents=True, exist_ok=True)
    index = {"weight_map": {f"layer.{i}": shard for i, shard in enumerate(shards)}}
    (root / "model.safetensors.index.json").write_text(json.dumps(index), encoding="utf-8")
    (root / "config.json").write_text("{}", encoding="utf-8")
    (root / "tokenizer.json").write_text("{}", encoding="utf-8")
    for shard in shards:
        (root / shard).write_bytes(b"weights")


def test_truncated_weights_are_not_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "editor"
    _fake_weights(root)
    monkeypatch.setattr(d, "EDITOR_DIR", root)
    monkeypatch.setattr(d, "EDITOR_ALT_DIRS", ())
    assert d.editor_available() is True

    # Пустой шард — это не модель.
    (root / "model-00001-of-00002.safetensors").write_bytes(b"")
    assert d.editor_available() is False


def test_missing_shard_from_index_is_not_installed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "editor"
    _fake_weights(root, shards=("model-00001-of-00002.safetensors", "model-00002-of-00002.safetensors"))
    (root / "model-00002-of-00002.safetensors").unlink()
    monkeypatch.setattr(d, "EDITOR_DIR", root)
    monkeypatch.setattr(d, "EDITOR_ALT_DIRS", ())
    assert d.editor_available() is False


def test_manifest_size_mismatch_blocks_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "editor"
    _fake_weights(root)
    monkeypatch.setattr(d, "EDITOR_DIR", root)
    monkeypatch.setattr(d, "EDITOR_ALT_DIRS", ())
    sizes = {path.name: path.stat().st_size for path in root.iterdir() if path.is_file()}
    d.write_manifest(root, sizes)
    assert d.editor_available() is True

    # Файл обрезали после записи манифеста — модель считается неполной.
    (root / "model-00001-of-00002.safetensors").write_bytes(b"w")
    assert d.editor_available() is False


def test_manifest_roundtrip(tmp_path: Path) -> None:
    assert d.read_manifest(tmp_path) == {}
    d.write_manifest(tmp_path, {"a.bin": 10})
    assert d.read_manifest(tmp_path) == {"a.bin": 10}


def test_downloading_marker_blocks_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Пока идёт скачивание, половина набора не должна грузиться."""
    root = tmp_path / "editor"
    _fake_weights(root)
    monkeypatch.setattr(d, "EDITOR_DIR", root)
    monkeypatch.setattr(d, "EDITOR_ALT_DIRS", ())
    assert d.editor_available() is True

    (root / d.DOWNLOADING_NAME).write_text("in progress", encoding="utf-8")
    assert d.editor_available() is False

    (root / d.DOWNLOADING_NAME).unlink()
    assert d.editor_available() is True


def test_user_mode_choice_survives_turning_ai_off(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Выключение AI не должно стирать выбор «Показывать режимы»."""
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(d, "USER_DIR", tmp_path)
    settings = d.Settings()
    settings.visible_modes = ("raw", "clean", "natural", "polish")
    settings.llm_enabled = False
    d.remember_mode(settings)

    restored = d.Settings()
    d.load_mode_choice(restored)
    assert d.visible_modes(restored) == ("raw", "clean")
    # А после включения AI отмеченные пользователем режимы возвращаются.
    restored.llm_enabled = True
    assert "natural" in d.visible_modes(restored)
    assert "polish" in d.visible_modes(restored)


def test_explicit_no_llm_beats_extended_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """`--profile extended --no-llm` обязан выключить AI, а не включить."""
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(d, "USER_DIR", tmp_path)
    captured = {}

    class StubApp:
        def __init__(self, settings):
            captured["settings"] = settings

            class Root:
                def mainloop(self):
                    return None

            self.root = Root()
            self.actions = queue.Queue()

    class StubIcon:
        def stop(self):
            return None

    class StubListener:
        def stop(self):
            return None

    monkeypatch.setattr(d, "App", StubApp)
    monkeypatch.setattr(d, "start_tray", lambda app: StubIcon())
    monkeypatch.setattr(d, "start_hotkey", lambda app: StubListener())
    code = d.main(["--profile", "extended", "--no-llm"])
    assert code == 0
    assert captured["settings"].llm_enabled is False
    assert d.visible_modes(captured["settings"]) == ("raw", "clean")


def test_corrector_failure_is_not_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Если SAGE не поднялся, приложение всё равно работает в Raw."""
    settings = d.Settings()

    class FakeAsr:
        device_label = "cpu"

        def warmup(self):
            return None

    monkeypatch.setattr(d, "create_asr", lambda settings: FakeAsr())

    def boom(settings):
        raise RuntimeError("нет весов SAGE")

    monkeypatch.setattr(d, "make_corrector", boom)
    engine = d.Engine(settings, queue.Queue())
    engine.load()

    kinds_found = []
    while not engine.events.empty():
        kinds_found.append(engine.events.get_nowait().kind)
    assert "fatal" not in kinds_found
    assert engine.corrector is None
    assert engine._process_text("текст") == "текст"
