; The installer, made with Inno Setup from the App folder. It needs no administrator rights.
#define Version Trim(FileRead(FileOpen("version.txt")))

[Setup]
AppId=organize.app
AppName=Organize
AppVersion={#Version}
AppPublisher=MhmdAbuQutah
DefaultDirName={autopf}\Organize
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
; Asks to quit Organize first, so that it is never replaced in the middle of moving files.
AppMutex=organize.app.running
CloseApplications=no
SetupIconFile=..\code\organize.ico
UninstallDisplayIcon={app}\Organize.exe
OutputDir=..\..\setup
OutputBaseFilename=Organize-Setup
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
; Version 1.0.0 wrote the name in small letters, which an update would keep.
Type: files; Name: "{autoprograms}\organize.lnk"

[Files]
Source: "..\..\App\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Organize"; Filename: "{app}\Organize.exe"; AppUserModelID: "organize.app"
Name: "{autodesktop}\Organize"; Filename: "{app}\Organize.exe"; AppUserModelID: "organize.app"; Tasks: desktopicon

[Registry]
; The "Start with Windows" setting goes away together with the program.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "organize"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\Organize.exe"; Description: "Open Organize"; Flags: postinstall nowait skipifsilent
