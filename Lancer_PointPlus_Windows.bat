@echo off
chcp 65001 >nul
title TCG Radar - Point Plus
cd /d "%~dp0"

set "PYCMD="
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PYCMD=python"
if defined PYCMD goto :run_app

py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PYCMD=py -3"
if defined PYCMD goto :run_app

echo [!] Python n'est pas installe. Va sur https://www.python.org/downloads/
echo     et coche "Add python.exe to PATH" lors de l'installation.
echo.
pause
exit /b 1

:run_app
%PYCMD% app\windows_setup.py --mode run
echo.
pause
