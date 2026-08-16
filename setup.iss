; Inno Setup Script for CamAI
; This script packages the CamAI Launcher, Docker config, and source code into an installer.

[Setup]
AppName=CamAI System
AppVersion=1.0
DefaultDirName={autopf}\CamAI
DefaultGroupName=CamAI
OutputBaseFilename=CamAI_Setup
OutputDir=release
Compression=lzma2
SolidCompression=yes
; Require admin rights to install to Program Files
PrivilegesRequired=admin
ArchitecturesInstallIn64BitMode=x64

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; 1. Copy the Launcher executable and its dependencies
Source: "launcher\dist\CamAI_Launcher\*"; DestDir: "{app}\launcher"; Flags: ignoreversion recursesubdirs createallsubdirs

; 2. Copy Docker files
Source: "docker-compose.yml"; DestDir: "{app}"; Flags: ignoreversion
Source: "docker-compose.override.yml"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist
Source: "Dockerfile"; DestDir: "{app}"; Flags: ignoreversion
Source: "Dockerfile.gpu"; DestDir: "{app}"; Flags: ignoreversion
Source: "requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "requirements-dev.txt"; DestDir: "{app}"; Flags: ignoreversion

; 3. Copy source code folders
Source: "app\*"; DestDir: "{app}\app"; Flags: ignoreversion recursesubdirs createallsubdirs

[Dirs]
; Runtime data is created empty at install time. Do not package local databases,
; event images, queues, NVR keys, or production environment files.
Name: "{app}\data"

[Icons]
; Create Shortcut to Launcher
Name: "{group}\CamAI System"; Filename: "{app}\launcher\CamAI_Launcher.exe"
Name: "{autodesktop}\CamAI System"; Filename: "{app}\launcher\CamAI_Launcher.exe"; Tasks: desktopicon

[Run]
; Run the launcher immediately after installation
Filename: "{app}\launcher\CamAI_Launcher.exe"; Description: "Launch CamAI System"; Flags: nowait postinstall skipifsilent

[Code]
// Optional: Add some code to check if Docker Desktop is installed.
function InitializeSetup(): Boolean;
var
  DockerPath: string;
begin
  Result := True;
  if not RegQueryStringValue(HKEY_LOCAL_MACHINE, 'SOFTWARE\Docker Inc.\Docker', 'BinPath', DockerPath) then
  begin
    MsgBox('Warning: Docker Desktop does not seem to be installed on this system.' + #13#10 +
           'CamAI requires Docker to run. Please remember to install Docker Desktop later.', mbInformation, MB_OK);
  end;
end;
