; Inno Setup Script to build DeskCam-Setup.exe on Windows
; Compile with Inno Setup 6: iscc installer.iss

[Setup]
AppName=DeskCam
AppVersion=1.0.0
AppPublisher=DeskCam
DefaultDirName={autopf}\DeskCam
DefaultGroupName=DeskCam
UninstallDisplayIcon={app}\DeskCam.exe
OutputDir=Output
OutputBaseFilename=DeskCam-Setup-Windows
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Tasks]
Name: "desktopicon"; Description: "Create a &Desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "dist\DeskCam\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\DeskCam"; Filename: "{app}\DeskCam.exe"
Name: "{group}\Uninstall DeskCam"; Filename: "{uninstallexe}"
Name: "{autodesktop}\DeskCam"; Filename: "{app}\DeskCam.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\DeskCam.exe"; Description: "Launch DeskCam"; Flags: nowait postinstall skipifsilent
