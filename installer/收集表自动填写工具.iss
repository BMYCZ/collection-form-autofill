; =====================================================================
;  收集表自动填写工具 安装程序（Inno Setup 6）
;  用法：ISCC 编译本文件，产出单文件安装包。
;  功能：安装主程序 + 内置 Tesseract OCR（含 chi_sim）、创建桌面快捷方式、
;        可选创建带调试端口的浏览器快捷方式、支持修复安装与彻底卸载。
; =====================================================================

#define AppName "收集表自动填写工具"
#define AppVersion "1.2.0"
#define AppPublisher "沐风BG4LCN"
#define AppURL "https://github.com/BMYCZ/tencent-doc-autofill"
#define AppExeName "收集表自动填写工具.exe"
#define MyAppId "{{7B1C4A52-9E33-4C8D-9B6A-2F51D0C7A118}"

[Setup]
AppId={#MyAppId}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}/releases
VersionInfoVersion=1.2.0.0
VersionInfoCompany={#AppPublisher}
VersionInfoDescription={#AppName} 安装程序
VersionInfoProductName={#AppName}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
LicenseFile=..\LICENSE
OutputDir=..\installer\output
OutputBaseFilename={#AppName}-安装程序-v{#AppVersion}
SetupIconFile=..\auto_fill.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName} {#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
ArchitecturesAllowed=x64compatible
MinVersion=10.0
; 支持“所有用户 / 仅我”两种安装范围，与常见安装器一致
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog commandline
UsePreviousAppDir=yes
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes
; 安装/卸载时显示“显示细节”里的完整逐条日志
ShowLanguageDialog=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "lang\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: checkedonce
Name: "browserport"; Description: "创建带调试端口的浏览器快捷方式（提升后端输入稳定性，推荐）"; GroupDescription: "附加任务："; Check: HasBrowser

[Files]
; 主程序（PyInstaller 打包产物，内置全部 Python 依赖）
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; 内置 Tesseract OCR：只补缺失文件，用户已装过则不动；只带 chi_sim / eng / osd
Source: "payload\tesseract\*"; DestDir: "{autopf}\Tesseract-OCR"; Flags: ignoreversion onlyifdoesntexist recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"
Name: "{group}\修复安装"; Filename: "{app}\setup-cache\setup.exe"; Parameters: "/REPAIR=1"; WorkingDir: "{app}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon
Name: "{autodesktop}\浏览器（自动填写专用）"; Filename: "{code:GetBrowserExe}"; Parameters: "--remote-debugging-port=9222 --user-data-dir=""{app}\browser-profile"""; WorkingDir: "{app}"; Tasks: browserport; Check: HasBrowser

[Run]
Filename: "{app}\{#AppExeName}"; Description: "立即运行 {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 程序目录里的运行时数据（记忆的标签、界面选项、日志等）一并删掉
Type: filesandordirs; Name: "{app}"

[Code]
var
  BrowserPath: String;
  TesseractPreexisting: Boolean;

{ ---------- 浏览器探测：优先 Edge，其次 Chrome ---------- }
function DetectBrowser(): String;
var
  P: String;
begin
  Result := '';
  P := ExpandConstant('{pf}\Microsoft\Edge\Application\msedge.exe');
  if FileExists(P) then begin Result := P; Exit; end;
  P := ExpandConstant('{pf32}\Microsoft\Edge\Application\msedge.exe');
  if FileExists(P) then begin Result := P; Exit; end;
  P := ExpandConstant('{pf}\Google\Chrome\Application\chrome.exe');
  if FileExists(P) then begin Result := P; Exit; end;
  P := ExpandConstant('{pf32}\Google\Chrome\Application\chrome.exe');
  if FileExists(P) then begin Result := P; Exit; end;
  P := ExpandConstant('{localappdata}\Google\Chrome\Application\chrome.exe');
  if FileExists(P) then begin Result := P; Exit; end;
end;

function HasBrowser(): Boolean;
begin
  Result := BrowserPath <> '';
end;

function GetBrowserExe(Param: String): String;
begin
  Result := BrowserPath;
end;

{ ---------- 修复模式：跳过前面的选项页，直接重装 ---------- }
function IsRepairMode(): Boolean;
begin
  Result := CompareText(ExpandConstant('{param:REPAIR|0}'), '1') = 0;
end;

function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := IsRepairMode() and
            ((PageID = wpLicense) or (PageID = wpSelectDir) or
             (PageID = wpSelectComponents) or (PageID = wpSelectTasks) or
             (PageID = wpSelectProgramGroup) or (PageID = wpReady));
end;

function InitializeSetup(): Boolean;
begin
  BrowserPath := DetectBrowser();
  Result := True;
end;

{ ---------- 内置 OCR 的归属标记：只有我们装的才在卸载时删 ---------- }
procedure CurStepChanged(CurStep: TSetupStep);
var
  Ocrdir: String;
begin
  Ocrdir := ExpandConstant('{autopf}\Tesseract-OCR');
  if CurStep = ssInstall then
  begin
    { 安装前就存在的 Tesseract 不归我们管，卸载时不能删 }
    TesseractPreexisting := FileExists(Ocrdir + '\tesseract.exe');
  end;
  if CurStep = ssPostInstall then
  begin
    { 把安装包自身留一份，供“修复安装”使用 }
    ForceDirectories(ExpandConstant('{app}\setup-cache'));
    CopyFile(ExpandConstant('{srcexe}'), ExpandConstant('{app}\setup-cache\setup.exe'), False);
  end;
  if (CurStep = ssPostInstall) and (not TesseractPreexisting) then
  begin
    if FileExists(Ocrdir + '\tesseract.exe') then
      SaveStringToFile(Ocrdir + '\.af_bundled', 'bundled by {#AppName}', False);
  end;
end;

{ ---------- 卸载：删掉我们装的 OCR 与浏览器调试配置 ---------- }
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Ocrdir: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Ocrdir := ExpandConstant('{autopf}\Tesseract-OCR');
    if FileExists(Ocrdir + '\.af_bundled') then
      DelTree(Ocrdir, True, True, True);
  end;
end;