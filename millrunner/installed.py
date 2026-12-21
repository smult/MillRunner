"""Oppføringen i Windows' liste over installerte programmer (når programmet er lagt inn med MillRunner-oppsett.exe).

Oppsettprogrammet (installer/MillRunner.iss) skriver versjonen dit når det kjøres. Når programmet siden oppdaterer
seg selv (se update.py), ville lista ellers fortsatt vist den gamle versjonen, så den rettes herfra ved oppstart.
"""
import os
import sys

APP_ID = "{87A68A67-0090-45FB-9D69-7975EB4F6882}"       # samme som AppId i installer/MillRunner.iss
KEY = rf"Software\Microsoft\Windows\CurrentVersion\Uninstall\{APP_ID}_is1"


class Registry:
    """Verdiene i oppføringen for brukeren som er logget inn (programmet installeres per bruker, uten administrator)."""

    def __init__(self, key: str = KEY):
        self.key = key

    def read(self, name: str) -> str | None:
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key) as k:
                return str(winreg.QueryValueEx(k, name)[0])
        except OSError:
            return None

    def write(self, name: str, value: str | int) -> None:
        import winreg
        kind = winreg.REG_DWORD if isinstance(value, int) else winreg.REG_SZ
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self.key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, name, 0, kind, value)


def _same(a: str, b: str) -> bool:
    def norm(p: str) -> str:
        return os.path.normcase(os.path.normpath(p))
    return norm(a) == norm(b)


def sync_version(exe: str, version: str, reg=None) -> bool:
    """Retter versjonen i lista når den installerte utgaven er exe og lista viser noe annet. True når den ble rettet."""
    if reg is None:
        if sys.platform != "win32":
            return False
        reg = Registry()
    try:
        where = reg.read("InstallLocation")
        if not where or not _same(where, os.path.dirname(os.path.abspath(exe))):
            return False        # ikke installert, eller det er en annen kopi av programmet som kjører
        if reg.read("DisplayVersion") == version:
            return False
        reg.write("DisplayVersion", version)
        # oppsettprogrammet skriver også versjonen som tall; de skal ikke bli stående på den gamle
        parts = version.split(".")
        for names, part in ((("MajorVersion", "VersionMajor"), 0), (("MinorVersion", "VersionMinor"), 1)):
            if len(parts) > part and parts[part].isdigit():
                for name in names:
                    if reg.read(name) is not None:
                        reg.write(name, int(parts[part]))
        return True
    except OSError:
        return False
