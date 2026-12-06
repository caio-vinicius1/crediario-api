@echo off
chcp 65001 >nul
cd /d "%~dp0"
py -3.12 publicar_atualizacao.py
if errorlevel 1 pause
