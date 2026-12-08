; ---------------------------------------------------------------------------
;  Iris - Windows installer (Inno Setup 6: https://jrsoftware.org/isinfo.php)
;  Build: open this file in Inno Setup and press Compile, or run  ISCC iris.iss
;  Output: dist\Iris-Setup-<version>.exe
;
;  Installs for the current user (no admin rights), adds the `iris` command to
;  PATH, and uninstalls without leaving anything behind (files, settings,
;  downloaded AI models, PATH entry).
; ---------------------------------------------------------------------------

#define AppName "Iris"
#define AppRepo "CrawlingWharf90/Iris"
#define AppPublisher "CrawlingWharf90"
; the version comes from the VERSION file (no extension) next to this script
#define VersionPath AddBackslash(SourcePath) + "VERSION"
#if !FileExists(VersionPath)
  #error The VERSION file was not found next to iris.iss (check it is not named VERSION.txt)
#endif
#define VersionFile FileOpen(VersionPath)
#define AppVersion Trim(FileRead(VersionFile))
#expr FileClose(VersionFile)
#if AppVersion == ""
  #error The VERSION file is empty: put the version in it, e.g. 1.4.0
#endif

[Setup]
; Never change the AppId: updates and the uninstaller find Iris through it.
AppId={{8F3C2B1A-6D4E-4F7A-9B1C-2E5D7A9C4F10}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL=https://github.com/{#AppRepo}
AppSupportURL=https://github.com/{#AppRepo}/issues
AppUpdatesURL=https://github.com/{#AppRepo}/releases
DefaultDirName={localappdata}\Programs\{#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ChangesEnvironment=yes
OutputDir=dist
OutputBaseFilename=Iris-Setup-{#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
UninstallDisplayName={#AppName}
CloseApplications=yes

[Files]
; The whole project, minus development leftovers (environments, caches, build output).
Source: "*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs; \
  Excludes: "\.git\*,\.github\*,\.venv\*,\venv\*,__pycache__\*,*.pyc,\dist\*,\build\*,\Output\*,*.egg-info\*,\.idea\*,\.vscode\*,\.update_backup\*,\.python,\.install.json,*.iss"

[Run]
Filename: "{cmd}"; Parameters: "/k """"{app}\bin\iris.cmd"" -init"""; WorkingDir: "{app}"; \
  Description: "Set up Iris now (downloads PyTorch and the AI libraries, several GB)"; \
  Flags: postinstall nowait skipifsilent

[UninstallRun]
; Removes the AI models Iris downloaded and its settings, before the files go.
Filename: "{app}\.venv\Scripts\python.exe"; Parameters: """{app}\iris_manager.py"" purge --yes {code:KeepModelsArg}"; \
  WorkingDir: "{app}"; Flags: runhidden waituntilterminated; Check: ShouldPurge; RunOnceId: "IrisPurge"

[UninstallDelete]
; Everything created after installation: .venv, .python, caches, settings.
Type: filesandordirs; Name: "{app}"
Type: filesandordirs; Name: "{userappdata}\Iris"

[Messages]
FinishedLabel=Iris is installed.%n%nOpen a NEW terminal (so it sees the updated PATH) and run:%n%n    iris --launch%n    iris -init%n%nThe second command installs PyTorch and the AI libraries.

[Code]
const
  EnvKey = 'Environment';

var
  PythonExe: String;
  KeepModels: Boolean;

{ ---------------------------------------------------------------- Python }
{ Runs  <Exe> <Prefix>-c "..."  and returns the path of a Python >= 3.10, or ''.
  The output goes through a temporary file, which works on every Inno Setup 6 version. }
function ProbePython(const Exe, Prefix: String): String;
var
  Code, I: Integer;
  OutFile, Line: String;
  Lines: TArrayOfString;
begin
  Result := '';
  OutFile := ExpandConstant('{tmp}\iris_python.txt');
  DeleteFile(OutFile);
  try
    if Exec(ExpandConstant('{cmd}'),
         '/C ' + Exe + ' ' + Prefix +
         '-c "import sys; print(sys.executable if sys.version_info >= (3, 10) else '''')" > "' +
         OutFile + '" 2>nul',
         '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0) and
       LoadStringsFromFile(OutFile, Lines) then
      for I := 0 to GetArrayLength(Lines) - 1 do
      begin
        Line := Trim(Lines[I]);
        if (Line <> '') and FileExists(Line) then
          Result := Line;
      end;
  except
    Result := '';
  end;
end;

function FindPython(): String;
begin
  Result := ProbePython('py.exe', '-3 ');
  if Result = '' then Result := ProbePython('python.exe', '');
  if Result = '' then Result := ProbePython('python3.exe', '');
end;

function InitializeSetup(): Boolean;
var
  ErrorCode: Integer;
begin
  Result := True;
  PythonExe := FindPython();
  if PythonExe = '' then
  begin
    if MsgBox('Iris needs Python 3.10 or newer, and none was found.' + #13#10#13#10 +
              'Install it from python.org (tick "Add python.exe to PATH"), then run this installer again.' + #13#10#13#10 +
              'Open the Python download page now?', mbConfirmation, MB_YESNO) = IDYES then
      ShellExec('open', 'https://www.python.org/downloads/windows/', '', '', SW_SHOWNORMAL, ewNoWait, ErrorCode);
    Result := False;
  end;
end;

{ ---------------------------------------------------------------- PATH }
function SameDir(const A, B: String): Boolean;
begin
  Result := CompareText(RemoveBackslashUnlessRoot(Trim(A)), RemoveBackslashUnlessRoot(Trim(B))) = 0;
end;

procedure AddToPath(const Dir: String);
var
  Paths, Rest, Part: String;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, EnvKey, 'Path', Paths) then Paths := '';
  Rest := Paths;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then begin Part := Rest; Rest := ''; end
    else begin Part := Copy(Rest, 1, P - 1); Delete(Rest, 1, P); end;
    if SameDir(Part, Dir) then Exit;                    { already there }
  end;
  if (Paths <> '') and (Paths[Length(Paths)] <> ';') then Paths := Paths + ';';
  RegWriteExpandStringValue(HKCU, EnvKey, 'Path', Paths + Dir);
end;

procedure RemoveFromPath(const Dir: String);
var
  Paths, Rest, Part, Kept: String;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, EnvKey, 'Path', Paths) then Exit;
  Rest := Paths;
  Kept := '';
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then begin Part := Rest; Rest := ''; end
    else begin Part := Copy(Rest, 1, P - 1); Delete(Rest, 1, P); end;
    if (Part <> '') and not SameDir(Part, Dir) then
    begin
      if Kept <> '' then Kept := Kept + ';';
      Kept := Kept + Part;
    end;
  end;
  RegWriteExpandStringValue(HKCU, EnvKey, 'Path', Kept);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    { the launcher and the manager use this Python to create the environment }
    SaveStringToFile(ExpandConstant('{app}\.python'), PythonExe, False);
    AddToPath(ExpandConstant('{app}\bin'));
  end;
end;

{ ---------------------------------------------------------------- uninstall }
function InitializeUninstall(): Boolean;
begin
  Result := True;
  { `iris --uninstall` asks this itself and passes /IRISPURGED=yes }
  KeepModels := False;
  if not UninstallSilent() then
    KeepModels := MsgBox('Also delete the AI models Iris downloaded?' + #13#10#13#10 +
                         'They can take tens of GB. They are stored in the shared Hugging Face cache, ' +
                         'so other apps using the same models would download them again.',
                         mbConfirmation, MB_YESNO) = IDNO;
end;

function ShouldPurge(): Boolean;
var
  Purged: String;
begin
  try
    Purged := ExpandConstant('{param:IRISPURGED|no}');
  except
    Purged := 'no';
  end;
  Result := FileExists(ExpandConstant('{app}\.venv\Scripts\python.exe')) and (CompareText(Purged, 'yes') <> 0);
end;

function KeepModelsArg(Param: String): String;
begin
  if KeepModels then Result := '--keep-models' else Result := '';
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveFromPath(ExpandConstant('{app}\bin'));
end;
