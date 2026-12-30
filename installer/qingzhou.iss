#ifndef AppVersion
  #define AppVersion "1.4.0"
#endif

#define AppName "轻舟"
#define AppSlug "Qingzhou"
#define AppExeName "Qingzhou.exe"
#define AppPublisher "Qingzhou"
#define SourceDir "..\dist\Qingzhou"

[Setup]
AppId={{8F3B9C2A-6D4E-4B1F-9A7C-2E5D8B1F4C90}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} v{#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={autopf}\{#AppSlug}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
OutputDir=..\release_artifacts
OutputBaseFilename={#AppSlug}-Setup-v{#AppVersion}
SetupIconFile=..\ui\qingzhou.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=admin
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "开机时自动启动{#AppName}"; GroupDescription: "启动选项："; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "config\*,*.yaml"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; IconFilename: "{app}\{#AppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "{#AppSlug}"; ValueData: """{app}\{#AppExeName}"""; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent runascurrentuser

[Code]
procedure ResetLocalSysProxy();
var
  ProxyServer: String;
begin
  if RegQueryStringValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Internet Settings', 'ProxyServer', ProxyServer) then
  begin
    if Pos('127.0.0.1:', ProxyServer) = 1 then
      RegWriteDWordValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Internet Settings', 'ProxyEnable', 0);
  end;
end;

procedure StopRunningProcesses();
var
  ResultCode: Integer;
begin
  // /T 同时结束 Qingzhou.exe 启动的子进程（含自身 mihomo.exe），不误杀其他代理客户端的 mihomo.exe
  Exec('taskkill.exe', '/F /T /IM Qingzhou.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  ResetLocalSysProxy();
end;

function InitializeSetup(): Boolean;
begin
  StopRunningProcesses();
  Result := True;
end;

function InitializeUninstall(): Boolean;
begin
  StopRunningProcesses();
  Result := True;
end;
