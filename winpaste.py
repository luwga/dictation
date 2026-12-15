"""Automatic paste into the application the user was typing in.

Windows has no "insert text here" API for a foreign process. The only path that
works in Telegram, browsers, Word and Notepad alike is the one a person uses:
put the text on the clipboard, send Ctrl+V, then put the clipboard back.

That last step is the point of this module. The user's clipboard is theirs, so
every format we can read is snapshotted before the paste and restored after it.
Formats that cannot be represented as movable global memory (bitmaps and
metafiles owned by GDI, owner-rendered formats) cannot be restored; they are
counted and reported instead of silently lost.

Nothing here touches Tk. The caller keeps the UI responsive by running a paste
on a worker thread.
"""

from __future__ import annotations

import ctypes
import os
import time
from dataclasses import dataclass, field
from ctypes import wintypes

# --- win32 constants

CF_TEXT = 1
CF_BITMAP = 2
CF_METAFILEPICT = 3
CF_PALETTE = 9
CF_UNICODETEXT = 13
CF_ENHMETAFILE = 14
CF_HDROP = 15
CF_DIB = 8
CF_DIBV5 = 17
CF_OWNERDISPLAY = 0x0080
CF_DSPBITMAP = 0x0082
CF_DSPMETAFILEPICT = 0x0083
CF_DSPENHMETAFILE = 0x008E

GMEM_MOVEABLE = 0x0002
INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
VK_CONTROL = 0x11
VK_V = 0x56
SW_RESTORE = 9

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_ELEVATION = 20

# Formats whose clipboard handle is not movable global memory. They are skipped
# during a snapshot and reported to the caller.
GDI_FORMATS = {
    CF_BITMAP,
    CF_METAFILEPICT,
    CF_PALETTE,
    CF_ENHMETAFILE,
    CF_OWNERDISPLAY,
    CF_DSPBITMAP,
    CF_DSPMETAFILEPICT,
    CF_DSPENHMETAFILE,
}

# A clipboard snapshot is kept in memory for the duration of one paste. A very
# large copy (a 4K image renders to megabytes) is capped so a dictation cannot
# exhaust memory.
MAX_SNAPSHOT_BYTES = 48 * 1024 * 1024
CLIPBOARD_RETRIES = 8
CLIPBOARD_RETRY_DELAY = 0.02


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def _load_libraries():
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)

    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    user32.SetForegroundWindow.restype = wintypes.BOOL
    user32.SetFocus.argtypes = [wintypes.HWND]
    user32.BringWindowToTop.argtypes = [wintypes.HWND]
    user32.IsWindow.argtypes = [wintypes.HWND]
    user32.IsWindow.restype = wintypes.BOOL
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.IsIconic.restype = wintypes.BOOL
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
    user32.GetWindowTextLengthW.restype = ctypes.c_int
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.restype = ctypes.c_int
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetClassNameW.restype = ctypes.c_int
    user32.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.SendMessageW.restype = wintypes.LPARAM
    user32.IsWindowVisible.argtypes = [wintypes.HWND]
    user32.IsWindowVisible.restype = wintypes.BOOL
    user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    user32.SendInput.restype = wintypes.UINT
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.CloseClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.EnumClipboardFormats.argtypes = [wintypes.UINT]
    user32.EnumClipboardFormats.restype = wintypes.UINT
    user32.GetClipboardData.argtypes = [wintypes.UINT]
    user32.GetClipboardData.restype = wintypes.HANDLE
    user32.SetClipboardData.argtypes = [wintypes.UINT, wintypes.HANDLE]
    user32.SetClipboardData.restype = wintypes.HANDLE
    user32.GetClipboardSequenceNumber.restype = wintypes.DWORD
    user32.EnumWindows.restype = wintypes.BOOL

    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wintypes.HGLOBAL
    kernel32.GlobalLock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalLock.restype = wintypes.LPVOID
    kernel32.GlobalUnlock.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.argtypes = [wintypes.HGLOBAL]
    kernel32.GlobalSize.restype = ctypes.c_size_t
    kernel32.GlobalFree.argtypes = [wintypes.HGLOBAL]
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.QueryFullProcessImageNameW.argtypes = [
        wintypes.HANDLE,
        wintypes.DWORD,
        wintypes.LPWSTR,
        ctypes.POINTER(wintypes.DWORD),
    ]
    kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    advapi32.OpenProcessToken.restype = wintypes.BOOL
    advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    advapi32.GetTokenInformation.restype = wintypes.BOOL
    return user32, kernel32, advapi32


