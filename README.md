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

The finished text can appear **right where you were typing**: Telegram, a
browser, Word, Notepad. Dictation remembers the window you started in, gives
focus back to it, pastes with Ctrl+V and restores your clipboard. Or it only
copies, if you prefer: the choice is yours, and the setup wizard asks once.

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
newer; tested on RTX 5060 Ti 16 GB only), about 4 GB of free VRAM. Cards with
8 GB and 12 GB were not tested; see docs/TESTING-3060TI.md.

### Windows installer

Download [DictationSetup-0.2.0.exe](https://github.com/luwga/dictation/releases/latest)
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

## Automatic paste

![Pasting settings](docs/settings-paste.png)

This is the scenario the app is built around: open Telegram, Word, a browser or
Notepad, put the cursor in the input field, press `Ctrl+Alt+D`, dictate, press
the shortcut again. The text is recognised, processed and inserted into that
same field. The Dictation window stays visible for the result but does not take
focus away from your application.

How it stays safe:

- **The target is remembered when the shortcut is pressed**, before the
  Dictation window appears. The app never pastes into its own window.
- **Focus is checked again before pasting.** If you deliberately switched to
  another application while it was processing, the paste is cancelled and the
  text is copied instead. If the original window was closed, the same happens,
  with a plain explanation in the footer.
- **Your clipboard is saved and restored.** The text is put on the clipboard
  for the keystroke and the previous contents are put back right after. Every
  format that lives in movable global memory survives, including Unicode text,
  HTML, RTF, PNG and file lists. Bitmaps and metafiles owned by GDI cannot be
  copied out of another process; that limit is reported rather than hidden.
- **Elevation is respected.** Windows blocks simulated input into an
  administrator process from a normal one, so the app copies instead and says
  why.
- **Nothing happens silently.** The footer says either "Pasted into
  <application>", "Text is in the clipboard" with the reason, or what went
  wrong. The copy button stays available in every state.

Choose the behaviour in **Settings → Pasting** or during setup. The page also
has a **Check pasting** button: it opens a test field and pastes into it with
the real clipboard and real keystrokes, so a broken mechanism is visible before
the first dictation.

Limits worth knowing: clipboard managers will record the temporary text; a
pasting into an elevated window is refused by Windows; a combination of
keystrokes is what every application sees, so an application that filters
`Ctrl+V` (some terminals) needs "only copy" mode.

## Processing modes

Every dictation goes through one of five modes. The default is **Clean** — the
behaviour the app has always had.

| Mode | Engine | What it does |
|---|---|---|
| **Raw** | none | the recognition result as it came out, whatever punctuation and case GigaAM produced |
| **Clean** | SAGE-95M + `terms.json` | punctuation, capitalisation, obvious recognition errors; wording is kept |
| **Natural** | Qwen3-1.7B | spoken speech becomes written text: filler words and repeats go away |
| **Polish** | Qwen3-1.7B | tidier structure and wording, same meaning |
| **Developer** | Qwen3-1.7B | technology names in Latin script, commands, paths and code preserved |

Switch in the tray (**Mode**) or with `--mode natural`. The choice is
remembered in `%APPDATA%\Dictation\settings.json`, and the current mode is shown
in the window header. Raw and Clean never load the AI model at all.

Three configuration profiles keep the app usable on any machine:

| Profile | What you get | Who it is for |
|---|---|---|
| **Basic** | GigaAM + Raw + Clean (SAGE) | no NVIDIA GPU, little memory, or no wish to spend it on AI |
| **Extended** | the above + Qwen3-1.7B, Natural, Polish, Developer | a machine with ~6 GB of free VRAM |
| **Custom** | whatever you switch on yourself | your call |

On the first run the app looks at free VRAM and RAM and picks a profile — it
never ties this to the video card's name and never forbids anything. If memory
is tight you get a warning instead of a refusal: the profile is still offered,
with the numbers shown. Change it any time in **Settings → AI and processing**
(`--profile basic` also works).

## First run

On a fresh install the app opens a setup wizard instead of the settings panel.
It checks the machine (GPU, free VRAM, RAM, disk, CUDA, microphones), asks where the finished text should go, recommends
a configuration, lets you test the microphone, and only then offers the optional
editing model. Nothing is downloaded without your click, and every step except
the configuration choice can be skipped.

![Setup wizard](docs/wizard.png)

The wizard can be run again from **Settings → General → Run the setup wizard**.
Choices live in `%APPDATA%\Dictation\settings.json`; a settings file from an
older version is read as it is, with new options taking their defaults.

## Settings

Tray → **Settings…** opens one window with a section per concern:

![Settings](docs/settings.png)

| Section | What it holds |
|---|---|
| General | start with Windows, show the window on start, keep dictation history, default mode, interface language, dictation language, setup wizard |
| Microphone | recording device, a 1.5 second recording test with a level meter, what happens when no microphone is present |
| AI and models | AI editing on/off, Qwen status and size, download / load / unload / cancel, configuration (basic, extended, custom), unload after idle |
| Modes | which modes appear, the personal dictionary switch, the SAGE corrector switch, what each mode does |
| Pasting | paste into the active window or only copy, how the target and clipboard are handled, a paste check |
| Shortcuts | the global key combination, conflict checks, reset to default |
| Appearance | light / dark / follow Windows, interface scale, animations |
| Advanced | diagnostics report (save or copy), log folder, version and links, reset, delete the model |

Everything applies immediately: there is no OK button to forget. The app stays
fully usable without the editing model: Raw and Clean never touch it.

Everything is stored in `%APPDATA%\Dictation\settings.json`. The same switches
exist on the command line: `--mode`, `--no-llm`, `--profile`,
`--download-editor`, `--editor-status`, `--setup`.

### Appearance and scale

The window follows Windows by default and also has a pinned light and dark
theme. The interface scale multiplies the system DPI (90% to 150%), so the app
stays readable on a 4K laptop and usable on a small screen. Animations follow
the Windows "show animations" switch unless you pin them on or off.

### Shortcuts and conflicts

`Ctrl+Alt+D` is the default. The shortcut field captures the next combination
you press and refuses the ones that cannot work: anything with the Windows key,
combinations Windows reserves (`Ctrl+Alt+Delete`, `Alt+F4`, `Alt+Tab`,
`Alt+Space`, `Ctrl+Esc`, `Ctrl+Shift+Esc`), and anything without Ctrl or Alt,
because a bare Shift+key would interfere with typing. A combination claimed by
another application cannot be detected from inside the app: if the keys do
nothing, pick another.

### Diagnostics

**Settings → Advanced → Save the report** writes a text file with the app
version, Python, GPU, VRAM, RAM, free disk, model state, the settings that
affect behaviour, and the last errors. It contains no audio and no dictated
text. **Open the logs** shows `%APPDATA%\Dictation\logs`, where the log rotates
at 1 MB.

### The editing model

Natural, Polish and Developer need Qwen3-1.7B, 3.8 GB on disk. **Nothing is
downloaded automatically and nothing large happens without your click**:

```powershell
.\.venv\Scripts\python.exe dictation.py --download-editor   # 3.8 GB, from the ModelScope mirror
.\.venv\Scripts\python.exe dictation.py --editor-status     # installed or not, size, device
```

or **Settings → Qwen3-1.7B model → Download**. The download resumes after a
dropped connection (64 MB chunks) and is verified by size and by a manifest:
a half-downloaded file is never treated as a working model. After the download the files are checked against the upstream checksums (SHA256 for the weights, git SHA1 for the small files) and the result is stored, so 3.8 GB are not re-hashed on every start; Settings shows whether the model is verified.

Until the weights are there, these three modes are hidden and the app says the
model is not downloaded. If you pick one anyway, the header tells you what is
missing — it never downloads anything by itself.

The model loads on first use (about 15 s), one request at a time, and is
unloaded automatically after the idle period you choose, or from the tray.
Off means off: `--no-llm`, the checkbox, or picking Basic.

### If memory runs out

If the model does not fit (CUDA out of memory), the app does not crash: it
unloads the model, keeps the recognised text, falls back to SAGE and says so in
the header, suggesting Raw or Clean. The same fallback happens on any load or
generation failure. Repeating a dictation will not retry the load in a loop —
only an explicit **Load now** tries again.

The peak measured here is 4.9 GB of VRAM for the whole process (recognition +
SAGE + model), so a 16 GB card has plenty of room. **An 8 GB card has not been
tested**: the fallback path exists and is covered by tests, but it is not the
same as running it on real hardware. If you are on 8 GB, expect the model to
fit tightly or not at all, and use Basic or Raw when in doubt — the header will
tell you what happened.

### Measured on RTX 5060 Ti 16 GB, Ryzen 5 7500F

70 test phrases per mode, the same ones used for the model comparison:

| Mode | Average | p95 | VRAM peak | RAM peak | chrF | Text unchanged |
|---|---|---|---|---|---|---|
| Raw | 0.00 s | 0.00 s | 1.5 GB | 0.7 GB | 0.860 | — |
| Clean | 0.67 s | 1.29 s | 1.5 GB | 1.5 GB | 0.939 | — |
| Natural | 2.80 s | 6.93 s | 4.9 GB | 4.7 GB | 0.877 | 19% |
| Polish | 3.22 s | 8.67 s | 4.9 GB | 4.9 GB | 0.873 | 16% |
| Developer | 3.46 s | 8.52 s | 4.9 GB | 4.9 GB | 0.920 | 3% |

"Text unchanged" is the share of phrases where the model decided nothing needed
editing — the header then says *Text checked, no changes needed* instead of
pretending something happened.

VRAM is for the whole process: recognition plus SAGE plus the editing model.
The p95 column is the honest one — a long dictation takes 7–8 seconds. Measured
with `python -m tools.bench_v02`; raw numbers in
[experiments/results/v02_app.json](experiments/results/v02_app.json).

### If something fails

Missing model, failed load, or an unusable answer: the dictation still
finishes. The text falls back to the SAGE result, the header explains what
happened, and with `--save-sessions` the raw recognition result stays in
`.sessions/`. The recognised text is never lost.

### Honest limits

- These modes are tuned for Russian. With `--lang en` or `--lang multi` they are
  ignored and the text comes out as recognised.
- The 1.7B model is small: it sometimes declines to edit a phrase and sometimes
  rewrites more than asked. The app rejects answers more than twice as long as
  the input, but it cannot check meaning.
- Formal style is not implemented yet.
- Nothing is sent anywhere: the app makes no network calls after the weights are
  downloaded, and there is no telemetry. Reading the result before pasting it is
  still your job.

## How the text appears

While you speak, the window types the streaming result, speeding up when
recognition runs ahead. The last phrase is shown dimmed: it may still change.

After you stop:

1. a warm band sweeps over the typed text while the correction runs;
2. the window clears and retypes the final text, each new word flashing green;
3. the result goes to the clipboard and the header turns green with
   "Done, text is in the clipboard".

Starting a new dictation during the animation cancels it instantly.

## Microphone and editing

The tray menu has a **Microphone** submenu with every input device found; the
choice is remembered in `%APPDATA%\Dictation\settings.json` and survives
reboots and unplugging the headset, because the device is stored by name, not by
index. From the command line: `--list-mics` prints the devices with their
indices, `--mic "Microphone (fifine Microphone)"` or `--mic 1` picks one and
remembers it. If the saved device disappears, dictation falls back to the system
default until it comes back.

Once the header says "Done, text is in the clipboard", the `edit` item next to
the hotkey label turns the window into a text field: fix a word, then `Esc` or
`Ctrl+Enter` (or just `Ctrl+Alt+D`, which saves and starts the next dictation).
The window retypes the corrected text and the clipboard is updated. `Ctrl+C`
and `Ctrl+A` work inside the window; there is no undo, the previous version is
gone.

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

## Why not the cloud

Cloud dictation is genuinely convenient: nothing to install, no GPU needed, a
new language the moment someone asks. Those are real advantages. Here is what
this project trades them for.

- **Audio never leaves the machine.** Dictation goes into mail, tickets, private
  chats and personal notes, and it is the one input nobody proofreads before it
  hits the field. A local model has nothing to leak, no retention window to
  trust and no policy that changes next quarter. The source is short enough to
  check: `dictation.py` downloads model weights once and makes no other network
  calls. There is no telemetry and no analytics.
- **No subscription.** Models are MIT and run once downloaded; the cost is the
  GPU you already own.
- **Latency is the GPU's, not the network's.** First text after 0.8 s of
  speech, 220–300 ms per corrected phrase. A good network is comparable, a bad
  one is not.
- **It keeps working on a plane, in a tunnel, behind a corporate proxy that
  blocks it.** Offline is not a feature here, it is the default.

What it costs, honestly:

- You need an NVIDIA GPU (RTX 20xx or newer) and about 4 GB of VRAM — the
  Russian models alone are around 850 MB.
- The first install is 4 GB and takes tens of minutes; cloud dictation takes a
  signup.
- The model is fixed to what fits in that VRAM. A cloud service with a
  thousand-billion+ parameter model will beat it on hard audio: accents,
  overlapping talk, noise, names from every country.
- No shared history, sync or server-side cleanup of your transcripts.

For short English dictation into a web page, a cloud service is fine and
nothing here is better. This is for the case where the text itself is the
sensitive part, or where privacy does not have to be a promise made in a
marketing page.

## Limitations

- Terms must first be heard correctly. The dictionary fixes spelling, not a
  word recognition never heard.
- SAGE corrects, it does not rewrite: "ну это самое" stays, punctuation and
  case get fixed. It occasionally swaps a word for a synonym.
- On fast conversational speech some words are still misheard: 8% WER is not
  "perfect".
- `--lang multi` produces text in chunks after pauses, not while typing.
- Windows only. Linux and macOS are not tested.
- Hardware was verified on RTX 5060 Ti 16 GB. 8 GB and 12 GB cards remain
  unverified, and so does Windows 10 (the install and upgrade checks ran on
  Windows 11 build 26300).
- Code comments are in Russian; the author is Russian-speaking.

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests -q      # 197 tests
.\.venv\Scripts\python.exe -m tools.check_ui       # 67 UI checks
.\.venv\Scripts\python.exe -m tools.check_strings  # ru/en key parity
```

The tests need no GPU and no downloaded models: the editor and the corrector are
replaced by stubs, so the suite runs in about three seconds. They cover the term
dictionary, text cleanup and splitting, microphone selection, mode routing, the
"AI is optional" rules, CUDA-out-of-memory handling, idle unloading, the demo
path (it can never silently record the microphone), the integrity checks for
downloaded weights, the settings file (including one written by 0.1.0), the
shortcut parser and conflict rules, the WCAG AA contrast of both themes, the clipboard snapshot and the paste safety rules.

`tools.check_ui` opens real windows: the dictation window in six states, all
eight settings sections, the theme switch, the shortcut capture, and the seven
wizard steps. It reports 67 checks and does not touch video memory.

Three more checks need a desktop, not models:

```powershell
.\.venv\Scripts\python.exe -m tools.check_paste      # Notepad, real paste, 15 checks
.\.venv\Scripts\python.exe -m tools.check_app_paste  # whole delivery path, 11 checks
.\.venv\Scripts\python.exe -m tools.check_upgrade    # 0.1.0 settings and installer file set
```

## License

MIT for the code, see [LICENSE](LICENSE). Models: GigaAM-v4 and SAGE FRED-T5 are
MIT too, Whisper is MIT, so local and commercial use is fine.

## Roadmap

- Installer or a ready `.exe`, so nobody needs Python.
- Formal style (not implemented: it rewrites meaning too aggressively in tests).
- Optional GGUF build of the editing model to halve its VRAM footprint.
