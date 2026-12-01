"""Tests for model integrity: checksums, manifest and upgrade migration."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

import dictation as d


def _write_model(root: Path, *, corrupted: bool = False) -> dict[str, Path]:
    root.mkdir(parents=True, exist_ok=True)
    files: dict[str, Path] = {}
    for index, name in enumerate(d.EDITOR_FILES):
        path = root / name
        if name == "model.safetensors.index.json":
            payload = {"weight_map": {"w": "model-00001-of-00002.safetensors"}}
            path.write_text(json.dumps(payload), encoding="utf-8")
        elif name.endswith(".safetensors"):
            path.write_bytes(b"safetensors-" + name.encode())
        else:
            path.write_text(f'{{"file": "{name}", "n": {index}}}', encoding="utf-8")
        files[name] = path
    if corrupted:
        files["config.json"].write_text('{"file": "tampered"}', encoding="utf-8")
    return files


def _trusted_for(files: dict[str, Path]) -> dict[str, dict]:
    trusted: dict[str, dict] = {}
    for name, path in files.items():
        data = path.read_bytes()
        trusted[name] = {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    return trusted


def test_git_blob_hash_of_empty_file() -> None:
    """Известный git-хеш пустого файла: так проверяются мелкие json от HF."""
    assert d._git_blob_sha1(b"") == "e69de29bb2d1d6434b8b29ae775ad8c2e48c5391"


def test_digest_file_matches_git_for_small_files(tmp_path: Path) -> None:
    path = tmp_path / "config.json"
    path.write_bytes(b'{"x": 1}')
    expected = d._git_blob_sha1(path.read_bytes())
    assert d._digest_file(path, "sha1") == expected
    assert d._digest_file(path, "sha256") == hashlib.sha256(path.read_bytes()).hexdigest()


def test_trusted_hashes_parses_the_tree(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "MODEL_CACHE", tmp_path)
    tree = [
        {"path": "model.safetensors", "size": 100, "lfs": {"oid": "a" * 64}},
        {"path": "config.json", "size": 10, "oid": "b" * 40},
        {"path": "no-hash.bin", "size": 5},
        "мусор",
        {"path": "", "size": 1},
    ]
    monkeypatch.setattr(d, "_http_json", lambda url, timeout=20.0: tree)
    hashes = d.trusted_hashes(refresh=True)
    assert hashes["model.safetensors"]["sha256"] == "a" * 64
    assert hashes["config.json"]["sha1"] == "b" * 40
    assert "no-hash.bin" not in hashes
    # Кэш на диске: второй вызов не ходит в сеть.
    def boom(url, timeout=20.0):
        raise AssertionError("сеть не должна вызываться повторно")

    monkeypatch.setattr(d, "_http_json", boom)
    assert d.trusted_hashes()["model.safetensors"]["sha256"] == "a" * 64


def test_trusted_hashes_without_network_is_empty(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "MODEL_CACHE", tmp_path)

    def offline(url, timeout=20.0):
        raise OSError("нет сети")

    monkeypatch.setattr(d, "_http_json", offline)
    assert d.trusted_hashes(refresh=True) == {}


def test_verify_editor_files_accepts_good_files(tmp_path: Path) -> None:
    root = tmp_path / "model"
    files = _write_model(root)
    result = d.verify_editor_files(root, trusted=_trusted_for(files))
    assert result["ok"], result["problems"]
    assert result["verified"] is True
    assert result["checked"] == len(d.EDITOR_FILES)
    meta = d.manifest_meta(root)
    assert meta["verified"] is True
    assert meta["source"] == d.TRUSTED_SOURCE
    assert set(meta["hashes"]) == set(d.EDITOR_FILES)


def test_verify_editor_files_catches_tampering(tmp_path: Path) -> None:
    root = tmp_path / "model"
    files = _write_model(root)
    trusted = _trusted_for(files)
    # Портим уже после снятия хешей: размер может совпасть, содержимое нет.
    files["config.json"].write_text('{"file": "tampered!"}', encoding="utf-8")
    result = d.verify_editor_files(root, trusted=trusted)
    assert not result["ok"]
    assert result["verified"] is False
    assert any("config.json" in problem for problem in result["problems"])


def test_verify_editor_files_without_trusted_hashes_stores_local(tmp_path: Path) -> None:
    root = tmp_path / "model"
    files = _write_model(root)
    result = d.verify_editor_files(root, trusted={})
    assert result["ok"]
    assert result["verified"] is False
    meta = d.manifest_meta(root)
    assert meta["verified"] is False
    assert meta["hashes"], "локальные хеши должны сохраниться"


def _install_as_editor(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "EDITOR_DIR", root)
    monkeypatch.setattr(d, "EDITOR_ALT_DIRS", ())


def test_editor_verification_reports_size_then_trusted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "model"
    files = _write_model(root)
    _install_as_editor(root, monkeypatch)
    d.write_manifest(root, {name: path.stat().st_size for name, path in files.items()})
    assert d.editor_available()
    assert d.editor_verification() == "size"
    d.verify_editor_files(root, trusted=_trusted_for(files))
    assert d.editor_verification() == "trusted"


def test_manifest_size_mismatch_blocks_the_model(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "model"
    files = _write_model(root)
    _install_as_editor(root, monkeypatch)
    d.write_manifest(root, {name: path.stat().st_size for name, path in files.items()})
    assert d.editor_available()
    files["tokenizer.json"].write_text("коротко", encoding="utf-8")
    assert not d.editor_available()


def test_editor_root_does_not_rehash_on_startup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Проверенная модель не должна пересчитывать 4 ГБ при каждом запуске."""
    root = tmp_path / "model"
    files = _write_model(root)
    _install_as_editor(root, monkeypatch)
    d.verify_editor_files(root, trusted=_trusted_for(files))
    monkeypatch.setattr(d, "_digest_file", lambda *args, **kwargs: pytest.fail("хеш пересчитан"))
    assert d.editor_available()
    assert d.editor_verification() == "trusted"


# ---------------------------------------------------------------- миграция


def test_upgrade_does_not_enable_paste(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Файл от 0.1.0: вставка не включается сама и вопрос ещё не задан."""
    path = tmp_path / "settings.json"
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", path)
    monkeypatch.setattr(d, "USER_DIR", tmp_path)
    path.write_text(json.dumps({"input_device": 3, "input_device_name": "Headset"}), encoding="utf-8")
    settings = d.Settings()
    d.load_mode_choice(settings)
    assert settings.paste_mode == "copy"
    assert settings.paste_mode_asked is False


def test_paste_mode_survives_restart(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(d, "USER_DIR", tmp_path)
    settings = d.Settings()
    settings.paste_mode = "paste"
    settings.paste_mode_asked = True
    d.remember_mode(settings)
    restored = d.Settings()
    d.load_mode_choice(restored)
    assert restored.paste_mode == "paste"
    assert restored.paste_mode_asked is True


def test_unknown_paste_mode_falls_back_to_copy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    path = tmp_path / "settings.json"
    monkeypatch.setattr(d, "USER_SETTINGS_FILE", path)
    monkeypatch.setattr(d, "USER_DIR", tmp_path)
    path.write_text(json.dumps({"paste_mode": "teleport"}), encoding="utf-8")
    settings = d.Settings()
    d.load_mode_choice(settings)
    assert settings.paste_mode == "copy"
