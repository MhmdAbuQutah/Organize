; The installer, made with Inno Setup from the App folder. It needs no administrator rights.
#define Version Trim(FileRead(FileOpen("version.txt")))

[Setup]
AppId=organize.app
AppName=organize
AppVersion={#Version}
AppPublisher=MhmdAbuQutah
DefaultDirName={autopf}\organize
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
; Asks to quit organize first, so that it is never replaced in the middle of moving files.
AppMutex=organize.app.running
CloseApplications=no
SetupIconFile=..\code\organize.ico
UninstallDisplayIcon={app}\organize.exe
OutputDir=..\..\setup
OutputBaseFilename=organize-setup
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\App\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\organize"; Filename: "{app}\organize.exe"; AppUserModelID: "organize.app"
Name: "{autodesktop}\organize"; Filename: "{app}\organize.exe"; AppUserModelID: "organize.app"; Tasks: desktopicon

[Registry]
; The "Start with Windows" setting goes away together with the program.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "organize"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\organize.exe"; Description: "Open organize"; Flags: postinstall nowait skipifsilent
