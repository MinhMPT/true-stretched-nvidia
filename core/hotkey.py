from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable, Optional

user32 = ctypes.windll.user32

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_F12 = 0x7B
WM_HOTKEY = 0x0312
WM_QUIT = 0x0012
HOTKEY_ID = 1001


class GlobalPanicHotkey:
    """Listens for Ctrl+Shift+F12 (fallback Ctrl+Alt+F12) system-wide."""

    def __init__(
        self,
        on_trigger: Callable[[], None],
        on_status: Optional[Callable[[bool, str], None]] = None,
    ) -> None:
        self._on_trigger = on_trigger
        self._on_status = on_status
        self._thread: Optional[threading.Thread] = None
        self._thread_id: Optional[int] = None
        self._running = False
        self.active_combo: str = "Ctrl+Shift+F12"

    def start(self) -> None:
        if self._running:
            return
        self._running = True
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread_id:
            try:
                user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass

    def _run(self) -> None:
        self._thread_id = ctypes.windll.kernel32.GetCurrentThreadId()
        registered = False
        for mods, label in (
            (MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, "Ctrl+Shift+F12"),
            (MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, "Ctrl+Alt+F12"),
        ):
            if user32.RegisterHotKey(None, HOTKEY_ID, mods, VK_F12):
                registered = True
                self.active_combo = label
                break

        if not registered:
            self._running = False
            if self._on_status:
                self._on_status(False, "Không đăng ký được phím tắt khẩn cấp")
            return

        if self._on_status:
            self._on_status(True, self.active_combo)

        msg = wintypes.MSG()
        try:
            while self._running:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                    self._on_trigger()
        finally:
            user32.UnregisterHotKey(None, HOTKEY_ID)
            self._running = False
