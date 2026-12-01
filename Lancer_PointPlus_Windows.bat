@echo off
chcp 65001 >nul
title TCG Radar - Point Plus
cd /d "%~dp0"

echo ========================================================
echo    TCG Radar - Surveillance Point Plus (Caisse / PC)
echo ========================================================
echo.

where python >nul 2>nul
if errorlevel 1 (
    echo [!] Python n'est pas encore installe sur cet ordinateur.
    echo.
    echo 1. Va sur https://www.python.org/downloads/
    echo 2. Telecharge Python, puis COCHE bien "Add python.exe to PATH" en bas de la 1ere fenetre !
    echo 3. Une fois installe, double-clique a nouveau sur ce fichier.
    echo.
    pause
    exit /b 1
)

if not exist ".env.local" (
    echo Premiere installation : nous allons relier ce PC a ton appli TCG Radar.
    echo (Ces 2 infos sont les memes que celles mises dans Render - onglet Environment)
    echo.
    set /p DB_URL="1. Colle ton DATABASE_URL (Neon postgresql://...) puis appuie sur Entree : "
    set /p ENC_KEY="2. Colle ton ENCRYPTION_KEY (le meme que sur Render) puis appuie sur Entree : "
    (
        echo DATABASE_URL=%DB_URL%
        echo ENCRYPTION_KEY=%ENC_KEY%
        echo WORKER_SITE=pointplus
    ) > ".env.local"
    echo.
    echo Configuration sauvegardee dans .env.local !
    echo.
)

if not exist ".venv\Scripts\python.exe" (
    echo Preparation de l'environnement (1ere fois uniquement, ~30 secondes)...
    python -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip >nul
    .venv\Scripts\pip.exe install -r requirements.txt
    if errorlevel 1 (
        echo.
        echo [!] Erreur lors de l'installation des composants. Verifie la connexion internet.
        pause
        exit /b 1
    )
    echo.
)

echo Demarrage de la surveillance Point Plus...
echo (Tu peux reduire cette fenetre dans la barre des taches, ne la ferme pas.)
echo.
.venv\Scripts\python.exe -m app.local_worker --site pointplus
pause
