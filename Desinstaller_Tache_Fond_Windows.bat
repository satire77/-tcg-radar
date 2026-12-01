@echo off
chcp 65001 >nul
title Desinstallation TCG Radar - Point Plus
cd /d "%~dp0"

net session >nul 2>&1
if errorlevel 1 goto :need_admin

schtasks /End /TN "TCG_Radar_PointPlus" >nul 2>&1
schtasks /Delete /TN "TCG_Radar_PointPlus" /F
echo.
echo [OK] Operation terminee.
echo.
pause
exit /b 0

:need_admin
echo [!] Fais un clic droit sur ce fichier puis choisis :
echo "Executer en tant qu'administrateur"
echo.
pause
exit /b 1
