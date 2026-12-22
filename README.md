# SuiviLuby — Observatoire Multi-Marchés (`hype_observatory`)

Observatoire **local-first & automatisé** (Python + SQLite + GitHub Actions) pour suivre chaque semaine un panier baromètre sur 5 marchés (**Sneakers, Pokémon, Magic, One Piece, Labubu**) en croisant trois signaux :

1. **Prix & liquidité** : **Scryfall API** (Magic) + **Pokémon TCG API** (Cardmarket EUR) + saisie rapide hybride (`config/manual_prices.csv` ou onglet Streamlit dédié), avec conversion automatique **USD → EUR** (`api.frankfurter.app`) et détection d'anomalies (±50 %).
2. **Recherche** : Google Trends — paires `culture` vs `finance` par référence + **1 requête ancre inter-marchés** comparant les 5 catégories sur la même échelle 0–100.
3. **Contenu & discussion** : YouTube Data API v3 + Reddit (split hobby vs finance).

## Architecture

```text
hype_observatory/
├── .github/workflows/
│   └── weekly_collect.yml     # Exécution auto chaque dimanche à 21h UTC + commit auto
├── config/
│   ├── items.csv              # Référentiel du panier baromètre (15 références de départ)
│   ├── manual_prices.csv      # Saisie manuelle hybride (Sneakers / One Piece / Labubu)
│   └── .env.example           # Modèle des clés API -> copier vers config/.env
├── data/
│   ├── hype_tracker.db        # Base SQLite append-only
│   ├── dashboard_weekly.csv   # Export synthétique par référence
│   ├── dashboard_categories_base100.csv  # Séries hebdo en base 100 par catégorie
│   ├── dashboard_market_trends.csv       # Part de voix inter-marchés (Google Trends)
│   └── weekly_report.md       # Digest hebdomadaire Markdown
├── docs/
│   └── index.html             # Interface HTML statique autonome (zéro serveur, 100 % offline)
├── src/
│   ├── config.py              # Chemins, env, logs
│   ├── db.py                  # Schéma SQLite (4 tables), sync items.csv, garde-fous
│   ├── collector_trends.py    # Google Trends (paires + ancre 5 catégories + anti-429)
│   ├── collector_youtube.py   # YouTube Data API v3 (new_videos_7d, views_7d)
│   ├── collector_reddit.py    # Reddit (OAuth ou JSON public, split hobby/finance)
│   ├── collector_prices.py    # Scryfall + Pokémon TCG + CSV manuel + FX EUR + anomalies
│   ├── analyzer.py            # Deltas 30j/90j, surchauffe, vélocité, divergence, base 100
│   ├── html_report.py         # Générateur d'interface HTML interactive (SVG pur)
│   └── notifier.py            # Digest Markdown + GitHub Summary + Discord / Telegram
├── dashboard.py               # Interface Streamlit locale (inclut onglet Saisie rapide 2 min)
├── main.py                    # Orchestrateur hebdomadaire (--skip-existing par défaut, --force)
└── tests/
    └── test_pipeline.py       # Tests unitaires et d'intégration
```

## Démarrage rapide (local)

```bash
git clone https://github.com/ROROXOR/SuiviLuby.git
cd SuiviLuby
python3 -m venv venv
source venv/bin/activate        # Windows : venv\Scripts\activate
pip install -r requirements.txt
cp config/.env.example config/.env
```

### Commandes utiles

```bash
# Collecte hebdomadaire complète + CSV + HTML statique (docs/index.html) + digest Markdown
python main.py

# Relancer uniquement ce qui manque aujourd'hui (comportement par défaut) ou forcer :
python main.py --force

# Dry-run ciblé sans écrire en base
python main.py --sources prices --categories magic pokemon --dry-run

# Regénérer uniquement les exports CSV, docs/index.html et le digest
python main.py --sources none

# Générer une base de démonstration (10 semaines) + ouvrir data/demo_dashboard.html
python main.py --seed-demo

# Lancer l'interface Streamlit (inclut l'onglet Saisie rapide des prix manuels)
streamlit run dashboard.py

# Lancer les tests
pytest -v
```

## Automatisation 100 % cloud gratuit (GitHub Actions)

Dans **Settings → Secrets and variables → Actions** de ton dépôt `ROROXOR/SuiviLuby`, ajoute au minimum :
- `YOUTUBE_API_KEY` (obligatoire pour YouTube)
- `POKEMONTCG_API_KEY` *(optionnel, gratuit sur https://dev.pokemontcg.io — améliore la fiabilité)*
- `DISCORD_WEBHOOK_URL` ou `TELEGRAM_BOT_TOKEN` + `TELEGRAM_CHAT_ID` *(optionnel pour recevoir le digest hebdo en push)*

Le workflow [.github/workflows/weekly_collect.yml](.github/workflows/weekly_collect.yml) tourne ensuite **chaque dimanche à 21h00 UTC** (et est déclenchable à la main depuis l'onglet *Actions*), met à jour la base SQLite, les CSV, le digest dans le résumé du job et l'interface statique `docs/index.html`.
