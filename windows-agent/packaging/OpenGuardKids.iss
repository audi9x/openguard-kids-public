#define AppVersion "0.1.0"

[Setup]
AppId={{6B70D1A5-BDA1-4CC7-972D-DC584CDB3B5F}
AppName=OpenGuard Kids
AppVersion={#AppVersion}
AppPublisher=OpenGuard Kids Project
AppPublisherURL=https://mmt-ogk.vercel.app
AppSupportURL=https://mmt-ogk.vercel.app
DefaultDirName={autopf}\OpenGuardKids
DisableDirPage=yes
DefaultGroupName=OpenGuard Kids
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible and not arm64
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
PrivilegesRequired=admin
OutputDir=..\dist\{#AppVersion}
OutputBaseFilename=OpenGuardKids-Setup
SetupIconFile=openguard.ico
UninstallDisplayIcon={app}\OpenGuardKids.exe
VersionInfoVersion=0.1.0.0
VersionInfoDescription=OpenGuard Kids Windows Agent Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
WizardSizePercent=110
CloseApplications=no
RestartApplications=no
Uninstallable=yes
SignedUninstaller=no
AppMutex=Global\OpenGuardKidsSetup
InfoBeforeFile=install-information.txt

[Languages]
Name: "vietnamese"; MessagesFile: "compiler:Default.isl,Vietnamese.isl"

[Dirs]
Name: "{app}"; Permissions: users-readexec

[Files]
Source: "..\.build\frozen\OpenGuardKids\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Registry]
Root: HKLM; Subkey: "SOFTWARE\OpenGuardKids"; ValueType: string; ValueName: "InstallPath"; ValueData: "{app}"; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKLM; Subkey: "SOFTWARE\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "OpenGuardKids"; ValueData: """{app}\OpenGuardKids.exe"" --autostart"; Flags: uninsdeletevalue

[Icons]
Name: "{group}\OpenGuard Kids"; Filename: "{app}\OpenGuardKids.exe"; WorkingDir: "{app}"
Name: "{group}\Cấu hình và khôi phục DNS"; Filename: "{app}\OpenGuardKids.exe"; Parameters: "network-settings"; WorkingDir: "{app}"
Name: "{group}\Gỡ OpenGuard Kids"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\OpenGuardKids.exe"; Description: "Mở OpenGuard Kids trong tài khoản Windows chuẩn của trẻ"; Flags: postinstall nowait skipifsilent runasoriginaluser; Check: ShouldLaunch

[Code]
function ShouldLaunch: Boolean;
begin
  Result := ExpandConstant('{param:SKIPLAUNCH|0}') <> '1';
end;

function InitializeSetup: Boolean;
begin
  Result := not FileExists(ExpandConstant('{autopf}\OpenGuardKids\OpenGuardKidsAdmin.exe'));
  if not Result then
    SuppressibleMsgBox('Đã có OpenGuard Kids trên máy. Hãy dùng trình gỡ cài đặt hiện có trước; không ghi đè liên kết thiết bị hoặc cấu hình DNS.', mbError, MB_OK, IDOK);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  if CurStep = ssPostInstall then begin
    if not Exec(ExpandConstant('{app}\OpenGuardKidsAdmin.exe'), 'post-install', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
      RaiseException('Chưa chuẩn bị được Windows Service. Không bật DNS hoặc giám sát.');
    if ResultCode <> 0 then
      RaiseException('Cài đặt Service/cache chưa thành công. Không bật DNS. Kiểm tra quyền Administrator và nhật ký cài đặt.');
  end;
end;

function InitializeUninstall: Boolean;
var
  ResultCode: Integer;
begin
  Result := Exec(ExpandConstant('{app}\OpenGuardKidsAdmin.exe'), 'uninstall', ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode);
  if Result then
    Result := ResultCode = 0;
  if not Result then
    SuppressibleMsgBox('Chưa dừng hoặc khôi phục DNS thành công. Trình gỡ giữ nguyên các tệp để tránh làm mất mạng. Hãy mở mục Cấu hình và khôi phục DNS hoặc chạy dns-restore bằng quyền Administrator, rồi thử gỡ lại.', mbError, MB_OK, IDOK);
end;
