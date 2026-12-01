; Script do Inno Setup para JS ARAÚJO LTDA - Sistema de Gestão

#define MyAppName "Crediario JS Araujo LTDA"
#define MyAppVersion "1.6.0"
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

[Languages]
Name: "brazilianportuguese"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[Tasks]
Name: "desktopicon"; Description: "Criar atalho na &Área de Trabalho"; GroupDescription: "Atalhos adicionais:"; Flags: checkedonce

[Files]
Source: "{#DistDir}\CrediarioJS\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "index.html"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#DistDir}\crediario.db"; DestDir: "{app}"; Flags: onlyifdoesntexist skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"
Name: "{group}\Desinstalar {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Description: "Iniciar {#MyAppName} agora"; Flags: nowait postinstall skipifsilent