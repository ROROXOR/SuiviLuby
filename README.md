# Observatoires — SuiviLuby & SuiviPoliti

🌐 **Tableaux de bord en ligne (GitHub Pages)** :
- **Portail** : https://roroxor.github.io/SuiviLuby/
- **SuiviLuby** *(Marchés collectibles)* : https://roroxor.github.io/SuiviLuby/suiviluby/
- **SuiviPoliti** *(Politique française)* : https://roroxor.github.io/SuiviLuby/suivipoliti/

Monorepo **local-first & automatisé** (Python + SQLite + GitHub Actions) regroupant deux observatoires partageant un socle minimal (`common/`) :

1. **`suiviluby/`** — Observatoire Multi-Marchés (**Sneakers, Pokémon, Magic, One Piece, Labubu**) : Prix (**Scryfall**, **TCGdex**, **OPTCG API**, **eBay Browse** optionnel, manuel) · Google Trends (culture vs finance) · YouTube · Reddit.
2. **`suivipoliti/`** — Observatoire Politique Français (**partis politiques & personnalités/candidats à la présidentielle**) : Presse française & matinales radio/TV (**24 flux RSS directs** + Google News RSS) · **Wikipédia Pageviews FR** (14j journalier) · **Google Trends FR** normalisé (par terme pivot) · **YouTube FR** · **Bluesky FR** (optionnel).

## Architecture

```text
SuiviLuby/
├── common/                        # Socle partagé (config, types, clients Trends/YouTube, Telegram/Summary)
├── config/.env.example            # Clés API partagées en local -> copier vers config/.env
├── suiviluby/                     # Partie 1 : Marchés collectibles
│   ├── config/                    # items.csv, manual_prices.csv
│   ├── data/                      # hype_tracker.db, exports CSV, weekly_report.md
│   ├── src/                       # Collecteurs (Scryfall, TCGdex, OPTCG, eBay, Trends, YT, Reddit), DB, HTML
│   ├── main.py & dashboard.py
│   └── tests/test_pipeline.py
├── suivipoliti/                   # Partie 2 : Politique française
│   ├── config/                    # entities.csv (partis + candidats), press_feeds.csv (24 flux FR)
│   ├── data/                      # politi_tracker.db, exports CSV, weekly_report.md
│   ├── src/                       # Presse RSS/GNews, Wikipédia FR, Trends FR, YouTube FR, Bluesky FR, HTML
│   ├── main.py & dashboard.py
│   └── tests/test_politi_pipeline.py
├── docs/                          # GitHub Pages (portail + 2 dashboards HTML autonomes)
│   ├── index.html
│   ├── suiviluby/index.html
│   └── suivipoliti/index.html
└── .github/workflows/
    ├── daily_politi_press.yml     # Quotidien 06h23 & 18h47 UTC (24 flux RSS + Wikipédia FR + maj HTML)
    ├── weekly_suiviluby.yml       # Dimanche 21h17 UTC (complet + HTML + digest Telegram)
    └── weekly_suivipoliti.yml     # Dimanche 21h37 UTC (complet + HTML + digest Telegram)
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
- `BLUESKY_HANDLE` + `BLUESKY_APP_PASSWORD` *(optionnel, gratuit — active Bluesky FR sur SuiviPoliti)*
- `EBAY_CLIENT_ID` + `EBAY_CLIENT_SECRET` *(optionnel, gratuit — active eBay Browse API sur SuiviLuby)*
