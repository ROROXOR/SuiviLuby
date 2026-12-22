# Observatoires — SuiviLuby & SuiviPoliti

Monorepo **local-first & automatisé** (Python + SQLite + GitHub Actions) regroupant deux observatoires partageant un socle minimal (`common/`) :

1. **`suiviluby/`** — Observatoire Multi-Marchés (**Sneakers, Pokémon, Magic, One Piece, Labubu**) : Prix (Scryfall, TCGdex, manuel) · Google Trends (culture vs finance) · YouTube · Reddit.
2. **`suivipoliti/`** — Observatoire Politique Français (**partis politiques & personnalités/candidats à la présidentielle**) : Presse française (flux RSS directs des journaux + Google News RSS) · Wikipédia Pageviews FR · Google Trends FR normalisé (par terme pivot) · YouTube FR.

## Architecture

```text
SuiviLuby/
├── common/                        # Socle partagé (config, types, clients Trends/YouTube, Telegram/Summary)
├── config/.env.example            # Clés API partagées en local -> copier vers config/.env
├── suiviluby/                     # Partie 1 : Marchés collectibles
│   ├── config/                    # items.csv, manual_prices.csv
│   ├── data/                      # hype_tracker.db, exports CSV, weekly_report.md
│   ├── src/                       # Collecteurs, DB, analyseur, HTML, notificateur
│   ├── main.py & dashboard.py
│   └── tests/test_pipeline.py
├── suivipoliti/                   # Partie 2 : Politique française
│   ├── config/                    # entities.csv (partis + candidats), press_feeds.csv (journaux FR)
│   ├── data/                      # politi_tracker.db, exports CSV, weekly_report.md
│   ├── src/                       # Presse RSS/GNews, Wikipédia FR, Trends FR, YouTube FR, analyseur, HTML
│   ├── main.py & dashboard.py
│   └── tests/test_politi_pipeline.py
├── docs/                          # GitHub Pages (portail + 2 dashboards HTML autonomes)
│   ├── index.html
│   ├── suiviluby/index.html
│   └── suivipoliti/index.html
└── .github/workflows/
    ├── weekly_suiviluby.yml       # Dimanche 21h00 UTC
    ├── daily_politi_press.yml     # Quotidien 06h30 UTC (flux RSS journaux FR)
    └── weekly_suivipoliti.yml     # Dimanche 21h15 UTC (complet + HTML + digest)
```

## Démarrage rapide (local)

```bash
python3 -m venv venv
source venv/bin/activate        # Windows : venv\Scripts\activate
pip install -r requirements.txt
cp config/.env.example config/.env
```

### Commandes utiles

```bash
# --- SuiviLuby ---
python -m suiviluby.main
python -m suiviluby.main --seed-demo
streamlit run suiviluby/dashboard.py

# --- SuiviPoliti ---
python -m suivipoliti.main
python -m suivipoliti.main --sources press_rss wikipedia --dry-run
python -m suivipoliti.main --seed-demo
streamlit run suivipoliti/dashboard.py

# --- Tests (les deux projets) ---
pytest -v
```

## Automatisation GitHub Actions

Dans **Settings → Secrets and variables → Actions**, les secrets sont partagés par les deux observatoires :
- `YOUTUBE_API_KEY` *(recommandé pour YouTube sur SuiviLuby et SuiviPoliti)*
- `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` *(optionnel pour recevoir les digests hebdo)*
