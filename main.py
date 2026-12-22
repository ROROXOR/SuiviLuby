"""Point d'entrée hebdomadaire pour SuiviLuby (Hype Observatory)."""

from __future__ import annotations

import argparse
import logging
import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

from src.analyzer import run_analysis
from src.collector_prices import collect_prices
from src.collector_reddit import collect_reddit
from src.collector_trends import CollectionResult, collect_trends
from src.collector_youtube import collect_youtube
from src.config import (
    CATEGORY_EXPORT_PATH,
    DATA_DIR,
    DB_PATH,
    ITEMS_CSV_PATH,
    MANUAL_PRICES_CSV_PATH,
    WEEKLY_EXPORT_PATH,
    load_environment,
    setup_logging,
)
from src.db import (
    get_active_items,
    init_db,
    insert_attention_snapshots_bulk,
    insert_price_snapshot,
    sync_items_from_csv,
)

ALL_SOURCES = ("trends", "youtube", "reddit", "prices")


def seed_demo_database(demo_db_path: Path, weeks: int = 10) -> None:
    """Génère une base SQLite de démonstration sur N semaines pour tester le dashboard."""
    if demo_db_path.exists():
        demo_db_path.unlink()

    init_db(demo_db_path)
    sync_items_from_csv(ITEMS_CSV_PATH, demo_db_path)
    items = get_active_items(demo_db_path)

    rng = random.Random(42)
    today = date.today()
    base_prices = {
        "sneakers": (110.0, 420.0),
        "pokemon": (180.0, 950.0),
        "magic": (65.0, 720.0),
        "one_piece": (240.0, 2400.0),
        "labubu": (30.0, 210.0),
    }

    for item in items:
        low, high = base_prices.get(item.category, (50.0, 300.0))
        start_price = rng.uniform(low, high)
        base_culture = rng.uniform(35.0, 75.0)
        base_views = rng.uniform(15_000, 180_000)
        base_posts = rng.uniform(8, 55)

        # Profil simulé par catégorie pour illustrer divergence / expansion / surchauffe
        for w in range(weeks):
            snap_date = (today - timedelta(days=(weeks - 1 - w) * 7)).isoformat()
            progress = w / max(1, weeks - 1)

            if item.category == "labubu":
                # Attention qui baisse en fin de période alors que le prix reste proche du pic
                price_mult = 1.0 + 0.35 * math.sin(progress * math.pi * 0.65)
                att_mult = 1.25 - 0.55 * progress
                fin_ratio = 0.45 + 0.35 * progress
            elif item.category == "one_piece":
                # Surchauffe spéculative forte
                price_mult = 1.0 + 0.30 * progress
                att_mult = 1.0 + 0.45 * progress
                fin_ratio = 0.55 + 0.30 * progress
            elif item.category == "pokemon":
                # Expansion régulière
                price_mult = 1.0 + 0.18 * progress
                att_mult = 1.0 + 0.25 * progress
                fin_ratio = 0.35 + 0.10 * progress
            elif item.category == "sneakers":
                # Refroidissement doux
                price_mult = 1.0 - 0.12 * progress
                att_mult = 1.0 - 0.22 * progress
                fin_ratio = 0.30
            else:
                # Magic stable / blue-chip
                price_mult = 1.0 + 0.06 * progress + rng.uniform(-0.02, 0.02)
                att_mult = 1.0 + rng.uniform(-0.08, 0.08)
                fin_ratio = 0.25

            price_val = round(start_price * price_mult * rng.uniform(0.97, 1.03), 2)
            culture = round(max(5.0, min(100.0, base_culture * att_mult * rng.uniform(0.92, 1.08))), 2)
            finance = round(max(1.0, min(100.0, culture * fin_ratio * rng.uniform(0.9, 1.1))), 2)
            views = round(max(500.0, base_views * att_mult * rng.uniform(0.85, 1.15)), 0)
            videos = round(max(1.0, (views / 6000.0) * rng.uniform(0.7, 1.3)), 0)
            posts = round(max(1.0, base_posts * att_mult * rng.uniform(0.8, 1.2)), 0)

            insert_price_snapshot(
                collected_at=snap_date,
                item_id=item.item_id,
                source="demo_seed",
                currency="EUR",
                price_type="trend_price",
                price_value=price_val,
                active_listings_count=int(rng.uniform(15, 220)),
                sold_30d_count=int(rng.uniform(4, 95)),
                db_path=demo_db_path,
            )
            insert_attention_snapshots_bulk(
                [
                    (snap_date, item.item_id, "google_trends", "score_culture", culture),
                    (snap_date, item.item_id, "google_trends", "score_finance", finance),
                    (snap_date, item.item_id, "youtube", "new_videos_7d", videos),
                    (snap_date, item.item_id, "youtube", "views_7d", views),
                    (snap_date, item.item_id, "reddit", "posts_7d", posts),
                    (snap_date, item.item_id, "reddit", "upvotes_7d", round(posts * rng.uniform(12, 45), 0)),
                    (snap_date, item.item_id, "reddit", "comments_7d", round(posts * rng.uniform(4, 18), 0)),
                ],
                db_path=demo_db_path,
            )


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="SuiviLuby — Collecte hebdomadaire multi-marchés & analyse SQLite."
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=[*ALL_SOURCES, "all", "none"],
        default=["all"],
        help="Modules de collecte à exécuter (défaut : all).",
    )
    parser.add_argument(
        "--categories",
        nargs="+",
        default=None,
        help="Filtrer sur certaines catégories (ex: sneakers pokemon magic one_piece labubu).",
    )
    parser.add_argument(
        "--db",
        type=Path,
        default=DB_PATH,
        help=f"Chemin vers la base SQLite (défaut : {DB_PATH}).",
    )
    parser.add_argument(
        "--items-csv",
        type=Path,
        default=ITEMS_CSV_PATH,
        help=f"Chemin vers le référentiel items.csv (défaut : {ITEMS_CSV_PATH}).",
    )
    parser.add_argument(
        "--manual-prices-csv",
        type=Path,
        default=MANUAL_PRICES_CSV_PATH,
        help=f"Chemin vers manual_prices.csv (défaut : {MANUAL_PRICES_CSV_PATH}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Exécute les collecteurs sans écrire de snapshots dans SQLite.",
    )
    parser.add_argument(
        "--skip-analyze",
        action="store_true",
        help="Ne lance pas l'export analytique CSV en fin de collecte.",
    )
    parser.add_argument(
        "--seed-demo",
        action="store_true",
        help="Génère une base de démonstration (data/demo_hype_tracker.db) sur 10 semaines et exporte les CSV.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_environment()
    logger = setup_logging()
    args = parse_args(argv)

    if args.seed_demo:
        demo_db = DATA_DIR / "demo_hype_tracker.db"
        logger.info("Génération de la base de démonstration : %s", demo_db)
        seed_demo_database(demo_db, weeks=10)
        run_analysis(
            db_path=demo_db,
            weekly_export_path=DATA_DIR / "demo_dashboard_weekly.csv",
            category_export_path=DATA_DIR / "demo_dashboard_categories_base100.csv",
        )
        logger.info("Base démo prête ! Lance : streamlit run dashboard.py")
        return 0

    logger.info("=== Démarrage SuiviLuby ===")
    init_db(args.db)
    sync_items_from_csv(args.items_csv, args.db)
    items = get_active_items(args.db, categories=args.categories)
    logger.info("%d références actives chargées.", len(items))

    selected: list[str]
    if "none" in args.sources:
        selected = []
    elif "all" in args.sources:
        selected = list(ALL_SOURCES)
    else:
        selected = list(dict.fromkeys(args.sources))

    results: list[CollectionResult] = []
    collectors = {
        "trends": lambda: collect_trends(db_path=args.db, items=items, dry_run=args.dry_run),
        "youtube": lambda: collect_youtube(db_path=args.db, items=items, dry_run=args.dry_run),
        "reddit": lambda: collect_reddit(db_path=args.db, items=items, dry_run=args.dry_run),
        "prices": lambda: collect_prices(
            db_path=args.db,
            items=items,
            manual_csv_path=args.manual_prices_csv,
            dry_run=args.dry_run,
        ),
    }

    for source_name in selected:
        logger.info("--- Collecte : %s ---", source_name)
        try:
            res = collectors[source_name]()
            results.append(res)
        except Exception as exc:  # noqa: BLE001 — isolation anti-fragilité par module
            logger.exception("Échec critique du module '%s' (isolé) : %s", source_name, exc)
            results.append(CollectionResult(source=source_name, failed=len(items), notes=str(exc)))

    logger.info("=== Résumé de la collecte ===")
    for res in results:
        logger.info(
            "  %-14s | traités=%d ok=%d ignorés=%d erreurs=%d lignes=%d %s",
            res.source,
            res.processed,
            res.succeeded,
            res.skipped,
            res.failed,
            res.rows_inserted,
            f"({res.notes})" if res.notes else "",
        )

    if not args.skip_analyze and not args.dry_run:
        try:
            run_analysis(
                db_path=args.db,
                weekly_export_path=WEEKLY_EXPORT_PATH,
                category_export_path=CATEGORY_EXPORT_PATH,
            )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Échec du module analyzer : %s", exc)
            return 1

    logger.info("=== SuiviLuby terminé ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
