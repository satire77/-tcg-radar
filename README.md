# TCG Radar

Application web privée installable sur iPhone (PWA) pour surveiller les **nouveautés**, **retours en stock** et **précommandes** **Pokémon TCG** et **One Piece TCG** (toutes langues, tous produits) sur :

1. **Distriwiz** (`https://distriwiz.com`)
2. **Point Plus / NAP Retail** (`https://pointplus.nap-retail.com`)

## Fonctionnalités

- **Backend Python FastAPI** + base de données **SQLite** en local ou **PostgreSQL (Neon)** via `DATABASE_URL`.
- **Prêt pour Render Gratuit** via [`render.yaml`](render.yaml).
- **Accès privé** protégé par identifiant / mot de passe avec session de **30 jours** (cookie sécurisé `HttpOnly`).
- **Mots de passe chiffrés** (Fernet) pour les comptes grossistes et le token Telegram.
- **Surveillance automatique** de **7h à 23h (Europe/Paris)** toutes les 15–30 minutes + endpoint `/api/cron/scan?token=...` prêt pour **cron-job.org**.
- **Alertes instantanées Telegram** configurables depuis l'iPhone avec détection automatique du Chat ID et bouton de test.
- **Interface PWA iPhone** installable sur l'écran d'accueil.

## Démarrage local (optionnel)

```bash
pip install -r requirements.txt
uvicorn app.main:app --reload
```

Puis ouvrir `http://localhost:8000`.
