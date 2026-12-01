"""Tests for automatic paste: the safety rules and the clipboard snapshot.

The rules are pure functions, so they are tested exhaustively. The clipboard
part touches the real Windows clipboard: it is the only way to know that a
snapshot really comes back, and the test restores whatever it found.
"""

from __future__ import annotations

import pytest

import winpaste as wp


def target(hwnd: int = 100, pid: int = 10, title: str = "Telegram", process: str = "telegram.exe") -> wp.PasteTarget:
    return wp.PasteTarget(hwnd=hwnd, pid=pid, title=title, process=process)


OWN_PID = 999


# ---------------------------------------------------------------- решение


def test_copy_mode_never_pastes() -> None:
    decision = wp.decide_paste(mode="copy", target=target(), foreground=target(), own_pid=OWN_PID, alive=True)
    assert not decision.should_paste
    assert decision.reason == "mode_copy"


def test_no_target_means_copy() -> None:
    decision = wp.decide_paste(mode="paste", target=None, foreground=target(), own_pid=OWN_PID, alive=True)
    assert decision.reason == "no_target"


def test_own_window_is_never_a_target() -> None:
    own = target(pid=OWN_PID)
    decision = wp.decide_paste(mode="paste", target=own, foreground=own, own_pid=OWN_PID, alive=True)
    assert not decision.should_paste
    assert decision.reason == "own_target"


def test_closed_window_means_copy() -> None:
    decision = wp.decide_paste(mode="paste", target=target(), foreground=target(), own_pid=OWN_PID, alive=False)
    assert decision.reason == "closed"


def test_closed_window_wins_over_switched() -> None:
    other = target(hwnd=200, pid=20)
    decision = wp.decide_paste(mode="paste", target=target(), foreground=other, own_pid=OWN_PID, alive=False)
    assert decision.reason == "closed"


def test_unknown_foreground_means_copy() -> None:
    decision = wp.decide_paste(mode="paste", target=target(), foreground=None, own_pid=OWN_PID, alive=True)
    assert decision.reason == "no_foreground"


def test_target_in_front_pastes() -> None:
    same = target()
    decision = wp.decide_paste(mode="paste", target=same, foreground=same, own_pid=OWN_PID, alive=True)
    assert decision.should_paste
    assert decision.reason == "target_in_front"


def test_dictation_in_front_pastes() -> None:
    """Наше окно поверх — нормальный случай: фокус можно вернуть."""
    ours = target(hwnd=300, pid=OWN_PID, title="Dictation")
    decision = wp.decide_paste(mode="paste", target=target(), foreground=ours, own_pid=OWN_PID, alive=True)
    assert decision.should_paste
    assert decision.reason == "dictation_in_front"


def test_switched_application_means_copy() -> None:
    other = target(hwnd=400, pid=40, title="Word")
    decision = wp.decide_paste(mode="paste", target=target(), foreground=other, own_pid=OWN_PID, alive=True)
    assert not decision.should_paste
    assert decision.reason == "switched"


def test_same_process_different_window_is_not_a_match() -> None:
    """Другой диалог того же приложения — это другое окно, вставлять нельзя."""
    other_window = target(hwnd=101, pid=10)
    decision = wp.decide_paste(
        mode="paste", target=target(), foreground=other_window, own_pid=OWN_PID, alive=True
    )
    assert not decision.should_paste
    assert decision.reason == "switched"


def test_display_name_is_short_and_readable() -> None:
    long_title = "Очень длинное название окна, которое не поместится в подвал " * 2
    assert len(wp.PasteTarget(1, 2, long_title, "app.exe").display_name()) <= 48
    assert wp.PasteTarget(1, 2, "", "telegram.exe").display_name() == "telegram.exe"
    assert wp.PasteTarget(1, 2, "", "").display_name() == "приложение"


def test_outcome_message_key() -> None:
    assert wp.PasteOutcome(True).message_key() == "pasted"
    assert wp.PasteOutcome(False, "closed").message_key() == "paste_closed"
    assert wp.PasteOutcome(False).message_key() == "paste_failed"


# ---------------------------------------------------------------- буфер обмена

windows_only = pytest.mark.skipif(not wp.AVAILABLE, reason="Windows only")


@windows_only
def test_clipboard_text_roundtrip() -> None:
    saved = wp.snapshot_clipboard()
    assert saved is not None, "буфер обмена недоступен"
    try:
        text = "Проверка буфера: кириллица, English, 100%.\nВторая строка."
        assert wp.set_clipboard_text(text)
        assert wp.clipboard_text() == text
    finally:
        wp.restore_clipboard(saved)


@windows_only
def test_snapshot_restores_text_after_overwrite() -> None:
    saved = wp.snapshot_clipboard()
    assert saved is not None
    try:
        original = "исходный текст пользователя ✓"
        assert wp.set_clipboard_text(original)
        snapshot = wp.snapshot_clipboard()
        assert snapshot is not None and snapshot.has_data
        assert wp.set_clipboard_text("временный текст для вставки")
        assert wp.clipboard_text() == "временный текст для вставки"
        assert wp.restore_clipboard(snapshot)
        assert wp.clipboard_text() == original
    finally:
        wp.restore_clipboard(saved)


@windows_only
def test_snapshot_keeps_extra_formats() -> None:
    """Не только текст: произвольный формат тоже должен вернуться."""
    saved = wp.snapshot_clipboard()
    assert saved is not None
    html_format = wp.USER32.RegisterClipboardFormatW("HTML Format")
    try:
        payload = "<b>проверка</b>".encode("utf-8")
        assert wp._set_clipboard_formats([(html_format, payload)], "проверка")
        snapshot = wp.snapshot_clipboard()
        assert snapshot is not None
        formats = dict(snapshot.formats)
        assert html_format in formats, "HTML-формат не попал в снимок"
        assert formats[html_format] == payload
        assert wp.set_clipboard_text("чужой текст")
        assert wp.restore_clipboard(snapshot)
        assert wp.clipboard_text() == "проверка"
        check = wp.snapshot_clipboard()
        assert check is not None and html_format in dict(check.formats)
    finally:
        wp.restore_clipboard(saved)


@windows_only
def test_snapshot_skips_gdi_formats() -> None:
    """Растровые форматы не восстановить: они должны попасть в skipped, не молча."""
    saved = wp.snapshot_clipboard()
    if saved is None:
        pytest.skip("буфер недоступен")
    try:
        assert wp._set_clipboard_formats([(wp.CF_BITMAP, b"\x00" * 16)], "текст с картинкой")
        snapshot = wp.snapshot_clipboard()
        assert snapshot is not None
        assert wp.CF_BITMAP in snapshot.skipped
    finally:
        wp.restore_clipboard(saved)


@windows_only
def test_paste_into_missing_window_is_refused() -> None:
    missing = target(hwnd=1, pid=1)
    outcome = wp.paste_text(missing, "текст")
    assert not outcome.ok
    assert outcome.reason == "closed"


@windows_only
def test_empty_text_is_not_pasted() -> None:
    outcome = wp.paste_text(target(), "   ")
    # Пробелы не пусты, но hwnd не существует: проверяем именно пустую строку.
    outcome_empty = wp.paste_text(target(), "")
    assert not outcome_empty.ok
    assert outcome_empty.reason == "empty"
    assert not outcome.ok  # окна 100 не существует


def test_send_keys_without_windows_is_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(wp, "USER32", None)
    assert wp.send_ctrl_v() is False
    assert wp.focus_window(1) is False
    assert wp.is_alive(target()) is False
