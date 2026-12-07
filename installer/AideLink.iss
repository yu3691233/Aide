; AideLink Windows installer prototype.
; Build input is installer\staging\AideLink, prepared by the release pipeline.
; The repository install.ps1 remains the developer/debug installation path.

#define MyAppName "AideLink"
; Release CI overrides this with /DMyAppVersion=<version> from version.json.
#ifndef MyAppVersion
  #define MyAppVersion "0.0.0-dev"
#endif
#define StagingDir AddBackslash(SourcePath) + "staging\AideLink"

[Setup]
AppId={{7C0C8E47-9E7C-4B1D-9E9E-2B2DBA7E1A01}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
LicenseFile=..\LICENSE
InfoBeforeFile=..\docs\release\PRIVACY_DRAFT.md
DefaultDirName={localappdata}\AideLink
DefaultGroupName={#MyAppName}
OutputDir=output
OutputBaseFilename=AideLink-Setup
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=lowest
; ---- 平台门禁 --------------------------------------------------------
; 内置 Runtime 是 CPython 3.12.10 win_amd64，只在 64 位 Windows 上受支持。
; ArchitecturesAllowed 的 x64compatible 同时匹配 x64 与 ARM64(x64 模拟)，
; 因此用 "and not arm64" 显式拒绝 ARM64（含 x64 模拟运行）：本轮不承诺 ARM 支持。
; MinVersion=10.0 表示仅支持 Windows 10 及以上 64 位系统。
ArchitecturesAllowed=x64compatible and not arm64
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
; --------------------------------------------------------------------
UninstallDisplayName={#MyAppName}
; AideLink runs several Python child processes; PrepareToInstall below stops
; only this installation instead of asking Inno to close unrelated apps.
CloseApplications=no
RestartApplications=no

[Files]
Source: "{#StagingDir}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion
Source: "AideLink.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
; Do not route user-visible launches through wscript/VBS.  Security products
; commonly flag a hidden script that immediately starts background processes.
Name: "{group}\AideLink"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\server\start_services.py"""; WorkingDir: "{app}\server"; IconFilename: "{app}\AideLink.ico"
Name: "{userdesktop}\AideLink"; Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\server\start_services.py"""; WorkingDir: "{app}\server"; IconFilename: "{app}\AideLink.ico"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"

[Run]
; Keep first launch user-initiated.  AideLink can later be enabled from the
; tray menu as a visible logon task if the user wants it at every sign-in.
Filename: "{app}\runtime\pythonw.exe"; Parameters: """{app}\server\start_services.py"""; WorkingDir: "{app}\server"; Description: "安装后启动 AideLink"; Flags: nowait postinstall skipifsilent unchecked

[UninstallRun]
Filename: "{app}\runtime\python.exe"; Parameters: "{code:UninstallStopParameters}"; WorkingDir: "{app}\server"; RunOnceId: "StopAideLink"; Flags: runhidden waituntilterminated

[UninstallDelete]
; User data is kept outside the program tree. Old releases' untracked state
; also stays intact; never recursively delete the whole application directory.
Type: filesandordirs; Name: "{app}\runtime"
Type: filesandordirs; Name: "{app}\server\__pycache__"
Type: filesandordirs; Name: "{app}\server\routes\__pycache__"

[Code]
var
  PurgeUserData: Boolean;

function InitializeUninstall(): Boolean;
begin
  PurgeUserData := ExpandConstant('{param:PURGEUSERDATA|0}') = '1';
  if not UninstallSilent then
    PurgeUserData := MsgBox('是否同时清除本安装的全部用户数据？包括配置、设备配对、聊天记录、附件及任务工作副本。已配置的外部项目文件夹不受影响。选择“否”会保留数据，方便重装后继续使用。',
      mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
  Result := True;
end;

function UninstallStopParameters(Param: String): String;
begin
  Result := '"' + ExpandConstant('{app}\server\stop_manager.py') + '" --all --force --cleanup-startup';
  if PurgeUserData then
    Result := Result + ' --purge-user-data';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  StopExe, StopParams: String;
  StopResult: Integer;
begin
  Result := '';
  StopExe := ExpandConstant('{app}\runtime\python.exe');
  StopParams := '"' + ExpandConstant('{app}\server\stop_manager.py') + '" --all --force';
  if FileExists(StopExe) and FileExists(ExpandConstant('{app}\server\stop_manager.py')) then
  begin
    Exec(StopExe, StopParams, ExpandConstant('{app}\server'), SW_HIDE, ewWaitUntilTerminated, StopResult);
    Sleep(1000);
  end;
end;
