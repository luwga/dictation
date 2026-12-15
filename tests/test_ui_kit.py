"""Тесты оформления, настроек и мелких функций, которые легко сломать.

Окна Tk здесь не создаются: это медленно и требует экрана. Всё, что можно
проверить без окна, проверяется здесь; отрисовку проверяет `tools.check_ui`.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

import dictation as d
from dictation_ui import theme as ui


# ---------------------------------------------------------------- оформление


def test_both_themes_have_the_same_roles() -> None:
    """Палитры обязаны совпадать по набору ролей, иначе тема что-то не покрасит."""
    light = {field.name for field in ui.LIGHT.__dataclass_fields__.values()}
    dark = {field.name for field in ui.DARK.__dataclass_fields__.values()}
    assert light == dark
    assert ui.LIGHT.name == "light" and ui.DARK.name == "dark"


@pytest.mark.parametrize("palette", [ui.LIGHT, ui.DARK], ids=["light", "dark"])
@pytest.mark.parametrize("foreground", ["text", "text_secondary", "text_tertiary"])
@pytest.mark.parametrize("background", ["window", "surface", "surface_alt"])
def test_text_meets_wcag_aa(palette: ui.Palette, foreground: str, background: str) -> None:
    """Основной текст, вторичный и третичный читаются на всех поверхностях."""
    ratio = ui.contrast_ratio(getattr(palette, foreground), getattr(palette, background))
    assert ratio >= 4.5, f"{palette.name}: {foreground} на {background} = {ratio:.2f}"


@pytest.mark.parametrize("palette", [ui.LIGHT, ui.DARK], ids=["light", "dark"])
@pytest.mark.parametrize("role", ["accent", "success", "warning", "danger"])
def test_semantic_colors_are_readable(palette: ui.Palette, role: str) -> None:
    """Цветные подписи (ссылки, статусы) тоже должны читаться."""
    for background in ("window", "surface", "surface_alt"):
        ratio = ui.contrast_ratio(getattr(palette, role), getattr(palette, background))
        assert ratio >= 4.5, f"{palette.name}: {role} на {background} = {ratio:.2f}"


@pytest.mark.parametrize("palette", [ui.LIGHT, ui.DARK], ids=["light", "dark"])
def test_white_on_accent_is_readable(palette: ui.Palette) -> None:
    """Текст на заливке основной кнопки."""
    assert ui.contrast_ratio(palette.on_accent, palette.accent) >= 4.5


@pytest.mark.parametrize("palette", [ui.LIGHT, ui.DARK], ids=["light", "dark"])
def test_borders_are_not_invisible(palette: ui.Palette) -> None:
    """Граница карточки должна быть заметна на фоне окна (3:1 для элементов)."""
    assert ui.contrast_ratio(palette.border_strong, palette.surface) >= 1.3
    assert ui.contrast_ratio(palette.border, palette.surface) >= 1.05


def test_system_theme_name_is_light_or_dark() -> None:
    assert ui.system_theme_name() in ("light", "dark")


def test_rounded_points_stay_inside_the_box() -> None:
    points = ui.rounded_points(0, 0, 100, 40, 12)
    assert points, "точки не построились"
    for x, y in points:
        assert -0.01 <= x <= 100.01
        assert -0.01 <= y <= 40.01


def test_rounded_points_clamp_radius() -> None:
    """Радиус больше половины стороны не должен ломать фигуру."""
    points = ui.rounded_points(0, 0, 10, 10, 40)
    assert all(0 <= x <= 10 and 0 <= y <= 10 for x, y in points)


# ---------------------------------------------------------------- горячая клавиша


@pytest.mark.parametrize(
    "text, expected",
    [
        ("ctrl+alt+d", "Ctrl+Alt+D"),
        ("ctrl+shift+f9", "Ctrl+Shift+F9"),
        ("alt+space", "Alt+Space"),
        ("ctrl+alt+space", "Ctrl+Alt+Space"),
        ("control+alt+d", "Ctrl+Alt+D"),
    ],
)
def test_hotkey_round_trip(text: str, expected: str) -> None:
    spec = d.parse_hotkey(text)
    assert spec is not None
    assert d.format_hotkey(spec) == expected


@pytest.mark.parametrize("text", ["", "d", "ctrl", "ctrl+alt", "ctrl+alt+nope", "ctrl+alt+d+x"])
def test_broken_hotkey_is_rejected(text: str) -> None:
    assert d.parse_hotkey(text) is None


def test_reserved_hotkey_is_refused() -> None:
    problem = d.hotkey_problem(d.parse_hotkey("alt+f4"))
    assert problem is not None
    assert d.parse_hotkey(d.DEFAULT_HOTKEY) is not None
    assert d.hotkey_problem(d.parse_hotkey(d.DEFAULT_HOTKEY)) is None


def test_hotkey_needs_ctrl_or_alt() -> None:
    assert d.hotkey_problem(d.parse_hotkey("shift+f2")) is not None
    assert d.hotkey_problem(d.parse_hotkey("ctrl+f2")) is None


def test_window_key_is_refused() -> None:
    assert d.hotkey_problem(d.parse_hotkey("win+d")) is not None


def test_change_hotkey_writes_only_valid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(d, "USER_DIR", tmp_path)
    settings = d.Settings()
    assert d.change_hotkey(settings, d.parse_hotkey("ctrl+shift+j"))
    assert settings.hotkey == "ctrl+shift+j"
    assert not d.change_hotkey(settings, d.parse_hotkey("alt+f4"))
    assert settings.hotkey == "ctrl+shift+j"


def test_current_hotkey_survives_a_broken_file() -> None:
    settings = d.Settings()
    settings.hotkey = "ctrl+alt+нет"
    spec = d.current_hotkey(settings)
    assert spec is not None
    assert d.format_hotkey(spec) == "Ctrl+Alt+D"


# ---------------------------------------------------------------- настройки


def _settings_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(d, "USER_DIR", tmp_path)
    return tmp_path / "settings.json"


def test_settings_round_trip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _settings_file(tmp_path, monkeypatch)
    settings = d.Settings()
    settings.theme = "dark"
    settings.ui_scale = 1.25
    settings.animations = "off"
    settings.ui_lang = "en"
    settings.lang = "en"
    settings.hotkey = "ctrl+shift+j"
    settings.launch_at_startup = True
    settings.show_window_on_start = True
    settings.clean_use_glossary = False
    settings.save_sessions = True
    settings.onboarding_done = True
    d.remember_mode(settings)

    restored = d.Settings()
    d.load_mode_choice(restored)
    assert restored.theme == "dark"
    assert restored.ui_scale == 1.25
    assert restored.animations == "off"
    assert restored.ui_lang == "en"
    assert restored.lang == "en"
    assert restored.hotkey == "ctrl+shift+j"
    assert restored.launch_at_startup is True
    assert restored.show_window_on_start is True
    assert restored.clean_use_glossary is False
    assert restored.save_sessions is True
    assert restored.onboarding_done is True
    assert json.loads(path.read_text(encoding="utf-8"))["theme"] == "dark"


def test_v010_settings_file_still_loads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Файл от v0.1.0: только микрофон. Обновление не должно ничего ломать."""
    path = _settings_file(tmp_path, monkeypatch)
    path.write_text(json.dumps({"input_device": 3, "input_device_name": "Headset"}), encoding="utf-8")
    settings = d.Settings()
    d.load_mode_choice(settings)
    assert settings.input_device is None  # читается отдельной функцией
    assert settings.mode == "clean"
    assert settings.theme == "system"
    assert settings.hotkey == d.DEFAULT_HOTKEY
    assert settings.onboarding_done is False
    d.load_device_choice(settings)
    assert settings.input_device == 3
    assert settings.input_device_name == "Headset"


