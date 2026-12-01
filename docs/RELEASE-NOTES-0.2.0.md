# Dictation v0.2.0

Second release. The recognition stack is unchanged; this version is the product
around it: a real interface, a setup wizard, automatic paste into the
application you were typing in, and verified model downloads.

## What's new

### Automatic paste

Dictation can now put the finished text right where you were typing: Telegram, a
browser, Word, Notepad, any application. Press `Ctrl+Alt+D`, speak, press it
again. The app remembers the window you started in, gives it focus, pastes with
`Ctrl+V` and restores your clipboard.

Nothing happens silently or in the wrong window:

- if you switched to another application while it was processing, nothing is
  pasted; the text is copied instead;
- if the original window was closed, the same, with a plain explanation;
- Windows blocks simulated input into an elevated application; Dictation copies
  and says why;
- your clipboard is snapshotted and restored (bitmaps and metafiles owned by GDI
  cannot be restored; this is reported).

Choose **Paste** or **Only copy** in Settings → Pasting or during setup. The
first launch after an upgrade asks once and never enables pasting by itself.

### Interface

- Light and dark themes, follow Windows by default, interface scale 90–150%.
- One floating window that says what it is doing: waiting, listening,
  correcting, typing, done, error.
- Settings with eight sections: General, Microphone, Pasting, Shortcuts,
  Appearance, AI and models, Modes, Advanced.
- Setup wizard: welcome, machine check, configuration, microphone, pasting,
  components, summary.
- Configurable global shortcut with conflict checks.
- Microphone test with a level meter.
- Diagnostics report without audio or dictated text, and a rotating log.

### Models and install

- The editing model is verified against the upstream checksums after download
  (SHA256 for the weights, git SHA1 for small files); the result is stored, so
  3.8 GB are not re-hashed on every start.
- `--verify-editor` re-checks on demand.
- The installer no longer fails on current Windows: Inno Setup's
  RedirectionGuard blocked uv from creating its Python junction
  (`untrusted mount point`, os error 448). Fixed in this release.
- Uninstall now removes every bytecode cache, so the install folder is deleted
  completely.

## Install

Requirements: Windows 10/11 (install and upgrade were verified on Windows 11
build 26300), an NVIDIA GPU with CUDA 12.8 (RTX 20xx or newer; verified on
RTX 5060 Ti 16 GB only), about 4 GB of free VRAM, and a microphone.

1. Run `DictationSetup-0.2.0.exe`.
2. Wait for Python, PyTorch and the models to install (10–20 minutes).
3. The setup wizard opens on first launch.

The app installs into `%LOCALAPPDATA%\Dictation`. Your settings and personal
dictionary live in `%APPDATA%\Dictation` and survive updates and uninstall.

### Upgrading from 0.1.0

Run the 0.2.0 installer over the old version. Your personal dictionary is kept.
The first 0.2.0 launch runs the setup wizard, because 0.1.0 stored no settings
file; automatic paste stays off until you answer the question.

The published v0.1.0 installer itself fails on current Windows at the Python
step because of the same RedirectionGuard issue. If you still need to install
0.1.0, run its installer with `/NOREDIRECTIONGUARD`; 0.2.0 does not need this.

## What was verified

- 197 pytest tests, 67 UI checks, 381 translation keys with no gaps.
- Real paste into Notepad and into a Chrome text field: Cyrillic, Latin, special
  characters, multi-line text, replacement of a selection, closed target window,
  clipboard restored.
- Clean install, launch, upgrade from v0.1.0 and uninstall with the real
  installers on Windows 11 build 26300.
- The editing model (3.8 GB) matched the upstream checksums.

## Known limits

- 8 GB and 12 GB GPUs were not tested. The extended profile needs about 5 GB of
  free VRAM; if memory runs out, the text falls back to SAGE and is not lost.
- English and multi-language recognition were not measured live. AI editing
  modes stay Russian-only on purpose.
- Windows 10 was not tested; all install checks ran on Windows 11 26300.
- Automatic paste cannot restore GDI bitmaps or metafiles, and cannot paste into
  an elevated application (Windows restriction).
- Terminals that intercept `Ctrl+V` need the "only copy" mode.
- Model download speed depends on the ModelScope mirror.

## Privacy

Everything runs locally. Audio and text are not sent anywhere. The clipboard is
used only for the keystroke and is restored; diagnostics contain no audio and no
dictated text. There is no telemetry.
