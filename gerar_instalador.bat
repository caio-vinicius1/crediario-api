@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo ==============================================
echo   Gerando o instalador do Crediario JS 1.6.7
echo ==============================================
echo.
py -3.12 --version >nul 2>&1
if errorlevel 1 (
  echo Python 3.12 nao encontrado. Instale em https://www.python.org/downloads/ e rode de novo.
  goto erro
)
echo [1/4] Instalando as bibliotecas necessarias...
py -3.12 -m pip install --upgrade pip
py -3.12 -m pip install fastapi uvicorn python-dateutil segno pydantic pywebview pyinstaller
if errorlevel 1 goto erro

echo.
echo [2/4] Gerando o programa (PyInstaller)...
if exist build rmdir /s /q build
if exist dist rmdir /s /q dist
py -3.12 -m PyInstaller --noconfirm CrediarioJS.spec
if errorlevel 1 goto erro

echo.
echo [3/4] Copiando o banco LIMPO para o instalador...
copy /y "banco_limpo\crediario.db" "dist\crediario.db"
if errorlevel 1 goto erro

echo.
echo [4/4] Gerando o instalador (Inno Setup)...
set "ISCC="
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 6\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles(x86)%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%ProgramFiles%\Inno Setup 7\ISCC.exe" set "ISCC=%ProgramFiles%\Inno Setup 7\ISCC.exe"
if not defined ISCC if exist "%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 7\ISCC.exe"
if not defined ISCC for /f "delims=" %%I in ('where ISCC.exe 2^>nul') do if not defined ISCC set "ISCC=%%I"
if not defined ISCC for /f "tokens=2*" %%A in ('reg query "HKLM\SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1" /v InstallLocation 2^>nul') do if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"
if not defined ISCC for /f "tokens=2*" %%A in ('reg query "HKCU\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\Inno Setup 6_is1" /v InstallLocation 2^>nul') do if exist "%%B\ISCC.exe" set "ISCC=%%B\ISCC.exe"
if not defined ISCC (
  echo.
  echo Nao encontrei o Inno Setup automaticamente.
  echo Abra a pasta onde ele foi instalado, copie o caminho completo do arquivo ISCC.exe
  echo e cole abaixo. Exemplo: C:\Program Files ^(x86^)\Inno Setup 6\ISCC.exe
  set /p "ISCC=Caminho do ISCC.exe: "
)
set "ISCC=%ISCC:"=%"
if not exist "%ISCC%" (
  echo Arquivo nao encontrado: %ISCC%
  goto erro
)
echo Usando o Inno Setup em: %ISCC%
"%ISCC%" instalador_crediario_js.iss
if errorlevel 1 goto erro

echo.
echo ==============================================
echo  PRONTO! O instalador esta em:
echo  output_instalador\Instalador_Crediario_JS.exe
echo ==============================================
pause
exit /b 0

:erro
echo.
echo *** Ocorreu um erro. Leia as mensagens acima. ***
pause
exit /b 1
