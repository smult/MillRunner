# Bygger dist\MillRunner\MillRunner.exe (krever: python -m venv .venv; .venv\Scripts\pip install -r requirements-dev.txt)
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$py = ".\.venv\Scripts\python.exe"
& $py -m unittest tests.test_workout tests.test_editing tests.test_engine tests.test_units tests.test_activity tests.test_route tests.test_routing tests.test_ghost tests.test_street tests.test_profiles tests.test_game tests.test_runlog tests.test_ownroute tests.test_update tests.test_rename tests.test_journeys tests.test_strava
if ($LASTEXITCODE -ne 0) { throw "Testene feilet" }
& $py tools\make_icon.py
if ($LASTEXITCODE -ne 0) { throw "Kunne ikke lage ikonet" }
& $py -m PyInstaller --noconfirm --clean --windowed --name MillRunner `
    --icon "assets\millrunner.ico" `
    --add-data "eksempler;eksempler" `
    --collect-submodules bleak --collect-submodules winrt `
    --exclude-module tkinter `
    MillRunner.pyw
if ($LASTEXITCODE -ne 0) { throw "Bygging feilet" }
# Programvare-OpenGL trengs ikke (grensesnittet tegnes uten OpenGL) og er den største enkeltfila
Remove-Item -Force -ErrorAction SilentlyContinue dist\MillRunner\_internal\PySide6\opengl32sw.dll
# Qt sine egne oversettelser brukes ikke (all tekst i programmet er norsk fra før)
Remove-Item -Recurse -Force -ErrorAction SilentlyContinue dist\MillRunner\_internal\PySide6\translations
Copy-Item -Recurse -Force eksempler dist\MillRunner\
# Pakka som oppdateringen henter til mappeutgaven (se millrunner\update.py): MillRunner\MillRunner.exe, MillRunner\_internal\…
Remove-Item -Force -ErrorAction SilentlyContinue dist\MillRunner.zip
& $py -c "import shutil; shutil.make_archive('dist/MillRunner', 'zip', 'dist', 'MillRunner')"
if ($LASTEXITCODE -ne 0) { throw "Kunne ikke pakke dist\MillRunner.zip" }

# Enkeltfil: én exe som kan kopieres alene til en annen PC (starter litt tregere, siden den pakker seg ut først).
# dist\MillRunner\MillRunner.exe virker derimot bare sammen med mappa _internal som ligger ved siden av den.
& $py -m PyInstaller --noconfirm --clean --windowed --onefile --name MillRunner-enkeltfil `
    --specpath build --distpath dist `
    --icon "$PSScriptRoot\assets\millrunner.ico" `
    --add-data "$PSScriptRoot\eksempler;eksempler" `
    --collect-submodules bleak --collect-submodules winrt `
    --exclude-module tkinter `
    MillRunner.pyw
if ($LASTEXITCODE -ne 0) { throw "Bygging av enkeltfil feilet" }

# De samme filene under navnet programmet hadde før 2.14, så utgavene 2.12 og 2.13 finner oppdateringen
& $py tools\old_names.py
if ($LASTEXITCODE -ne 0) { throw "Kunne ikke lage filene med det gamle navnet" }
Write-Host "Ferdig: dist\MillRunner\MillRunner.exe (rask start, trenger hele mappa; pakket som dist\MillRunner.zip) og dist\MillRunner-enkeltfil.exe (kan kopieres alene)"
