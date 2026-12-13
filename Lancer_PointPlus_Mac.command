#!/bin/bash
cd "$(dirname "$0")"

echo "========================================================"
echo "   TCG Radar - Surveillance Point Plus (Mac)"
echo "========================================================"
echo ""

if ! command -v python3 >/dev/null 2>&1; then
  echo "[!] Python 3 n'est pas installe. Installe-le sur https://www.python.org/downloads/"
  read -p "Appuie sur Entree pour fermer..."
  exit 1
fi

if [ ! -f ".env.local" ]; then
  echo "Premiere installation : relions ton Mac a ton appli TCG Radar."
  echo "(Les memes 2 valeurs que dans Render -> Environment)"
  echo ""
  read -p "1. Colle ton DATABASE_URL (Neon postgresql://...) : " DB_URL
  read -p "2. Colle ton ENCRYPTION_KEY (le meme que sur Render) : " ENC_KEY
  cat > .env.local <<EOF
DATABASE_URL=${DB_URL}
ENCRYPTION_KEY=${ENC_KEY}
WORKER_SITE=pointplus
EOF
  echo ""
  echo "Configuration sauvegardee dans .env.local !"
  echo ""
fi

if [ ! -x ".venv/bin/python" ]; then
  echo "Preparation de l'environnement (1ere fois uniquement, ~30 secondes)..."
  python3 -m venv .venv
  .venv/bin/pip install --upgrade pip >/dev/null
  .venv/bin/pip install -r requirements.txt
  echo ""
fi

echo "Demarrage de la surveillance Point Plus..."
echo "(Tu peux reduire cette fenetre, ne la ferme pas.)"
echo ""
.venv/bin/python -m app.local_worker --site pointplus
read -p "Appuie sur Entree pour fermer..."
