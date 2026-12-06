; Windows installer for Papiro PDF (Inno Setup 6). Called Lector-PDF until 1.2.0.
; Built by GitHub Actions:  ISCC /DAppVersion=0.1.0 packaging\instalador.iss
; Installs for the current user only, so it never asks for administrator rights.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{6F6C2C0B-8B0E-4B6E-9C39-5D2A1C7E4F10}
AppName=Papiro PDF
AppVersion={#AppVersion}
AppPublisher=Papiro PDF
AppPublisherURL=https://github.com/Lehendakari02/Papiro-PDF
DefaultDirName={localappdata}\Programs\Papiro-PDF
DefaultGroupName=Papiro PDF
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
LicenseFile=..\LICENSE
OutputDir=..\dist
OutputBaseFilename=Papiro-PDF-instalador
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=papiro-pdf.ico
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\Papiro-PDF.exe
; The program is offered for PDFs ("Abrir con", default programs): see [Registry].
ChangesAssociations=yes

; In the language of Windows: Spanish, Catalan or English. Inno Setup has no
; official Basque or Galician: there it asks which language (task R.7).
ShowLanguageDialog=auto
LanguageDetectionMethod=uilanguage

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "catalan"; MessagesFile: "compiler:Languages\Catalan.isl"

[CustomMessages]
english.PdfDocument=PDF document
spanish.PdfDocument=Documento PDF
catalan.PdfDocument=Document PDF
english.AppDescription=Read, annotate, fill in and sign your PDFs. Everything stays on your computer.
spanish.AppDescription=Lee, anota, rellena y firma tus PDF. Todo se queda en tu ordenador.
catalan.AppDescription=Llegeix, anota, emplena i signa els teus PDF. Tot es queda al teu ordinador.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
; portable.txt is excluded on purpose: the installed version keeps its data in
; the user's application data folder.
Source: "..\dist\Papiro-PDF\*"; DestDir: "{app}"; Excludes: "portable.txt"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Papiro PDF"; Filename: "{app}\Papiro-PDF.exe"
Name: "{autodesktop}\Papiro PDF"; Filename: "{app}\Papiro-PDF.exe"; Tasks: desktopicon

[Registry]
; Offers the program to Windows for PDFs, for this user only. It does not make
; itself the default program: Windows asks the user. Keep these lines the same as
; app/core/file_association.py (a test compares them).
Root: HKA; Subkey: "Software\Classes\LectorPDF.Documento"; ValueType: string; ValueData: "{cm:PdfDocument}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\LectorPDF.Documento\DefaultIcon"; ValueType: string; ValueData: """{app}\documento-pdf.ico"""
Root: HKA; Subkey: "Software\Classes\LectorPDF.Documento\shell\open\command"; ValueType: string; ValueData: """{app}\Papiro-PDF.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\.pdf\OpenWithProgids"; ValueType: string; ValueName: "LectorPDF.Documento"; ValueData: ""; Flags: uninsdeletevalue
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe"; ValueType: string; ValueName: "FriendlyAppName"; ValueData: "Papiro PDF"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\shell\open\command"; ValueType: string; ValueData: """{app}\Papiro-PDF.exe"" ""%1"""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".pdf"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".docx"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".doc"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".xlsx"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".xls"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".pptx"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".ppt"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".odt"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".rtf"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".epub"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".mobi"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".fb2"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".xps"; ValueData: ""
Root: HKA; Subkey: "Software\Classes\Applications\Papiro-PDF.exe\SupportedTypes"; ValueType: string; ValueName: ".oxps"; ValueData: ""
Root: HKA; Subkey: "Software\Papiro-PDF\Capabilities"; ValueType: string; ValueName: "ApplicationName"; ValueData: "Papiro PDF"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Papiro-PDF\Capabilities"; ValueType: string; ValueName: "ApplicationDescription"; ValueData: "{cm:AppDescription}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Papiro-PDF\Capabilities\FileAssociations"; ValueType: string; ValueName: ".pdf"; ValueData: "LectorPDF.Documento"
Root: HKA; Subkey: "Software\RegisteredApplications"; ValueType: string; ValueName: "Papiro PDF"; ValueData: "Software\Papiro-PDF\Capabilities"; Flags: uninsdeletevalue

; Versions called Lector-PDF (until 1.1.1) wrote these; they are removed so that
; Windows does not offer the program twice. Written as HKCU (the same place as
; HKA here) to keep them apart from the lines above. LectorPDF.Documento stays:
; see app/core/file_association.py.
Root: HKCU; Subkey: "Software\Classes\Applications\Lector-PDF.exe"; ValueType: none; Flags: deletekey
Root: HKCU; Subkey: "Software\Lector-PDF"; ValueType: none; Flags: deletekey
Root: HKCU; Subkey: "Software\RegisteredApplications"; ValueType: none; ValueName: "Lector-PDF"; Flags: deletevalue

[InstallDelete]
; The shortcuts of the versions called Lector-PDF.
Type: filesandordirs; Name: "{userprograms}\Lector-PDF"
Type: files; Name: "{userdesktop}\Lector-PDF.lnk"

[Run]
; After a one-click update (the program runs the installer with /RELAUNCH=1).
Filename: "{app}\Papiro-PDF.exe"; Flags: nowait; Check: RelaunchWanted
Filename: "{app}\Papiro-PDF.exe"; Description: "{cm:LaunchProgram,Papiro PDF}"; Flags: nowait postinstall skipifsilent

[Code]
// The program holds this mutex while it runs (app/core/updates.py). During a
// one-click update the installer is started just before the program closes:
// wait for it to be gone (30 seconds at most) so that no file is in use.
function InitializeSetup(): Boolean;
var
  Waited: Integer;
begin
  Waited := 0;
  while CheckForMutexes('PapiroPDF-6F6C2C0B-en-marcha,LectorPDF-6F6C2C0B-en-marcha') and (Waited < 150) do
  begin
    Sleep(200);
    Waited := Waited + 1;
  end;
  Result := True;
end;

// Versions called Lector-PDF were installed in "...\Programs\Lector-PDF". The
// update goes to "...\Programs\Papiro-PDF" instead, and the old folder (only
// the program: the user's data are elsewhere) is removed once all went well.
var
  OldFolder: String;

procedure InitializeWizard();
var
  Previous: String;
begin
  Previous := RemoveBackslashUnlessRoot(WizardForm.DirEdit.Text);
  if CompareText(ExtractFileName(Previous), 'Lector-PDF') = 0 then
  begin
    OldFolder := Previous;
    WizardForm.DirEdit.Text := ExpandConstant('{localappdata}\Programs\Papiro-PDF');
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (OldFolder <> '') and
     (CompareText(OldFolder, RemoveBackslashUnlessRoot(ExpandConstant('{app}'))) <> 0) and
     FileExists(AddBackslash(OldFolder) + 'Lector-PDF.exe') then
    DelTree(OldFolder, True, True, True);
end;

function RelaunchWanted(): Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;
