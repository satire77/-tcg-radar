@echo off
chcp 65001 >nul
title Desinstallation TCG Radar (Tache de fond Windows)

net session >nul 2>&1
if errorlevel 1 (
    echo [!] Clique droit sur ce fichier puis choisis "Executer en tant qu'administrateur".
    pause
    exit /b 1
)

echo Arret et suppression de la tache de fond TCG_Radar_PointPlus...
schtasks /End /TN "TCG_Radar_PointPlus" >nul 2>&1
schtasks /Delete /TN "TCG_Radar_PointPlus" /F
echo.
echo [OK] Tache de fond supprimee.
pause
