# Changelog

## 0.3.0

The "proof sheet" release: Dictation has a calmer, more distinctive face and
the edges around interruption, clipboard recovery and settings are safer.

### Changed

- **New visual language.** Porcelain light and carbon dark themes, one cobalt
  accent, Georgia display titles, Segoe UI body text and mono metadata. The
  pilcrow tile replaces the microphone as the app, tray and installer mark.
- **The floating window.** A larger reading face, a short uppercase mode label,
  keycap shortcut hint, a quieter footer and a rebuilt live waveform that fades
  toward its edges. Notices and editing no longer compete with the mode and
  shortcut labels.
- **Settings and setup.** A clearer navigation rail, a larger readable type
  scale, an "autosave is on" note, numbered wizard steps and a pinned action
  row. Many cards in the wizard now lay out through the card itself instead of
  leaking content outside a two-line frame.
- The README screenshots, both animated demos and the GitHub social preview
  were regenerated from the new UI.

### Fixed

- Pressing the hotkey again while the previous capture was still in
  `finishing` could start a second capture on the same ASR state and drop the
  first dictation. The press is ignored until `correcting` begins.
- A clipboard format that could not be restored, or a restore that failed, was
  still announced as "your clipboard is untouched". The footer now names the
  partial or failed recovery, and a late successful restore is recorded
  correctly.
- Settings are written to a temporary file and atomically replaced, so an
  interrupted save cannot leave half a JSON file for the next launch.
- The idle hint no longer loses its last line under the larger footer; long
  notices no longer overlap the shortcut.

### Verification

- 199 unit tests pass; 69 live Tk UI checks pass; all 386 Russian and English
  translation keys match.
- Every main-window state, all eight settings pages, all seven wizard steps and
  both themes were rendered and inspected.
- The release was not re-tested with a live microphone or GPU in this pass;
  recognition and editing behaviour are unchanged from 0.2.0.

## 0.2.0

The release that turns the prototype into something a first-time user can set
up and live with. Recognition, SAGE and the Qwen integration are unchanged from
the 0.2.0 stabilization work; everything below is product work on top of it.

### Added

- **New interface.** A design system with light and dark themes, one accent
  colour, drawn controls (buttons, switches, segmented controls, dropdowns,
  cards, scroll areas) and a waveform that shows input level while recording.
- **First run wizard.** Six steps: welcome, machine check, configuration,
  microphone test, optional components, summary. Re-runnable from settings.
- **Settings window** with seven sections: General, Microphone, AI and models,
  Modes, Shortcuts, Appearance, Advanced. Everything applies immediately.
- **Configurable global shortcut** with conflict checks (Windows key, reserved
  combinations, missing Ctrl or Alt) and a reset to `Ctrl+Alt+D`.
- **Appearance settings**: light / dark / follow Windows, interface scale from
  90% to 150%, animations on / off / follow Windows.
- **Microphone test** in settings and in the wizard: records 1.5 seconds and
  shows a level meter plus a plain-language verdict.
- **Start with Windows**, show the window on start, keep dictation history.
- **Separate interface and dictation languages.** The interface language no
  longer has to match the recognition language.
- **Diagnostics**: save or copy a report with versions, hardware, model state
  and the last errors. No audio, no dictated text.
- **Log file** at `%APPDATA%\Dictation\logs` with 1 MB rotation.
- **Cancel a model download.** Partial chunks stay on disk and resume later.
- **Personal dictionary switch** and **SAGE corrector switch**, both applied
  without a restart.
- `--setup` to open the wizard from the command line.

### Added: automatic paste

- The finished text is pasted into the window where dictation started, in any
  application. The target is captured on the shortcut, checked again before
  pasting, and never the Dictation window itself.
- The clipboard is snapshotted before the paste and restored after it, including
  Unicode text, HTML, RTF, PNG and file lists. GDI bitmaps and metafiles cannot
  be restored and are reported as such.
- If the user switched applications, the window was closed, or Windows refuses
  focus or input (elevated target), nothing is pasted: the text is copied and
  the footer says why.
- Settings section Pasting with paste / copy modes and a real self-check.
- The setup wizard asks where the text should go. An upgrade from 0.1.0 asks
  once and never enables pasting by itself.

### Added: model checksums

- Model files are verified against the upstream checksums (SHA256 for large
  files, git blob SHA1 for small ones) and the result is stored in the
  manifest, so 4 GB are not re-hashed on every start.
- --verify-editor recomputes and re-checks; settings show the verification
  state and offer a check button.

### Changed

- The floating window now shows what it is doing in words, not only a coloured
  dot: waiting, listening, correcting, typing, done, error, and what to do next.
- Errors offer the next action (retry or open settings) instead of a bare line
  of red text.
- `Esc` and the shortcut behave the same in every state; editing is still
  preserved before the window hides.
- Deleting the editing model is available in settings, behind a confirmation.

### Fixed

- The main window re-measured and resized correctly on every state change.
- A broken `hotkey` value in the settings file no longer prevents startup.
- Theme switching no longer leaves half-painted windows.
- A v0.1.0 user (the personal dictionary was the only user data) upgrades
  cleanly: the dictionary is untouched, the first 0.2.0 launch runs the setup
  and never enables automatic paste by itself.
- The installer failed on modern Windows: Inno Setup enables RedirectionGuard
  and passes it to child processes, and uv python install could not create its
  Python junction ("untrusted mount point", os error 448). The installer now
  disables RedirectionGuard for that reason, and the clean install works.
- Uninstall left bytecode caches behind; both __pycache__ directories are now
  removed, so the install folder is deleted completely.

### Known limits

- Not tested on a GPU with 8 GB of VRAM. Extended profile needs about 5 GB free;
  an OOM falls back to SAGE and keeps the text, but this is not hardware-tested.
- English and multi-language runs are covered by unit tests only, not by live
  quality measurements. AI modes stay available for Russian only, on purpose.
- Model download speed depends on the ModelScope mirror.
- A clipboard paste cannot restore GDI bitmaps and metafiles; the app reports that instead of pretending.
- Pasting into an elevated application is refused by Windows UIPI; the app falls back to the clipboard.
- The installer was exercised on Windows 11 build 26300: clean install, launch,
  upgrade from v0.1.0, uninstall. A pristine virtual machine and Windows 10
  were not tested.
- The released v0.1.0 installer carries the RedirectionGuard bug: installing it
  silently on current Windows fails at the Python step. v0.2.0 fixes it; users
  who still need the old version can run its installer with
  /NOREDIRECTIONGUARD.
- Model files are verified against upstream checksums after the download, but
  the check needs network access; offline it degrades to sizes and structure.
- No automatic update check; the app shows the version and links to releases.

## 0.1.0

First public release: GigaAM-v4 recognition, SAGE FRED-T5 correction, five
processing modes, tray, `Ctrl+Alt+D`, clipboard, term dictionary, Windows
installer, Russian and English interface.
