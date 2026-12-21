; Oppsettprogrammet for MillRunner (Inno Setup 6). Bygges av build.ps1, som gir versjonen:
;   ISCC /DAppVersion=2.15.0 installer\MillRunner.iss   ->   dist\MillRunner-oppsett.exe
;
; Programmet legges inn for brukeren som kjører oppsettet (ingen administrator trengs), i
; %LOCALAPPDATA%\Programs\MillRunner. Der kan programmet fortsatt oppdatere seg selv (millrunner\update.py);
; under C:\Program Files hadde det ikke fått lov til å bytte ut sine egne filer.
; Løpene, rutene og innstillingene ligger i %APPDATA%\MillRunner og røres verken av oppsett eller avinstallering.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
; AppId må aldri endres: det er den som gjør at en ny utgave oppgraderer den gamle (samme som i millrunner\installed.py)
AppId={{87A68A67-0090-45FB-9D69-7975EB4F6882}
AppName=MillRunner
AppVersion={#AppVersion}
AppVerName=MillRunner {#AppVersion}
AppPublisher=MillRunner
AppPublisherURL=https://github.com/smult/MillRunner
AppSupportURL=https://github.com/smult/MillRunner
AppUpdatesURL=https://github.com/smult/MillRunner/releases
VersionInfoVersion={#AppVersion}
PrivilegesRequired=lowest
DefaultDirName={autopf}\MillRunner
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=MillRunner-oppsett
SetupIconFile=..\assets\millrunner.ico
WizardStyle=modern
WizardImageFile=..\build\oppsett.bmp
UninstallDisplayName=MillRunner
UninstallDisplayIcon={app}\MillRunner.exe
Compression=lzma2/max
SolidCompression=yes
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "norsk"; MessagesFile: "compiler:Languages\Norwegian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; filer fra en eldre utgave som ikke finnes i den nye, skal ikke bli liggende
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\MillRunner\MillRunner.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dist\MillRunner\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs
; eksemplene kan være endret av brukeren: de som finnes fra før, får ligge
Source: "..\dist\MillRunner\eksempler\*"; DestDir: "{app}\eksempler"; Flags: onlyifdoesntexist recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\MillRunner"; Filename: "{app}\MillRunner.exe"; AppUserModelID: "MillRunner.App"
Name: "{autodesktop}\MillRunner"; Filename: "{app}\MillRunner.exe"; AppUserModelID: "MillRunner.App"; Tasks: desktopicon

[Run]
Filename: "{app}\MillRunner.exe"; Description: "{cm:LaunchProgram,MillRunner}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; det programmets egen oppdatering har lagt hit, kjenner avinstalleringen ellers ikke til
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\_internal.ny"
Type: filesandordirs; Name: "{app}\_internal.gammel"
Type: files; Name: "{app}\MillRunner.exe.ny"
Type: files; Name: "{app}\MillRunner.exe.gammel"
