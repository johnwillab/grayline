[Setup]
AppName=Grayline
AppVersion=1.0.0
AppId={{8D1D5B0E-6C0B-4F0A-9C55-0E6E0F2B7A91}
DefaultDirName={autopf}\Grayline
DefaultGroupName=Grayline
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=Grayline-Setup
SetupIconFile=..\build\grayline.ico
LicenseFile=..\LICENSE
UninstallDisplayIcon={app}\Grayline.exe
[Tasks]
Name: desktop; Description: "Put an icon on the desktop"
[Files]
Source: "..\dist\Grayline\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
[Icons]
Name: "{group}\Grayline"; Filename: "{app}\Grayline.exe"
Name: "{userdesktop}\Grayline"; Filename: "{app}\Grayline.exe"; Tasks: desktop
[Run]
Filename: "{app}\Grayline.exe"; Description: "Open Grayline"; Flags: postinstall nowait skipifsilent
