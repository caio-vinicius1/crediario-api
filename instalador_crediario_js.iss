; Script do Inno Setup para JS ARAÚJO LTDA - Sistema de Gestão

#define MyAppName "Crediario JS Araujo LTDA"
#define MyAppVersion "1.6.8"
#define MyAppPublisher "JS ARAÚJO LTDA"
#define MyAppExeName "CrediarioJS.exe"
#define DistDir "dist"

[Setup]
AppId={{8C7E2B4A-5D3F-4B91-A6E2-1F9D4C8B7A3E}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
AllowNoIcons=yes
PrivilegesRequired=admin
OutputDir=output_instalador
OutputBaseFilename=Instalador_Crediario_JS
Compression=lzma
SolidCompression=yes
WizardStyle=modern
SetupIconFile=icone.ico
CloseApplications=no

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na &Área de Trabalho"; GroupDescription: "Atalhos adicionais:"; Flags: checkedonce

[Files]
Source: "{#DistDir}\CrediarioJS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "index.html"; DestDir: "{app}"; Flags: ignoreversion
Source: "icones\*"; DestDir: "{app}\icones"; Flags: ignoreversion
Source: "{#DistDir}\crediario.db"; DestDir: "{app}"; Flags: onlyifdoesntexist skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; AppUserModelID: "JSAraujo.CrediarioJS"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon; AppUserModelID: "JSAraujo.CrediarioJS"

[Run]
Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Description: "Iniciar {#MyAppName} agora"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Flags: nowait; Check: WizardSilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM {#MyAppExeName}"; Flags: runhidden; RunOnceId: "EncerrarCrediarioJS"

[Code]
// O programa roda sem janela própria (a janela é do Edge), então o Windows não consegue fechá-lo sozinho.
// Encerramos o processo antes de atualizar os arquivos (os dados ficam no banco e nos backups automáticos).
procedure EncerrarPrograma();
var
  ResultCode: Integer;
begin
  Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /T /IM {#MyAppExeName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  // fecha também a janela do Edge do programa (só a que usa a pasta do sistema; não mexe nos outros Edge)
  Exec('powershell.exe', '-NoProfile -WindowStyle Hidden -Command "Get-CimInstance Win32_Process -Filter ""Name=''msedge.exe''"" | Where-Object { $_.CommandLine -like ''*CrediarioJS\edge_perfil*'' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(1200);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  EncerrarPrograma();
  Result := '';
end;
