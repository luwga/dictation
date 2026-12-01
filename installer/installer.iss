#define AppName "Dictation"
#define AppVersion "0.2.0"
#define AppPublisher "Luwga"
#define AppUrl "https://github.com/luwga/dictation"

[Setup]
AppId={{9F4E2B71-6C3A-4E55-9A8B-7D2C1F0E3B45}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppUrl}
AppSupportURL={#AppUrl}
DefaultDirName={localappdata}\Dictation
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
; Inno Setup ???? ?????????????????? ???????????????? RedirectionGuard ?? ???????????????? ?????? ????????????????
; ??????????????????. uv ?????????????? junction ?????? Python, ?? ?????? RedirectionGuard ??????????
; ?????????? ???????????????????????? ????????????????: install.ps1 ???????????? ???? ???????????? ???????? ??
; "untrusted mount point (os error 448)". ?????????????????? ???? Windows 11 26300.
RedirectionGuard=no
OutputDir=..\dist
OutputBaseFilename=DictationSetup-{#AppVersion}
SetupIconFile=assets\dictation.ico
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\dictation.ico
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Files]
Source: "..\dictation.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\winpaste.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\dictation_ui\*.py"; DestDir: "{app}\dictation_ui"; Flags: ignoreversion recursesubdirs
Source: "..\terms.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\README.ru.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "assets\dictation.ico"; DestDir: "{app}"; Flags: ignoreversion
Source: "install.ps1"; DestDir: "{app}\installer"; Flags: ignoreversion
Source: "uv.exe"; DestDir: "{app}\installer"; Flags: ignoreversion

[Run]
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installer\install.ps1"" -InstallDir ""{app}"""; StatusMsg: "Installing Python, PyTorch and models (10 to 20 minutes)..."; Flags: waituntilterminated
Filename: "{app}\.venv\Scripts\pythonw.exe"; Parameters: """{app}\dictation.py"""; WorkingDir: "{app}"; Description: "Launch Dictation"; Flags: postinstall nowait skipifsilent unchecked

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\.models"
Type: filesandordirs; Name: "{app}\.hf-cache"
Type: filesandordirs; Name: "{app}\third_party"
Type: filesandordirs; Name: "{app}\.sessions"
; install.ps1 imports dictation.py and leaves bytecode behind
Type: filesandordirs; Name: "{app}\__pycache__"
Type: filesandordirs; Name: "{app}\dictation_ui\__pycache__"
Type: files; Name: "{userprograms}\Dictation.lnk"
