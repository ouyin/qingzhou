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
Filename: "{app}\{#AppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(AppName, '&', '&&')}}"; Flags: nowait postinstall runascurrentuser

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

procedure StopMainProcess();
var
  ResultCode: Integer;
begin
  // 重要：绝不能加 /T！
  // 应用内更新通过 ShellExecute("runas") 拉起本安装程序，UAC 提权后系统会把安装程序
  // （及其解压出的 .tmp 子进程）挂在 Qingzhou.exe 的进程树下。若使用 /T 结束整棵进程树，
  // 会把正在运行的安装程序自身一并杀掉，表现为「UAC 点了是之后毫无反应、没有安装」。
  Exec('taskkill.exe', '/F /IM Qingzhou.exe', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure StopAppMihomo(const AppDir: String);
var
  ResultCode: Integer;
  Dir: String;
begin
  // 仅结束位于本程序安装目录下的 mihomo.exe，不误杀其他代理客户端的 mihomo.exe
  if AppDir = '' then Exit;
  Dir := AddBackslash(AppDir);
  StringChangeEx(Dir, '''', '''''', True);
  Exec('powershell.exe',
    '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "$d=''' + Dir + '''; ' +
    'Get-Process -Name mihomo -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.Path -and $_.Path.StartsWith($d, [System.StringComparison]::OrdinalIgnoreCase) } | ' +
    'Stop-Process -Force -ErrorAction SilentlyContinue"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

function InitializeSetup(): Boolean;
begin
  // 此阶段 {app} 尚未确定，先结束主程序（含提权内核守护进程，同为 Qingzhou.exe）
  StopMainProcess();
  ResetLocalSysProxy();
  Result := True;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // 复制文件前再次清理：防止向导期间用户重新打开轻舟，并结束安装目录内残留的 mihomo.exe
  StopMainProcess();
  StopAppMihomo(ExpandConstant('{app}'));
  ResetLocalSysProxy();
  Sleep(600);  // 等待句柄释放，避免文件占用导致覆盖失败
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopMainProcess();
  StopAppMihomo(ExpandConstant('{app}'));
  ResetLocalSysProxy();
  Result := True;
end;
