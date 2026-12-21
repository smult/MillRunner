"""
Holder maskinen våken mens en økt går. Går PC-en i hvile midt i økta, ryker Bluetooth-forbindelsen og mølla
blir stående på siste fart. Med fullskjermvisningen framme holdes også skjermen på.
"""

from __future__ import annotations

import ctypes
import sys

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002
_state = (False, False)


def keep_awake(system: bool, display: bool = False) -> bool:
    """Må kalles fra samme tråd hver gang (Windows husker ønsket per tråd). Sann hvis noe ble endret."""
    global _state
    want = (bool(system or display), bool(display))
    if want == _state:
        return False
    _state = want
    if sys.platform == "win32":
        flags = ES_CONTINUOUS | (ES_SYSTEM_REQUIRED if want[0] else 0) | (ES_DISPLAY_REQUIRED if want[1] else 0)
        try:
            ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(flags))
        except Exception:  # noqa: BLE001  ren hjelp, skal aldri stoppe programmet
            pass
    return True
