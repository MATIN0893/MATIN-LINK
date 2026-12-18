; Inno Setup installer source
#define AppName "MATIN DESKTOP"
#define InstallFolder "MATIN Desktop Commander"
#define AppVersion "0.1.0"
#define AppPublisher "MATIN"
#define AppExeName "MATIN Desktop Commander.exe"

[Setup]
AppId={{7F4DE5A2-28E8-4E8D-9A6D-91A8A8BC2E71}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} - LOCAL AI TOOLS GATEWAY {#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\{#InstallFolder}
DefaultGroupName={#AppName}
OutputDir=..\dist
OutputBaseFilename=MATIN-Desktop-Commander-Setup
UninstallDisplayIcon={app}\{#AppExeName}
VersionInfoVersion=0.1.0.0
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} Local AI Tools Gateway Setup
VersionInfoProductName={#AppName}
Compression=lzma
SolidCompression=yes
PrivilegesRequired=lowest
ChangesEnvironment=no

[Files]
Source: "..\dist\release-build\MATIN Desktop Commander.exe"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch MATIN DESKTOP - LOCAL AI TOOLS GATEWAY"; Flags: nowait postinstall skipifsilent

; Keep per-user settings, API token, audit database, and remote credentials on uninstall.
; They are stored under {localappdata}\MATIN DESKTOP COMMANDER, outside {app}.
