# Dictation v0.3.0

A calmer, more distinctive Dictation — and a more careful one at the edges.

![Dictation 0.3.0](https://raw.githubusercontent.com/luwga/dictation/main/docs/social-preview.png)

## The new look

This release replaces the warm copper dashboard with a **proof-sheet** visual language: porcelain or carbon paper, near-black ink, one cobalt accent, serif display titles and mono metadata. The pilcrow tile is now the mark of the app, the tray icon and the installer.

The floating window is easier to read and quieter at rest: a larger transcript, a short mode label, a keycap for the shortcut, and a rebuilt waveform that fades at the edges instead of looking like static.

![Dictation in action](https://raw.githubusercontent.com/luwga/dictation/main/docs/demo_en.gif)

| Light | Dark |
|---|---|
| ![Main window, light](https://raw.githubusercontent.com/luwga/dictation/main/docs/en.png) | ![Main window, dark](https://raw.githubusercontent.com/luwga/dictation/main/docs/main-dark.png) |

Settings have a clearer rail, an editorial header, larger type and a visible “changes are saved as you go” note. The first-run wizard numbers its steps, uses the same typography and pins its Back / Skip / Next row so a long step cannot push the buttons out of the window.

![Settings in the dark theme](https://raw.githubusercontent.com/luwga/dictation/main/docs/settings.png)

## Fixes that matter

- **No overlapping capture at the finish line.** A second hotkey press while the previous capture was still finishing could start a second capture on the same ASR state and drop the first dictation. That press is now ignored until processing begins.
- **The clipboard report is honest.** If an old clipboard format could not be restored, or the restore failed, the app now says so in the footer instead of claiming the clipboard was untouched. A late successful restore is recorded correctly.
- **Settings survive interruption.** They are written to a temporary file and atomically replaced, so a power cut or crash cannot leave half a JSON file for the next launch.
- **No clipped hints or colliding headings.** The idle hint keeps its final line at the new type scale; long notices use the full header width.

## What did not change

Recognition and editing are the same measured stack as 0.2.0: GigaAM-v4 for streaming Russian and English, SAGE for punctuation and recognition errors, optional Qwen3-1.7B editing, local processing with no telemetry. No new model download is needed when upgrading.

## Install or upgrade

Download `DictationSetup-0.3.0.exe` from the assets below and run it. Existing settings, personal dictionary and downloaded models are kept.

- Windows 10 or 11, an NVIDIA GPU supported by CUDA 12.8, about 4 GB of free VRAM for the basic profile (about 5 GB for the extended profile), and a microphone.
- The first install takes 10–20 minutes and downloads several gigabytes of dependencies and models.
- As before, the installer is not code-signed, so Windows SmartScreen may show a warning.

## Verified in this pass

- 199 unit tests pass.
- 69 live Tk UI checks pass.
- All 386 translation keys match in Russian and English.
- Every main-window state, all eight settings pages, all seven wizard steps and both themes were rendered and inspected.
- The recognition stack was not re-benchmarked and the app was not re-tested with a live microphone or GPU during this UI pass. Windows 10 and 8/12 GB GPUs remain untested.

## Release asset

- File: `DictationSetup-0.3.0.exe`
- Size: 12,360,082 bytes
- SHA256: `3863dd648cc76f640c300deb9f8c136cbcc3dcd63bac747236b6f906969ad1db`

Verify on Windows:

```powershell
Get-FileHash .\DictationSetup-0.3.0.exe -Algorithm SHA256
```

## По-русски

«Диктовка» 0.3.0 — это спокойный «типографский» интерфейс вместо тёплого оранжевого дашборда: фарфор и графит, один кобальтовый акцент, засечки в заголовках и знак параграфа как эмблема. Исправлены гонка при повторном нажатии во время `finishing`, нечестное сообщение о буфере обмена и неатомарная запись настроек. Распознавание и модели не менялись, повторная загрузка весов при обновлении не нужна.

Подробности и скриншоты — в [русском README](https://github.com/luwga/dictation/blob/main/README.ru.md) и [CHANGELOG](https://github.com/luwga/dictation/blob/main/CHANGELOG.md).

---

**Read more:** [README](https://github.com/luwga/dictation/blob/main/README.md) | [По-русски](https://github.com/luwga/dictation/blob/main/README.ru.md) | [Changelog](https://github.com/luwga/dictation/blob/main/CHANGELOG.md)
