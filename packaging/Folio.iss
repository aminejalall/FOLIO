; Inno Setup recipe for Folio-Setup.exe. Build Folio.exe first (packaging\Folio.spec), then:
;
;     & "$env:LOCALAPPDATA\Programs\Inno Setup 6\ISCC.exe" packaging\Folio.iss
;
; Result: dist\installer\Folio-Setup-<version>.exe — the single file people download.
; For each release, update AppVersion here and the version in version_info.txt.

#define AppName "Folio"
#define AppVersion "1.0.0"
#define AppExe "Folio.exe"

[Setup]
; Folio's permanent identity for Windows (upgrades and uninstall). Never change it.
AppId={{76713708-6D20-4DDA-BE09-4CA562B11DC4}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}
VersionInfoDescription={#AppName} installer

; Installed just for the person installing: no administrator password needed.
; {autopf} then means %LOCALAPPDATA%\Programs (like VS Code or Discord).
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto

; 64-bit Windows 10 or 11 only (what Folio is built for).
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

; Look
WizardStyle=modern
SetupIconFile=..\static\folio.ico
WizardSmallImageFile=wizard-small-55.bmp,wizard-small-64.bmp,wizard-small-83.bmp,wizard-small-110.bmp,wizard-small-138.bmp
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}

; Output
OutputDir=..\dist\installer
OutputBaseFilename={#AppName}-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes

; If Folio is open during an update or uninstall, offer to close it first.
CloseApplications=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; The whole app folder built by PyInstaller (Folio.exe + _internal\).
Source: "..\dist\Folio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent

; Uninstall removes the program only. Folio's history (%LOCALAPPDATA%\FOLIO)
; stays, so past organizations can still be undone after a reinstall.

[Code]
// Folio's window uses Microsoft Edge WebView2. It's part of Windows 11 and most
// up-to-date Windows 10 PCs; if it's missing, say where to get it (free).
const
  WebView2Key = 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}';

function HasWebView2: Boolean;
var
  Version: String;
begin
  Result :=
    (RegQueryStringValue(HKLM, 'SOFTWARE\WOW6432Node\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')) or
    (RegQueryStringValue(HKLM, WebView2Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0')) or
    (RegQueryStringValue(HKCU, WebView2Key, 'pv', Version) and (Version <> '') and (Version <> '0.0.0.0'));
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (not HasWebView2) and (not WizardSilent) then
    MsgBox('Folio is installed, but this PC is missing Microsoft Edge WebView2, which Folio''s window needs.' + #13#10 + #13#10 +
           'It''s free from Microsoft: search for "WebView2 Runtime" or visit' + #13#10 +
           'https://developer.microsoft.com/microsoft-edge/webview2/', mbInformation, MB_OK);
end;
