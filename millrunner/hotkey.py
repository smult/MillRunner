"""Hurtigtast som virker uansett hvilket program som ligger fremst (Windows)."""

from __future__ import annotations

import ctypes
import sys
from ctypes import wintypes

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_NOREPEAT = 0x0001, 0x0002, 0x4000


class GlobalHotkey(QAbstractNativeEventFilter):
    """Ctrl+Alt+bokstav. Registreres mot et vindu og kaller callback når tasten trykkes."""

    def __init__(self, letter: str, callback, ident: int = 0x7495):
        super().__init__()
        self.vk, self.callback, self.ident = ord(letter.upper()), callback, ident
        self.hwnd = 0

    @property
    def active(self) -> bool:
        return bool(self.hwnd)

    def register(self, hwnd: int) -> bool:
        """False hvis tasten er opptatt av et annet program (eller vi ikke er på Windows)."""
        if self.hwnd:
            return True
        if sys.platform != "win32":
            return False
        u = ctypes.windll.user32
        u.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        if not u.RegisterHotKey(hwnd, self.ident, MOD_CONTROL | MOD_ALT | MOD_NOREPEAT, self.vk):
            return False
        self.hwnd = hwnd
        QCoreApplication.instance().installNativeEventFilter(self)
        return True

    def unregister(self) -> None:
        if not self.hwnd:
            return
        u = ctypes.windll.user32
        u.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        u.UnregisterHotKey(self.hwnd, self.ident)
        self.hwnd = 0
        app = QCoreApplication.instance()
        if app:
            app.removeNativeEventFilter(self)

    def nativeEventFilter(self, event_type, message):
        if event_type == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == self.ident:
                self.callback()
                return True, 0
        return False, 0
