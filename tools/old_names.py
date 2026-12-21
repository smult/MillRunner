"""Lager utgivelsesfilene med navnene programmet hadde før 2.14: dist/T95-enkeltfil.exe og dist/T95.zip.

Utgavene 2.12 og 2.13 (T95 Intervall) leter etter akkurat de navnene når de ser etter ny versjon, og mappeutgaven
venter seg T95/T95.exe inni pakka. Innholdet er det samme som i MillRunner-filene. Legg disse to ved utgivelsen
så lenge det finnes PC-er som ikke har kommet seg over på 2.14 eller nyere.
"""
import os
import shutil
import sys
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from millrunner import update as UP  # noqa: E402


def old_zip(folder: str, archive: str) -> None:
    """Pakker mappeutgaven (folder, med MillRunner.exe) slik de gamle utgavene venter seg den."""
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for base, _, files in os.walk(folder):
            for n in files:
                path = os.path.join(base, n)
                rel = os.path.relpath(path, folder).replace("\\", "/")
                z.write(path, "T95/" + ("T95.exe" if rel == UP.EXE else rel))


def main() -> None:
    dist = os.path.join(ROOT, "dist")
    shutil.copy2(os.path.join(dist, UP.ASSETS[UP.ONEFILE]), os.path.join(dist, UP.OLD_ASSETS[UP.ONEFILE]))
    old_zip(os.path.join(dist, UP.ROOT), os.path.join(dist, UP.OLD_ASSETS[UP.FOLDER]))
    print("Skrev dist\\" + UP.OLD_ASSETS[UP.ONEFILE] + " og dist\\" + UP.OLD_ASSETS[UP.FOLDER])


if __name__ == "__main__":
    main()
