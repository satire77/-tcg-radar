@echo off
chcp 65001 >nul
title Installation TCG Radar - Point Plus
cd /d "%~dp0"

echo ==============================================================
echo   TCG Radar - Installation en tache de fond (Point Plus)
echo ==============================================================
echo.

net session >nul 2>&1
if errorlevel 1 goto :need_admin

set "PYCMD="
python -c "import sys" >nul 2>&1
if not errorlevel 1 set "PYCMD=python"
if defined PYCMD goto :run_setup

py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PYCMD=py -3"
if defined PYCMD goto :run_setup

echo [!] Python n'est pas encore installe sur cette caisse.
echo.
echo 1. Va sur https://www.python.org/downloads/
echo 2. Telecharge et lance l'installateur Python.
echo 3. Coche bien "Add python.exe to PATH" en bas de la 1ere fenetre.
echo 4. Relance ensuite ce fichier en tant qu'administrateur.
echo.
pause
exit /b 1

:need_admin
echo [!] Droits administrateur requis.
echo Fais un clic droit sur ce fichier puis choisis :
echo "Executer en tant qu'administrateur"
echo.
pause
exit /b 1

:run_setup
%PYCMD% app\windows_setup.py --mode install
echo.
pause
