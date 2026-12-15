"""Проверки текстовой части: они не грузят модели и идут за секунды.

    python -m pytest tests -q
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import dictation as d  # noqa: E402


@pytest.fixture(scope="module")
def glossary() -> d.TermGlossary:
    return d.TermGlossary(d.TERMS_FILE)


@pytest.mark.parametrize(
    "name, expected",
    [
        ("Microphone (G733 Gaming Headset)", 35),
        ("microphone (g733 gaming headset)", 35),
        # Имя из списка в трее обрезано до 31 символа MME: это тот же микрофон.
        ("Microphone (Logitech G733 Gamin", 14),
        ("Yeti Stereo", None),
        ("", None),
    ],
)
def test_match_device_by_name(name: str, expected: int | None) -> None:
    devices = [(1, "Microsoft Sound Mapper - Input"), (14, "Microphone (Logitech G733 Gamin"),
               (35, "Microphone (G733 Gaming Headset)")]
    assert d.match_device(devices, name) == expected


@pytest.mark.parametrize(
    "source, expected",
    [
        ("настроил докер", "настроил Docker"),
        ("в докере всё работает", "в Docker всё работает"),
        ("запушил в гитхаб", "запушил в GitHub"),
        ("поднял кубернетес", "поднял Kubernetes"),
        ("ошибка про CUNA", "ошибка про CUDA"),
        ("версия Paytorch", "версия PyTorch"),
        ("видит только ЦПУ", "видит только CPU"),
        ("нужен торч с cu128", "нужен torch с cu128"),
        ("сделал пиар в мастер", "сделал pull request в мастер"),
    ],
)
def test_glossary_restores_terms(glossary: d.TermGlossary, source: str, expected: str) -> None:
    assert glossary.apply(source) == expected


@pytest.mark.parametrize(
    "source",
    [
        "я купил торт и пошёл домой",
        "ветер в голове, чайник на столе",
        "докеризация прошла успешно",
    ],
)
def test_glossary_keeps_plain_words(glossary: d.TermGlossary, source: str) -> None:
    assert glossary.apply(source) == source


def test_short_slang_collision_is_deliberate(glossary: d.TermGlossary) -> None:
    """«торч» -> torch оставлено намеренно: в диктовке про код это почти всегда torch."""
    assert glossary.apply("торч с поддержкой cu128") == "torch с поддержкой cu128"


def test_glossary_strips_quotes_around_terms(glossary: d.TermGlossary) -> None:
    assert glossary.apply('запушил в "гитхаб" и всё') == "запушил в GitHub и всё"
    assert glossary.apply("через «докер» наружу") == "через Docker наружу"


def test_tidy_removes_ellipsis_artifacts() -> None:
    assert d._tidy("ну и... вот , так") == "ну и. вот, так"
    assert d._tidy("двойной  пробел") == "двойной пробел"


def test_split_words_respects_limit() -> None:
    text = "один два три четыре пять шесть"
    parts = d._split_words(text, 12)
    assert all(len(part) <= 12 for part in parts)
    assert " ".join(parts) == text


def test_parts_splits_sentences() -> None:
    parts = d._parts("Первое предложение. Второе предложение!", 400)
    assert parts == ["Первое предложение.", "Второе предложение!"]


def test_short_stems_are_ignored(tmp_path: Path) -> None:
    path = tmp_path / "terms.json"
    path.write_text('{"API": ["ап"]}', encoding="utf-8")
    glossary = d.TermGlossary(path)
    assert glossary.map == {}
    assert glossary.apply("ап стену") == "ап стену"


def test_missing_terms_file_is_not_fatal(tmp_path: Path) -> None:
    glossary = d.TermGlossary(tmp_path / "нет.json")
    assert glossary.apply("текст без словаря") == "текст без словаря"


def test_user_terms_override_shipped(tmp_path: Path) -> None:
    shipped = tmp_path / "shipped.json"
    shipped.write_text('{"Docker": ["докер"]}', encoding="utf-8")
    user = tmp_path / "user.json"
    user.write_text('{"Докер": ["докер"]}', encoding="utf-8")
    glossary = d.TermGlossary(shipped, user)
    assert glossary.apply("в докере") == "в Докер"


def test_reload_picks_up_edited_file(tmp_path: Path) -> None:
    import os

    path = tmp_path / "terms.json"
    path.write_text('{"API": ["апи"]}', encoding="utf-8")
    glossary = d.TermGlossary(path)
    assert glossary.apply("через апи") == "через API"

    path.write_text('{"API": ["апи"], "CI": ["сиай"]}', encoding="utf-8")
    os.utime(path, (1, 1))
    assert glossary.reload_if_changed() is True
    assert glossary.apply("и сиай, и апи") == "и CI, и API"
    assert glossary.reload_if_changed() is False


def test_hotkey_does_not_start_a_second_capture_while_finishing() -> None:
    """The previous capture is still flushing its last block."""

    class FakeApp:
        _pasting = False
        state = "finishing"
        calls: list[str] = []

        def start_recording(self) -> None:
            self.calls.append("start")

    app = FakeApp()
    d.App.toggle(app)
    assert app.calls == []

    app.state = "correcting"
    d.App.toggle(app)
    assert app.calls == ["start"]
