#define AppVersion "0.1.8"
#ifndef PayloadDirectory
#define PayloadDirectory "..\.build\frozen\OpenGuardKids"
#endif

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
UsePreviousTasks=no
ArchitecturesAllowed=x64compatible and not arm64
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
PrivilegesRequired=admin
OutputDir=..\dist\{#AppVersion}
OutputBaseFilename=OpenGuardKids-Setup
SetupIconFile=openguard.ico
UninstallDisplayIcon={app}\OpenGuardKids.exe
VersionInfoVersion=0.1.8.0
VersionInfoDescription=OpenGuard Kids Windows Agent Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
WizardSizePercent=110
CloseApplications=no
RestartApplications=no
Uninstallable=yes
UninstallLogMode=append
SetupLogging=yes
UninstallLogging=yes
SignedUninstaller=no
AppMutex=Global\OpenGuardKidsSetup
InfoBeforeFile=install-information.txt

[Languages]
Name: "vietnamese"; MessagesFile: "compiler:Default.isl,Vietnamese.isl"

[Dirs]
Name: "{app}"; Permissions: users-readexec

[Files]
Source: "{#PayloadDirectory}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Registry]
Root: HKLM; Subkey: "SOFTWARE\OpenGuardKids"; ValueType: string; ValueName: "InstallPath"; ValueData: "{app}"; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKLM; Subkey: "SOFTWARE\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "OpenGuardKids"; ValueData: """{app}\OpenGuardKids.exe"" --autostart"; Flags: uninsdeletevalue

[Icons]
Name: "{commondesktop}\OpenGuard Kids"; Filename: "{app}\OpenGuardKids.exe"; Parameters: "--open-ui"; WorkingDir: "{app}"
Name: "{group}\OpenGuard Kids"; Filename: "{app}\OpenGuardKids.exe"; Parameters: "--open-ui"; WorkingDir: "{app}"
Name: "{group}\Gỡ OpenGuard Kids"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\OpenGuardKids.exe"; Parameters: "--setup-open-ui"; Description: "Mở giao diện OpenGuard Kids"; Flags: postinstall nowait skipifsilent runasoriginaluser; Check: ShouldLaunch

[Code]
var
  UpgradePrepared: Boolean;
  UpgradeStarted: Boolean;
  InstallationCommitted: Boolean;
  StagedAdmin: String;
  TemporaryDirectoryPins: array of THandle;

function ConvertStringSecurityDescriptorToSecurityDescriptor(S: String; Revision: Cardinal; var Descriptor: NativeUInt; Size: NativeUInt): Boolean;
  external 'ConvertStringSecurityDescriptorToSecurityDescriptorW@advapi32.dll stdcall';
function SetFileSecurity(FileName: String; SecurityInformation: Cardinal; Descriptor: NativeUInt): Boolean;
  external 'SetFileSecurityW@advapi32.dll stdcall';
function LocalFree(Memory: NativeUInt): NativeUInt;
  external 'LocalFree@kernel32.dll stdcall';
function CreateFile(FileName: String; DesiredAccess, ShareMode: Cardinal; SecurityAttributes: NativeUInt; CreationDisposition, FlagsAndAttributes: Cardinal; TemplateFile: THandle): THandle;
  external 'CreateFileW@kernel32.dll stdcall';
function GetFileAttributes(FileName: String): Cardinal;
  external 'GetFileAttributesW@kernel32.dll stdcall';
function CloseHandle(Handle: THandle): Boolean;
  external 'CloseHandle@kernel32.dll stdcall';

procedure ReleaseTemporaryDirectoryPins;
var
  Index: Integer;
begin
  for Index := GetArrayLength(TemporaryDirectoryPins) - 1 downto 0 do
    CloseHandle(TemporaryDirectoryPins[Index]);
  SetArrayLength(TemporaryDirectoryPins, 0);
end;

procedure PinDirectoryChain(Directory: String);
var
  Parent: String;
  Handle: THandle;
  Attributes: Cardinal;
  Count: Integer;
begin
  Parent := ExtractFileDir(Directory);
  if (Parent <> '') and (CompareText(Parent, Directory) <> 0) then
    PinDirectoryChain(Parent);
  { Read/list directory, share read/write but NEVER share delete. OPEN_REPARSE_POINT
    avoids following a swapped junction. Pin ancestors first so a writable
    parent cannot rename/replace a previously secured child path. }
  Handle := CreateFile(Directory, $80000000, $3, 0, 3, $02200000, 0);
  if Handle = THandle(-1) then
    RaiseException('Chưa ghim được đường dẫn bộ nâng cấp an toàn; chưa chạy thành phần quản trị.');
  Count := GetArrayLength(TemporaryDirectoryPins);
  SetArrayLength(TemporaryDirectoryPins, Count + 1);
  TemporaryDirectoryPins[Count] := Handle;
  Attributes := GetFileAttributes(Directory);
  if (Attributes = $FFFFFFFF) or ((Attributes and $10) = 0) or ((Attributes and $400) <> 0) then
    RaiseException('Thư mục tạm bị chuyển hướng hoặc không hợp lệ. Chưa chạy thành phần quản trị.');
end;

procedure ProtectTemporaryPayload;
var
  Descriptor: NativeUInt;
begin
  if GetArrayLength(TemporaryDirectoryPins) = 0 then
    PinDirectoryChain(ExpandConstant('{tmp}'));
  Descriptor := 0;
  { A credential-prompt UAC launch may originate in a standard user's temp.
    Protect owner and DACL BEFORE extraction/execution, including inherited
    access on the extracted children. Do not execute user-writable helpers. }
  if not ConvertStringSecurityDescriptorToSecurityDescriptor('O:BAG:BAD:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)', 1, Descriptor, 0) then
    RaiseException('Chưa tạo được ACL an toàn cho bộ nâng cấp. Chưa thay đổi bản Agent hiện có.');
  try
    if not SetFileSecurity(ExpandConstant('{tmp}'), $80000005, Descriptor) then
      RaiseException('Chưa bảo vệ được bộ nâng cấp bằng quyền Administrator. Chưa thay đổi bản Agent hiện có.');
  finally
    LocalFree(Descriptor);
  end;
end;

function RunAdmin(Admin, Parameters, ResultName: String; var Detail: String): Boolean;
var
  ResultCode: Integer;
  ResultPath: String;
  Contents: AnsiString;
begin
  ResultCode := 0;
  ResultPath := ExpandConstant('{tmp}\') + ResultName;
  DeleteFile(ResultPath);
  Result := Exec(Admin, Parameters + ' --result-file "' + ResultPath + '"', ExtractFileDir(Admin), SW_HIDE, ewWaitUntilTerminated, ResultCode);
  if Result then Result := ResultCode = 0;
  Detail := '';
  if LoadStringFromFile(ResultPath, Contents) then Detail := UTF8Decode(Contents);
  if not Result and (Detail = '') then
    Detail := 'Chưa chạy được thành phần quản trị (mã ' + IntToStr(ResultCode) + '). Các tệp cần phục hồi được giữ nguyên.';
end;

function ShouldLaunch: Boolean;
begin
  Result := InstallationCommitted and (ExpandConstant('{param:SKIPLAUNCH|0}') <> '1');
end;

function InitializeSetup: Boolean;
begin
  Result := True;
  UpgradePrepared := False;
  UpgradeStarted := False;
  InstallationCommitted := False;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Detail: String;
begin
  Result := '';
  if UpgradePrepared then Exit;
  if FileExists(ExpandConstant('{app}\OpenGuardKidsAdmin.exe')) or
     FileExists(ExpandConstant('{commonappdata}\OpenGuardKids\upgrade-backup-0.1.1\state.json')) then begin
    ProtectTemporaryPayload;
    (* Inno preserves the literal application-constant subdirectory during
       extraction; this is the NEW version, never the old uninstaller. *)
    ExtractTemporaryFiles('{app}\*');
    StagedAdmin := ExpandConstant('{tmp}\') + '{app}\OpenGuardKidsAdmin.exe';
    UpgradeStarted := True;
    UpgradePrepared := RunAdmin(StagedAdmin, 'upgrade-prepare --installation-root "' + ExpandConstant('{app}') + '"', 'upgrade-prepare.txt', Detail);
    if not UpgradePrepared then
      Result := Detail + #13#10 + 'Bộ cài sẽ tự thử phục hồi bản hiện có khi đóng. Không cần gỡ bản cũ.';
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Detail: String;
begin
  if CurStep = ssPostInstall then begin
    if not RunAdmin(ExpandConstant('{app}\OpenGuardKidsAdmin.exe'), 'post-install', 'post-install.txt', Detail) then
      RaiseException(Detail + #13#10 + 'Bộ cài sẽ tự phục hồi từ bản sao được bảo vệ. Liên kết và cache được giữ lại.');
    InstallationCommitted := True;
    { Retire the exact shortcut from the former opt-in DNS setup only after commit. }
    DeleteFile(ExpandConstant('{group}\Cấu hình và khôi phục DNS.lnk'));
  end;
end;

procedure DeinitializeSetup;
var
  Detail: String;
begin
  try
    if UpgradeStarted and not InstallationCommitted and FileExists(StagedAdmin) then begin
      if not RunAdmin(StagedAdmin, 'upgrade-rollback --installation-root "' + ExpandConstant('{app}') + '"', 'upgrade-rollback.txt', Detail) then
        SuppressibleMsgBox(Detail + #13#10 + 'Bản phục hồi được giữ trong ProgramData\OpenGuardKids. Chạy lại bộ cài để phục hồi; không xóa thư mục này.', mbError, MB_OK, IDOK);
    end;
  finally
    ReleaseTemporaryDirectoryPins;
  end;
end;

procedure DeinitializeUninstall;
begin
  ReleaseTemporaryDirectoryPins;
end;

function InitializeUninstall: Boolean;
var
  Detail: String;
  Choice: Integer;
begin
  { PrivilegesRequired=admin is also embedded in the generated uninstaller;
    Installed apps invokes it through Windows' normal UAC elevation. }
  ProtectTemporaryPayload;
  repeat
    Result := RunAdmin(ExpandConstant('{app}\OpenGuardKidsAdmin.exe'), 'uninstall', 'uninstall.txt', Detail);
    if Result then Exit;
    Choice := SuppressibleMsgBox(Detail + #13#10 + 'Chưa xóa thành phần cần phục hồi. Chọn Thử lại để tự kiểm tra và khôi phục DNS, hoặc Hủy để giữ bản cài an toàn.', mbError, MB_RETRYCANCEL, IDCANCEL);
  until Choice <> IDRETRY;
end;
