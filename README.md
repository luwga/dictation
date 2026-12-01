# Dictation

**English** | [Русский](README.ru.md)

| Русский | English |
|---|---|
| ![Русский](docs/demo.gif) | ![English](docs/demo_en.gif) |

Local-first dictation that lives in the system tray. Press `Ctrl+Alt+D`, speak,
and the text types itself into a small floating window. Press the hotkey again:
the recording stops, SAGE fixes spelling and punctuation, the window retypes the
final text with a highlight pass, and the result lands in your clipboard. Paste
it anywhere.

No cloud, no accounts, no internet after the first model download.

## Languages

| `--lang` | Speech recognition | Correction | Term dictionary |
|---|---|---|---|
| `ru` (default) | GigaAM-v4 rnnt, 238M | SAGE FRED-T5 95M | Russian |
| `en` | GigaAM-v4 rnnt (trained on ru+en) | off | not needed |
| `multi` | Whisper large-v3-turbo, 809M | off | not needed |

The interface follows the dictation language: `--lang en` gives English labels,
`--lang multi` also uses English.

GigaAM was picked for Russian because it is the strongest model at its size on
Russian: WER 5.99 on the model card against 16.01 for Whisper large-v3. It also
handles English well, so English goes through it as well: on a synthesized
sentence about GitHub and Docker it was more accurate and about three times
faster than Whisper.

Whisper covers every other language: 99 languages, 809M parameters, 1.5 GB, runs
on the GPU through CTranslate2. Whisper is not a streaming model, so speech is
cut at pauses and text appears in chunks, not letter by letter.

## Install

Requirements: Windows 10/11, an NVIDIA GPU supported by CUDA 12.8 (RTX 20xx and
newer; tested on RTX 5060 Ti), about 4 GB of free VRAM.

### Windows installer

Download [DictationSetup-0.1.0.exe](https://github.com/luwga/dictation/releases/latest)
and run it. The app is installed into `%LOCALAPPDATA%\Dictation`; the installer
downloads Python 3.13, PyTorch for CUDA 12.8 and the models (about 4 GB, ten to
twenty minutes depending on the connection), then adds a Start Menu shortcut.
No admin rights and no Python knowledge needed.

### From source

Requirements: Python 3.13 (the script installs it via `uv`).

```powershell
powershell -ExecutionPolicy Bypass -File .\setup_env.ps1
```

The script creates `.venv`, installs PyTorch for CUDA 12.8, the dependencies and
the `gigaam` package, then downloads the weights (around 850 MB) and warms the
models up. `-SkipModels` skips the download.

To rebuild the installer: `powershell -ExecutionPolicy Bypass -File tools\build_installer.ps1`.

## Usage

```powershell
.\.venv\Scripts\python.exe dictation.py                # Russian
.\.venv\Scripts\python.exe dictation.py --lang en      # English
.\.venv\Scripts\python.exe dictation.py --lang multi   # other languages, Whisper
```

The window does not appear: the app goes to the tray and waits for `Ctrl+Alt+D`.

| Key | Action |
|---|---|
| `Ctrl+Alt+D` | show the window and start listening |
| `Ctrl+Alt+D` | stop, correct, retype, copy |
| `Esc` | hide the window (while recording: stop and keep the text) |
| drag | move the window by its header or the padding around the text |

Autostart at login: create a shortcut to `pythonw.exe dictation.py` in
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup`. Use `pythonw.exe`
so no console window appears.

Test without a microphone: `--demo samples\example.wav` replays a file through
the same pipeline, including the animation and the clipboard copy.

## How the text appears

While you speak, the window types the streaming result, speeding up when
recognition runs ahead. The last phrase is shown dimmed: it may still change.

After you stop:

1. a warm band sweeps over the typed text while the correction runs;
2. the window clears and retypes the final text, each new word flashing green;
3. the result goes to the clipboard and the header turns green with
   "Done, text is in the clipboard".

Starting a new dictation during the animation cancels it instantly.

## Term dictionary

Speech recognition hears `GitHub` as `гитхаб`, so a dictionary restores Latin
spelling. There are two files: [terms.json](terms.json) shipped with the app and
a personal `%APPDATA%\Dictation\terms.json` that overrides it and survives
updates. The tray menu has a "Terms dictionary" item that opens the personal one.

```json
"Kubernetes": ["кубернетес", "кубернетис", "кубер"]
```

Stems shorter than three letters are ignored. The file is re-read on the fly,
no restart needed. For `--lang en` and `--lang multi` the dictionary is skipped.

## Benchmarks

Measured on the same machine: RTX 5060 Ti 16 GB, Ryzen 5 7500F,
`torch 2.11.0+cu128`, with background apps running.

| What | Value |
|---|---|
| Russian, clean reading | WER 3.23% (official GigaAM sample, 71 s, 124 words) |
| Russian, live speech | WER 12.59% raw, 8.15% after correction (111 s, 135 words) |
| ASR speed | 71 s of audio in 10.4 s (RTF 0.146) |
| First text on screen | after 0.8 s of speech |
| Corrector | 220–300 ms per phrase |
| Models in VRAM | under 1 GB for Russian, plus 1.5 GB when Whisper is used |

Streaming context was chosen by measurement, not by feel: 640 ms gives WER
3.23% against 4.03% at 160 ms and halved the GPU load. Full-context decoding
gave the same 3.23%, so a second pass is not worth it.

On live speech the same modes scored: 160 ms 14.07%, 640 ms 12.59%, VAD
longform 13.33%, CTC 14.07%, GigaAM-v3-e2e 17.04%.

## Limitations

- Terms must first be heard correctly. The dictionary fixes spelling, not a
  word recognition never heard.
- SAGE corrects, it does not rewrite: "ну это самое" stays, punctuation and
  case get fixed. It occasionally swaps a word for a synonym.
- On fast conversational speech some words are still misheard: 8% WER is not
  "perfect".
- `--lang multi` produces text in chunks after pauses, not while typing.
- Windows only. Linux and macOS are not tested.
- Code comments are in Russian; the author is Russian-speaking.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q
```

21 tests over the term dictionary, text cleanup and splitting. They need no GPU
and run in a fraction of a second.

## License

MIT for the code, see [LICENSE](LICENSE). Models: GigaAM-v4 and SAGE FRED-T5 are
MIT too, Whisper is MIT, so local and commercial use is fine.

## Roadmap

- Installer or a ready `.exe`, so nobody needs Python.
- Microphone picker in the tray.
- Editing the final text right in the window before copying.