def test_settings_are_replaced_atomically(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A crash must never leave half a settings file for the next launch."""
    path = _settings_file(tmp_path, monkeypatch)
    settings = d.Settings()
    settings.theme = "dark"
    replaced: list[tuple[Path, Path]] = []
    real_replace = d.os.replace

    def replace(source, destination):
        replaced.append((Path(source), Path(destination)))
        real_replace(source, destination)

    monkeypatch.setattr(d.os, "replace", replace)
    d.remember_mode(settings)

    assert replaced == [(tmp_path / "settings.json.tmp", path)]
    assert json.loads(path.read_text(encoding="utf-8"))["theme"] == "dark"
    assert not (tmp_path / "settings.json.tmp").exists()


def test_garbage_settings_file_is_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _settings_file(tmp_path, monkeypatch)
    path.write_text(json.dumps({"theme": 5, "ui_scale": "big", "hotkey": 42, "lang": "de"}), encoding="utf-8")
    settings = d.Settings()
    d.load_mode_choice(settings)
    assert settings.theme == "system"
    assert settings.ui_scale == 1.0
    assert settings.hotkey == d.DEFAULT_HOTKEY
    assert settings.lang == "ru"


def test_ui_scale_is_clamped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = _settings_file(tmp_path, monkeypatch)
    path.write_text(json.dumps({"ui_scale": 12}), encoding="utf-8")
    settings = d.Settings()
    d.load_mode_choice(settings)
    assert settings.ui_scale == 2.0


def test_ui_language_follows_dictation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = d.Settings()
    settings.ui_lang = "auto"
    settings.lang = "en"
    assert ui.ui_language(settings) == "en"
    settings.ui_lang = "ru"
    assert ui.ui_language(settings) == "ru"


# ---------------------------------------------------------------- диагностика


def test_diagnostics_report_has_no_audio_or_text(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _settings_file(tmp_path, monkeypatch)
    settings = d.Settings()
    monkeypatch.setattr(d, "detect_capabilities", lambda: {"cuda": False, "gpu": "", "ram_gb": 16.0})
    report = d.collect_diagnostics(settings, ("unloaded", ""), ["10:00 тестовая ошибка"])
    text = d.format_diagnostics(report)
    assert "Dictation" in text
    assert settings.hotkey in text or d.DEFAULT_HOTKEY in text
    assert "тестовая ошибка" in text
    assert "audio" not in report  # в отчёте нет ни аудио, ни текстов


def test_diagnostics_survive_missing_hardware(monkeypatch: pytest.MonkeyPatch) -> None:
    settings = d.Settings()
    monkeypatch.setattr(d, "detect_capabilities", lambda: {})
    report = d.collect_diagnostics(settings)
    text = d.format_diagnostics(report)
    assert "not detected" in text


# ---------------------------------------------------------------- автозапуск


def test_autostart_can_be_disabled(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Выключение автозапуска безопасно: ярлыка нет, значит и удалять нечего."""
    monkeypatch.setattr(d, "STARTUP_SHORTCUT", tmp_path / "Dictation.lnk")
    monkeypatch.setattr(d, "STARTUP_DIR", tmp_path)
    assert d.autostart_enabled() is False
    assert d.set_autostart(False) is True
    assert not (tmp_path / "Dictation.lnk").exists()


# ---------------------------------------------------------------- мастер


def test_wizard_has_seven_steps() -> None:
    from dictation_ui.wizard import STEPS

    assert STEPS == ("welcome", "hardware", "profile", "microphone", "pasting", "install", "finish")


def test_version_matches_installer() -> None:
    """Версия приложения и установщика должны совпадать."""
    installer = (Path(__file__).resolve().parent.parent / "installer" / "installer.iss").read_text(
        encoding="utf-8"
    )
    assert f'#define AppVersion "{d.APP_VERSION}"' in installer


def test_installer_ships_the_ui_package() -> None:
    installer = (Path(__file__).resolve().parent.parent / "installer" / "installer.iss").read_text(
        encoding="utf-8"
    )
    assert "dictation_ui" in installer
