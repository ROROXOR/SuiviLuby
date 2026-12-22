# SuiviLuby — Observatoire Multi-Marchés (`hype_observatory`)

Observatoire **local-first** (Python + SQLite + exécution planifiée) pour suivre chaque semaine un panier baromètre sur 5 marchés (**Sneakers, Pokémon, Magic, One Piece, Labubu**) en croisant trois signaux :

1. **Prix & liquidité** (Scryfall API pour Magic + saisie hybride rapide via `config/manual_prices.csv` pour le reste)
2. **Recherche** (Google Trends — paires `culture` vs `finance` normalisées sur la même échelle 0–100)
3. **Contenu & discussion** (YouTube Data API v3 + Reddit hobby vs finance)

## Architecture

```text
hype_observatory/
├── config/
│   ├── items.csv              # Référentiel du panier baromètre (15 références de départ)
│   ├── manual_prices.csv      # Saisie manuelle hebdomadaire (2 min/semaine)
│   └── .env.example           # Modèle des clés API -> copier vers config/.env
├── data/
│   ├── hype_tracker.db        # Base SQLite append-only (créée automatiquement)
│   ├── dashboard_weekly.csv   # Export synthétique par référence
│   └── dashboard_categories_base100.csv  # Séries hebdo en base 100 par catégorie
├── src/
│   ├── config.py              # Chemins, variables d'environnement, logs
│   ├── db.py                  # Schéma SQLite, sync items.csv, inserts append-only
│   ├── collector_trends.py    # Google Trends (pytrends + pauses aléatoires anti-429)
│   ├── collector_youtube.py   # YouTube Data API v3 (new_videos_7d, views_7d)
│   ├── collector_reddit.py    # Reddit (OAuth ou JSON public, split hobby/finance)
│   ├── collector_prices.py    # Adaptateurs prix (Scryfall + CSV manuel)
│   └── analyzer.py            # Deltas 30j/90j, ratio surchauffe, vélocité, divergence, base 100
├── dashboard.py               # Interface locale Streamlit optionnelle
├── main.py                    # Orchestrateur hebdomadaire isolé par source
├── scripts/
│   ├── setup_cron.sh          # Installation cron Linux/macOS (dimanche 21h)
│   └── run_weekly.bat         # Script pour le Planificateur de tâches Windows
└── tests/
    └── test_pipeline.py       # Tests unitaires et d'intégration
```

## Démarrage rapide

```bash
cd hype_observatory
python3 -m venv venv
source venv/bin/activate        # Windows : venv\Scripts\activate
pip install -r requirements.txt
cp config/.env.example config/.env
```

Renseigne au minimum `YOUTUBE_API_KEY` dans `config/.env` (quota gratuit Google Cloud : 10 000 unités/jour). Les clés Reddit sont optionnelles : sans elles, le collecteur interroge les endpoints JSON publics.

### Commandes utiles

```bash
# 1. Collecte complète + export CSV analytique
python main.py

# 2. Tester sans écrire en base (ou cibler des sources / catégories précises)
python main.py --sources prices trends --categories magic pokemon --dry-run

# 3. Relancer uniquement l'analyse sur les données déjà collectées
python main.py --sources none

# 4. Générer une base de démonstration (10 semaines) pour explorer le dashboard
python main.py --seed-demo
streamlit run dashboard.py

# 5. Exécuter la suite de tests
pytest -v
```

## Indicateurs calculés (`src/analyzer.py`)

- **Variation prix 30j & 90j (`price_delta_30d_pct`, `price_delta_90d_pct`)** : évolution en % par rapport au relevé le plus proche de J-30 / J-90.
- **Ratio de surchauffe Trends (`trends_overheating_ratio`)** : `score_finance / (score_culture + 1)`.
- **Vélocité contenu (`content_velocity_4w`)** : `(views_7d semaine N - moyenne 4 semaines) / moyenne 4 semaines`.
- **Signal de divergence (`divergence_signal`)** :
  - `RETOURNEMENT_POTENTIEL` : attention en baisse sur 4 semaines + prix encore proche du pic 90j (≥ 90 %).
  - `SURCHAUFFE_SPECULATIVE` : ratio finance/culture élevé (≥ 0,60) avec prix haussier.
  - `EXPANSION`, `REFROIDISSEMENT`, `NEUTRE` ou `DONNEES_INSUFFISANTES`.
- **Séries Base 100 (`dashboard_categories_base100.csv`)** : comparaison normalisée des 5 marchés semaine par semaine.

## Planification hebdomadaire

- **Linux / macOS** : `bash scripts/setup_cron.sh` (configure un cron chaque dimanche à 21h00).
- **Windows** : pointe une tâche hebdomadaire du Planificateur de tâches vers `scripts/run_weekly.bat`.