try:
    USER32, KERNEL32, ADVAPI32 = _load_libraries()
    AVAILABLE = True
except Exception:  # noqa: BLE001  (not Windows)
    USER32 = KERNEL32 = ADVAPI32 = None
    AVAILABLE = False


# --- windows and processes


@dataclass(frozen=True)
class PasteTarget:
    """The window that had focus when dictation started."""

    hwnd: int
    pid: int
    title: str
    process: str
    elevated: bool = False

    def display_name(self) -> str:
        """A short, human name for messages: the window title, else the exe."""
        title = (self.title or "").strip()
        if len(title) > 48:
            title = title[:47] + "…"
        return title or self.process or "приложение"


def _window_title(hwnd: int) -> str:
    if not USER32:
        return ""
    length = USER32.GetWindowTextLengthW(hwnd)
    if length <= 0:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    USER32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value


def _process_name(pid: int) -> str:
    if not KERNEL32:
        return ""
    handle = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(260)
        buffer = ctypes.create_unicode_buffer(size.value)
        if KERNEL32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return os.path.basename(buffer.value)
    finally:
        KERNEL32.CloseHandle(handle)
    return ""


def _is_elevated(pid: int) -> bool:
    if not (KERNEL32 and ADVAPI32):
        return False
    handle = KERNEL32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        # Cannot open a system process: assume it is above our integrity level.
        return True
    token = wintypes.HANDLE()
    try:
        if not ADVAPI32.OpenProcessToken(handle, TOKEN_QUERY, ctypes.byref(token)):
            return False
        value = ctypes.c_int(0)
        returned = wintypes.DWORD(0)
        if not ADVAPI32.GetTokenInformation(
            token, TOKEN_ELEVATION, ctypes.byref(value), ctypes.sizeof(value), ctypes.byref(returned)
        ):
            return False
        return bool(value.value)
    finally:
        if token:
            KERNEL32.CloseHandle(token)
        KERNEL32.CloseHandle(handle)


def window_pid(hwnd: int) -> int:
    if not USER32:
        return 0
    pid = wintypes.DWORD(0)
    USER32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def foreground_window() -> int:
    if not USER32:
        return 0
    return int(USER32.GetForegroundWindow() or 0)


def describe_window(hwnd: int) -> PasteTarget | None:
    if not hwnd or not USER32:
        return None
    pid = window_pid(hwnd)
    if not pid:
        return None
    return PasteTarget(
        hwnd=hwnd,
        pid=pid,
        title=_window_title(hwnd),
        process=_process_name(pid),
        elevated=_is_elevated(pid),
    )


def capture_target(own_pid: int | None = None) -> PasteTarget | None:
    """The window to paste into: whatever was in front, unless it is ours."""
    own = own_pid if own_pid is not None else os.getpid()
    target = describe_window(foreground_window())
    if target is None or target.pid == own:
        return None
    return target


def is_alive(target: PasteTarget | None) -> bool:
    if target is None or not USER32:
        return False
    return bool(USER32.IsWindow(target.hwnd))


def own_elevated() -> bool:
    return _is_elevated(os.getpid())


# --- clipboard


@dataclass
class ClipboardSnapshot:
    """Best-effort copy of every clipboard format we can hold in memory."""

    formats: list[tuple[int, bytes]] = field(default_factory=list)
    skipped: list[int] = field(default_factory=list)
    truncated: bool = False
    sequence: int = 0

    @property
    def has_data(self) -> bool:
        return bool(self.formats)

    @property
    def lost_formats(self) -> list[int]:
        return list(self.skipped)


def _open_clipboard(user32) -> bool:
    for _ in range(CLIPBOARD_RETRIES):
        if user32.OpenClipboard(None):
            return True
        time.sleep(CLIPBOARD_RETRY_DELAY)
    return False


