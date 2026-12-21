#ifndef AppVersion
#define AppVersion "1.0.3"
#endif
#ifndef SourceDir
#define SourceDir "dist\Snapline"
#endif
#ifndef OutputDir
#define OutputDir "release"
#endif

[Setup]
AppId={{8A8F0A23-7E2A-4D13-9F4E-570D77957D37}
AppName=Snapline
AppVersion={#AppVersion}
AppPublisher=Snapline
DefaultDirName={localappdata}\Programs\Snapline
DefaultGroupName=Snapline
UninstallDisplayName=Snapline
UninstallDisplayIcon={app}\Snapline.exe
SetupIconFile=Snapline.ico
OutputDir={#OutputDir}
OutputBaseFilename=Snapline-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
CloseApplications=yes
RestartApplications=no
VersionInfoVersion={#AppVersion}
VersionInfoProductName=Snapline
VersionInfoDescription=Snapline Screenshot Utility Installer
VersionInfoCompany=Snapline

[Languages]
Name: "korean"; MessagesFile: "compiler:Languages\Korean.isl"

[Tasks]
Name: "desktopicon"; Description: "바탕 화면에 바로가기 만들기"; GroupDescription: "추가 바로가기:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "Snapline.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{autoprograms}\Snapline"; Filename: "{app}\Snapline.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\Snapline"; Filename: "{app}\Snapline.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\Snapline.exe"; Description: "Snapline 실행 (알림 영역에서 시작)"; Flags: postinstall nowait skipifsilent

[Code]
var
  DeleteUpdateTemp: Boolean;
  UpdateTempDir: String;

function InitializeUninstall: Boolean;
var
  TempRoot: String;
begin
  Result := True;
  DeleteUpdateTemp := False;
  TempRoot := GetEnv('TMP');
  if not DirExists(TempRoot) then TempRoot := GetEnv('TEMP');
  if (TempRoot = '') or (ExtractFileDrive(TempRoot) = '') then Exit;
  UpdateTempDir := AddBackslash(TempRoot) + 'Snapline-updates';
  if DirExists(UpdateTempDir) and not UninstallSilent then
    DeleteUpdateTemp := MsgBox('Snapline 업데이트 임시 파일도 삭제할까요?' + #13#10 +
      '저장한 스크린샷과 설정은 유지됩니다.', mbConfirmation, MB_YESNO) = IDYES;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DeleteUpdateTemp and DirExists(UpdateTempDir) then
    if not DelTree(UpdateTempDir, True, True, True) then
      MsgBox('업데이트 임시 파일 일부를 삭제하지 못했습니다.', mbInformation, MB_OK);
end;
