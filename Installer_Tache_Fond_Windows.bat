@echo off
chcp 65001 >nul
title Installation TCG Radar (Tache de fond Windows)
cd /d "%~dp0"

echo ==============================================================
echo   TCG Radar - Installation en tache de fond (Point Plus)
echo   Pour Caisse du Tabac (Windows) - 100%% silencieux
echo ==============================================================
echo.

:: Verification des droits administrateur
net session >nul 2>&1
if errorlevel 1 (
    echo [!] Clique droit sur ce fichier puis choisis :
    echo     "Executer en tant qu'administrateur"
    echo.
    pause
    exit /b 1
)

:: Verification de Python
where python >nul 2>nul
if errorlevel 1 (
    echo [!] Python n'est pas encore installe sur cet ordinateur.
    echo.
    echo 1. Ouvre https://www.python.org/downloads/
    echo 2. Telecharge et lance l'installateur Python.
    echo 3. IMPORTANT : coche "Add python.exe to PATH" en bas de la 1ere fenetre !
    echo 4. Relance ensuite ce fichier (clic droit -> Executer en tant qu'administrateur).
    echo.
    pause
    exit /b 1
)

:: Demander DATABASE_URL et ENCRYPTION_KEY la premiere fois
if not exist ".env.local" (
    echo Premiere installation : nous allons relier cette caisse a ton appli TCG Radar.
    echo (Tu trouves ces 2 valeurs sur Render -> ton service tcg-radar -> Environment)
    echo.
    set /p DB_URL="1. Colle ton DATABASE_URL (postgresql://...) puis appuie sur Entree : "
    set /p ENC_KEY="2. Colle ton ENCRYPTION_KEY puis appuie sur Entree : "
    (
        echo DATABASE_URL=%DB_URL%
        echo ENCRYPTION_KEY=%ENC_KEY%
        echo WORKER_SITE=pointplus
    ) > ".env.local"
    echo.
    echo [OK] Configuration enregistree dans .env.local !
    echo.
)

:: Installation de l'environnement Python local (1ere fois)
if not exist ".venv\Scripts\pythonw.exe" (
    echo Installation des composants (environ 30 secondes)...
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip >nul
    .venv\Scripts\pip.exe install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [!] Erreur lors de l'installation. Verifie la connexion internet de la caisse.
        pause
        exit /b 1
    )
    echo.
)

:: Test immediat visible pour verifier que Point Plus passe bien !
echo Test immediat de Point Plus depuis cette caisse...
.venv\Scripts\python.exe -m app.local_worker --site pointplus --once
if errorlevel 1 (
    echo.
    echo [!] Le test a rencontre une erreur. Verifie le message ci-dessus.
    pause
    exit /b 1
)
echo.

:: Creation d'un lanceur VBS pour garantir 0 fenetre noire a l'ecran
set "APP_DIR=%~dp0"
if "%APP_DIR:~-1%"=="\" set "APP_DIR=%APP_DIR:~0,-1%"
set "VBS_PATH=%APP_DIR%\run_pointplus_silent.vbs"

(
    echo Set WshShell = CreateObject("WScript.Shell"^)
    echo WshShell.CurrentDirectory = "%APP_DIR%"
    echo WshShell.Run """%APP_DIR%\.venv\Scripts\pythonw.exe"" -m app.local_worker --site pointplus", 0, False
) > "%VBS_PATH%"

:: Creation de la tache planifiee Windows (demarrage automatique a l'ouverture de session)
echo Installation de la tache de fond automatique Windows...
schtasks /Delete /TN "TCG_Radar_PointPlus" /F >nul 2>&1
schtasks /Create /TN "TCG_Radar_PointPlus" /TR "wscript.exe \"%VBS_PATH%\"" /SC ONLOGON /RL HIGHEST /F
if errorlevel 1 (
    echo [!] Impossible de creer la tache planifiee Windows.
    pause
    exit /b 1
)

:: Demarrage immediat de la tache en fond !
schtasks /Run /TN "TCG_Radar_PointPlus" >nul 2>&1

echo.
echo ==============================================================
echo   [OK] TOUT EST INSTALLE ET ACTIF !
echo ==============================================================
echo.
echo - Point Plus est maintenant surveille automatiquement en fond
echo   (toutes les 20 min de 7h a 23h, sans aucune fenetre genante).
echo - Il redemarrera tout seul chaque matin a l'allumage de la caisse.
echo - Les alertes arrivent sur ton Telegram et dans ton appli iPhone !
echo - Journal de suivi disponible dans : pointplus_worker.log
echo.
pause