def snapshot_clipboard() -> ClipboardSnapshot | None:
    """Reads the clipboard. None means it could not be opened at all."""
    if not USER32:
        return None
    snapshot = ClipboardSnapshot()
    if not _open_clipboard(USER32):
        return None
    try:
        snapshot.sequence = int(USER32.GetClipboardSequenceNumber())
        fmt = 0
        total = 0
        while True:
            fmt = USER32.EnumClipboardFormats(fmt)
            if not fmt:
                break
            if fmt in GDI_FORMATS:
                snapshot.skipped.append(fmt)
                continue
            handle = USER32.GetClipboardData(fmt)
            if not handle:
                # Delayed rendering, or a format whose owner refuses: it cannot
                # be reproduced after the clipboard is emptied.
                snapshot.skipped.append(fmt)
                continue
            size = int(KERNEL32.GlobalSize(handle))
            if size <= 0 or total + size > MAX_SNAPSHOT_BYTES:
                snapshot.skipped.append(fmt)
                snapshot.truncated = snapshot.truncated or size > 0
                continue
            pointer = KERNEL32.GlobalLock(handle)
            if not pointer:
                snapshot.skipped.append(fmt)
                continue
            try:
                data = ctypes.string_at(pointer, size)
            finally:
                KERNEL32.GlobalUnlock(handle)
            snapshot.formats.append((fmt, data))
            total += size
        return snapshot
    finally:
        USER32.CloseClipboard()


def _set_clipboard_formats(entries: list[tuple[int, bytes]], text: str | None) -> bool:
    """Replaces the clipboard with ``entries`` (and optional plain text)."""
    if not USER32:
        return False
    if not _open_clipboard(USER32):
        return False
    try:
        USER32.EmptyClipboard()
        for fmt, data in entries:
            handle = KERNEL32.GlobalAlloc(GMEM_MOVEABLE, max(1, len(data)))
            if not handle:
                return False
            pointer = KERNEL32.GlobalLock(handle)
            if not pointer:
                KERNEL32.GlobalFree(handle)
                return False
            try:
                ctypes.memmove(pointer, data, len(data))
            finally:
                KERNEL32.GlobalUnlock(handle)
            if not USER32.SetClipboardData(fmt, handle):
                KERNEL32.GlobalFree(handle)
                return False
        if text is not None:
            payload = text.encode("utf-16-le") + b"\x00\x00"
            handle = KERNEL32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
            if not handle:
                return False
            pointer = KERNEL32.GlobalLock(handle)
            if not pointer:
                KERNEL32.GlobalFree(handle)
                return False
            try:
                ctypes.memmove(pointer, payload, len(payload))
            finally:
                KERNEL32.GlobalUnlock(handle)
            if not USER32.SetClipboardData(CF_UNICODETEXT, handle):
                KERNEL32.GlobalFree(handle)
                return False
        return True
    finally:
        USER32.CloseClipboard()


def set_clipboard_text(text: str) -> bool:
    """Plain Unicode text, nothing else. Used for the temporary paste payload."""
    return _set_clipboard_formats([], text)


def restore_clipboard(snapshot: ClipboardSnapshot | None) -> bool:
    """Puts the user's clipboard back. False means it could not be restored."""
    if snapshot is None:
        return False
    return _set_clipboard_formats(snapshot.formats, None)


def clipboard_text() -> str:
    """Current clipboard as text, for tests and diagnostics."""
    if not USER32:
        return ""
    if not _open_clipboard(USER32):
        return ""
    try:
        handle = USER32.GetClipboardData(CF_UNICODETEXT)
        if not handle:
            return ""
        pointer = KERNEL32.GlobalLock(handle)
        if not pointer:
            return ""
        try:
            return ctypes.wstring_at(pointer)
        finally:
            KERNEL32.GlobalUnlock(handle)
    finally:
        USER32.CloseClipboard()


# --- focus and keystrokes


def _focus_with_attach(hwnd: int) -> bool:
    target_thread = USER32.GetWindowThreadProcessId(hwnd, None)
    current_thread = KERNEL32.GetCurrentThreadId()
    attached = bool(
        target_thread
        and target_thread != current_thread
        and USER32.AttachThreadInput(current_thread, target_thread, True)
    )
    try:
        USER32.BringWindowToTop(hwnd)
        USER32.SetForegroundWindow(hwnd)
        if attached:
            USER32.SetFocus(hwnd)
    finally:
        if attached:
            USER32.AttachThreadInput(current_thread, target_thread, False)
    return foreground_window() == hwnd


