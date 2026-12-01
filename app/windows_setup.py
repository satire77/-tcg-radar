from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
ENV_LOCAL = BASE_DIR / ".env.local"
VENV_DIR = BASE_DIR / ".venv"
TASK_NAME = "TCG_Radar_PointPlus"


def _venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def _venv_pythonw() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "pythonw.exe"
    return VENV_DIR / "bin" / "python"


def ensure_env_local() -> None:
    if ENV_LOCAL.is_file():
        content = ENV_LOCAL.read_text(encoding="utf-8")
        if "DATABASE_URL=postgres" in content and "ENCRYPTION_KEY=" in content:
            print("[OK] Fichier .env.local deja present.")
            return

    print("Premiere installation : relions cette caisse a ton appli TCG Radar.")
    print("(Tu retrouves ces 2 valeurs sur Render, dans ton service tcg-radar, onglet Environment)")
    print()

    db_url = ""
    while not db_url.startswith(("postgres://", "postgresql://")):
        db_url = input("1. Colle ton DATABASE_URL (commence par postgresql://...) puis Entree : ").strip().strip('"').strip("'")
        if not db_url.startswith(("postgres://", "postgresql://")):
            print("   [!] L'adresse doit commencer par postgresql:// (copie-la depuis Neon ou Render).")

    enc_key = ""
    while not enc_key:
        enc_key = input("2. Colle ton ENCRYPTION_KEY (le meme que sur Render) puis Entree : ").strip().strip('"').strip("'")
        if not enc_key:
            print("   [!] ENCRYPTION_KEY ne peut pas etre vide.")

    ENV_LOCAL.write_text(
        f"DATABASE_URL={db_url}\nENCRYPTION_KEY={enc_key}\nWORKER_SITE=pointplus\n",
        encoding="utf-8",
    )
    print()
    print("[OK] Configuration enregistree dans .env.local !")
    print()


def ensure_venv() -> Path:
    vpy = _venv_python()
    if vpy.is_file():
        return vpy

    print("Installation des composants Python (1ere fois uniquement, ~30 secondes)...")
    subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True, cwd=str(BASE_DIR))
    subprocess.run([str(vpy), "-m", "pip", "install", "--upgrade", "pip"], check=False, cwd=str(BASE_DIR))
    subprocess.run(
        [str(vpy), "-m", "pip", "install", "-r", str(BASE_DIR / "requirements.txt")],
        check=True,
        cwd=str(BASE_DIR),
    )
    print("[OK] Composants installes !")
    print()
    return vpy


def run_test_scan(vpy: Path) -> bool:
    print("Test immediat de connexion et scan Point Plus depuis cette caisse...")
    res = subprocess.run(
        [str(vpy), "-m", "app.local_worker", "--site", "pointplus", "--once"],
        cwd=str(BASE_DIR),
    )
    return res.returncode == 0


def _stop_running_worker() -> None:
    """Stop any previously running Point Plus background worker so updates take effect immediately."""
    pid_file = BASE_DIR / "worker.pid"
    if pid_file.is_file():
        try:
            pid = int(pid_file.read_text(encoding="utf-8").strip())
            if os.name == "nt":
                subprocess.run(
                    ["taskkill", "/F", "/PID", str(pid)],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception:
            pass
        try:
            pid_file.unlink()
        except Exception:
            pass
    if os.name == "nt":
        # Fallback for older worker started before worker.pid existed
        subprocess.run(
            ["taskkill", "/F", "/IM", "pythonw.exe"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def install_windows_task() -> None:
    _stop_running_worker()
    vpyw = _venv_pythonw()
    vbs_path = BASE_DIR / "run_pointplus_silent.vbs"
    app_dir_str = str(BASE_DIR).replace('"', '""')
    vpyw_str = str(vpyw).replace('"', '""')

    vbs_content = (
        'Set WshShell = CreateObject("WScript.Shell")\r\n'
        f'WshShell.CurrentDirectory = "{app_dir_str}"\r\n'
        f'WshShell.Run """{vpyw_str}"" -m app.local_worker --site pointplus", 0, False\r\n'
    )
    vbs_path.write_text(vbs_content, encoding="utf-8")

    print()
    print("Creation de la tache silencieuse automatique Windows...")
    subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    tr_cmd = f'wscript.exe "{vbs_path}"'
    create = subprocess.run(
        ["schtasks", "/Create", "/TN", TASK_NAME, "/TR", tr_cmd, "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"],
        capture_output=True,
        text=True,
    )
    if create.returncode != 0:
        print("[!] Erreur lors de la creation de la tache Windows :")
        print(create.stderr or create.stdout)
        sys.exit(1)

    subprocess.run(["schtasks", "/Run", "/TN", TASK_NAME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    print()
    print("==============================================================")
    print("  [OK] TOUT EST INSTALLE ET ACTIF EN ARRIERE-PLAN !")
    print("==============================================================")
    print()
    print("- Point Plus est surveille automatiquement toutes les 20 min")
    print("  entre 7h et 23h, sans aucune fenetre a l'ecran.")
    print("- La tache redemarre toute seule chaque matin a l'allumage.")
    print("- Les alertes arrivent sur ton Telegram et ton appli iPhone !")
    print("- Fichier de suivi : pointplus_worker.log")
    print()


def uninstall_windows_task() -> None:
    print(f"Arret et suppression de la tache {TASK_NAME}...")
    _stop_running_worker()
    subprocess.run(["schtasks", "/End", "/TN", TASK_NAME], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    res = subprocess.run(["schtasks", "/Delete", "/TN", TASK_NAME, "/F"], capture_output=True, text=True)
    if res.returncode == 0:
        print("[OK] Tache de fond supprimee.")
    else:
        print("Info :", (res.stderr or res.stdout).strip())


def main() -> None:
    parser = argparse.ArgumentParser(description="Installateur Windows TCG Radar (Point Plus)")
    parser.add_argument("--mode", choices=["install", "run", "uninstall"], default="install")
    args = parser.parse_args()

    try:
        if args.mode == "uninstall":
            uninstall_windows_task()
            return

        ensure_env_local()
        vpy = ensure_venv()

        if args.mode == "run":
            subprocess.run([str(vpy), "-m", "app.local_worker", "--site", "pointplus"], cwd=str(BASE_DIR))
            return

        ok = run_test_scan(vpy)
        if not ok:
            print()
            print("[!] Le scan de test a rencontre une erreur (voir ci-dessus).")
            print("    Tu peux corriger .env.local si besoin puis relancer.")
            sys.exit(1)

        if os.name == "nt":
            install_windows_task()
        else:
            print("[OK] Test reussi ! (Tache planifiee Windows disponible uniquement sous Windows.)")
    except Exception as exc:
        print()
        print(f"[!] Erreur : {exc}")
        sys.exit(1)


if __name__ == "__main__":
    main()