def focus_window(hwnd: int, timeout: float = 0.6) -> bool:
    """Brings ``hwnd`` to the foreground and waits until Windows agrees."""
    if not USER32 or not hwnd or not USER32.IsWindow(hwnd):
        return False
    if foreground_window() == hwnd:
        return True
    if USER32.IsIconic(hwnd):
        USER32.ShowWindow(hwnd, SW_RESTORE)
    if _focus_with_attach(hwnd):
        return True
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if foreground_window() == hwnd:
            return True
        time.sleep(0.02)
    return False


def _send_inputs(events) -> bool:
    if not USER32 or not events:
        return False
    array = (INPUT * len(events))(*events)
    sent = USER32.SendInput(len(events), array, ctypes.sizeof(INPUT))
    return int(sent) == len(events)


def _key(vk: int, up: bool = False) -> INPUT:
    event = INPUT()
    event.type = INPUT_KEYBOARD
    event.u.ki.wVk = vk
    event.u.ki.wScan = 0
    event.u.ki.dwFlags = KEYEVENTF_KEYUP if up else 0
    event.u.ki.time = 0
    event.u.ki.dwExtraInfo = 0
    return event


def send_ctrl_v() -> bool:
    """Ctrl+V through SendInput, so the target sees a normal keystroke."""
    return send_keys((VK_CONTROL, VK_V))


def send_keys(*combinations: tuple[int, ...]) -> bool:
    """Send key chords: each tuple is pressed in order, released in reverse."""
    events = []
    for combination in combinations:
        events.extend(_key(vk) for vk in combination)
        events.extend(_key(vk, True) for vk in reversed(combination))
    return _send_inputs(events)


# --- window discovery (tests and diagnostics)


WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def list_windows() -> list[PasteTarget]:
    """Visible top-level windows, newest API surface we need for the tests."""
    if not USER32:
        return []
    found: list[PasteTarget] = []

    def callback(hwnd, _param):
        if not USER32.IsWindowVisible(hwnd):
            return True
        length = USER32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        pid = window_pid(hwnd)
        if not pid:
            return True
        found.append(
            PasteTarget(hwnd=hwnd, pid=pid, title=_window_title(hwnd), process=_process_name(pid))
        )
        return True

    USER32.EnumWindows(WNDENUMPROC(callback), 0)
    return found


def find_window(process: str = "", title_part: str = "", pid: int = 0) -> PasteTarget | None:
    for target in list_windows():
        if process and target.process.lower() != process.lower():
            continue
        if pid and target.pid != pid:
            continue
        if title_part and title_part.lower() not in target.title.lower():
            continue
        return target
    return None


def close_window(hwnd: int, timeout: float = 3.0) -> bool:
    """Asks a window to close, the same way the title bar X does."""
    WM_CLOSE = 0x0010
    if not USER32 or not hwnd:
        return False
    USER32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not USER32.IsWindow(hwnd):
            return True
        time.sleep(0.05)
    return not USER32.IsWindow(hwnd)


CHILDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def window_class(hwnd: int) -> str:
    if not USER32 or not hwnd:
        return ""
    buffer = ctypes.create_unicode_buffer(256)
    USER32.GetClassNameW(hwnd, buffer, 256)
    return buffer.value


def child_windows(hwnd: int) -> list[int]:
    if not USER32 or not hwnd:
        return []
    found: list[int] = []

    def callback(child, _param):
        found.append(int(child))
        return True

    USER32.EnumChildWindows(hwnd, CHILDENUMPROC(callback), 0)
    return found


def edit_control(hwnd: int) -> int:
    """The text field inside a window: RichEdit for Notepad, Edit elsewhere."""
    for child in child_windows(hwnd):
        name = window_class(child).lower()
        if "richedit" in name or name in {"edit", "text edit"}:
            return child
    return 0


def set_control_text(hwnd: int, text: str) -> bool:
    """Replaces a control's text through WM_SETTEXT. Used by the paste checks."""
    WM_SETTEXT = 0x000C
    if not USER32 or not hwnd:
        return False
    buffer = ctypes.create_unicode_buffer(text)
    result = USER32.SendMessageW(hwnd, WM_SETTEXT, 0, ctypes.addressof(buffer))
    return bool(result)


def control_text(hwnd: int, limit: int = 1_000_000) -> str:
    """Reads a control's text through WM_GETTEXT, without touching the clipboard."""
    WM_GETTEXT = 0x000D
    if not USER32 or not hwnd:
        return ""
    buffer = ctypes.create_unicode_buffer(limit)
    copied = USER32.SendMessageW(hwnd, WM_GETTEXT, wintypes.WPARAM(limit), ctypes.addressof(buffer))
    if not copied:
        return ""
    return buffer.value


# --- the paste itself


@dataclass
class PasteOutcome:
    ok: bool
    reason: str = ""
    clipboard_restored: bool = False
    lost_formats: list[int] = field(default_factory=list)
    target_title: str = ""

    def message_key(self) -> str:
        return "pasted" if self.ok else f"paste_{self.reason or 'failed'}"


def paste_text(target: PasteTarget, text: str, *, focus_timeout: float = 0.6, paste_delay: float = 0.12) -> PasteOutcome:
    """Focus the target, paste ``text`` with Ctrl+V, restore the clipboard.

    Runs entirely on the calling thread: the caller is responsible for using a
    worker thread so the interface stays alive. Never raises.
    """
    if not text:
        return PasteOutcome(False, "empty", target_title=target.title)
    if not AVAILABLE:
        return PasteOutcome(False, "unavailable", target_title=target.title)
    if not is_alive(target):
        return PasteOutcome(False, "closed", target_title=target.title)
    if target.elevated and not own_elevated():
        # UIPI silently drops input from a lower integrity level.
        return PasteOutcome(False, "elevated", target_title=target.title)
    snapshot = snapshot_clipboard()
    if snapshot is None:
        return PasteOutcome(False, "clipboard_busy", target_title=target.title)
    restored = False
    outcome: PasteOutcome | None = None
    try:
        if not set_clipboard_text(text):
            return PasteOutcome(False, "clipboard_busy", target_title=target.title)
        if not focus_window(target.hwnd, focus_timeout):
            return PasteOutcome(False, "focus", target_title=target.title)
        if not send_ctrl_v():
            return PasteOutcome(False, "sendinput", target_title=target.title)
        time.sleep(max(0.0, paste_delay))
        restored = restore_clipboard(snapshot)
        outcome = PasteOutcome(
            True,
            "",
            clipboard_restored=restored,
            lost_formats=snapshot.lost_formats,
            target_title=target.title,
        )
        return outcome
    finally:
        if not restored:
            # An early return must not leave our text on the user's clipboard.
            restored = restore_clipboard(snapshot)
            if outcome is not None:
                # The second attempt is the one that counts for what the user
                # sees; without this update a late recovery was reported as a
                # failure even though their clipboard was back.
                outcome.clipboard_restored = restored


# --- decision


@dataclass(frozen=True)
class PasteDecision:
    action: str  # "paste" or "copy"
    reason: str

    @property
    def should_paste(self) -> bool:
        return self.action == "paste"


def decide_paste(
    *,
    mode: str,
    target: PasteTarget | None,
    foreground: PasteTarget | None,
    own_pid: int,
    alive: bool,
) -> PasteDecision:
    """Whether pasting is safe right now. Pure, so it is easy to test.

    The rules exist to protect two things: the user's clipboard and the user's
    focus. Pasting is allowed only when the window we recorded is still the one
    in front, or when the only thing in front is Dictation itself.
    """
    if mode != "paste":
        return PasteDecision("copy", "mode_copy")
    if target is None:
        return PasteDecision("copy", "no_target")
    if target.pid == own_pid:
        return PasteDecision("copy", "own_target")
    if not alive:
        return PasteDecision("copy", "closed")
    if foreground is None:
        return PasteDecision("copy", "no_foreground")
    if foreground.pid == own_pid:
        # Dictation's own window is in front: it is ours, so focus can be given
        # back to the application the user came from.
        return PasteDecision("paste", "dictation_in_front")
    if foreground.hwnd == target.hwnd:
        return PasteDecision("paste", "target_in_front")
    return PasteDecision("copy", "switched")
