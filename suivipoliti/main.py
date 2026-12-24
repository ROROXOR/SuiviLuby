"""Point d'entrée CLI pour SuiviPoliti (Observatoire Politique FR)."""

from __future__ import annotations

import argparse
import random
import sys
from datetime import date, timedelta
from pathlib import Path

from common.types import CollectionResult
from suivipoliti.src.analyzer import run_analysis
from suivipoliti.src.collector_bluesky import collect_bluesky_fr
from suivipoliti.src.collector_press import collect_gnews_rss, collect_press_rss
from suivipoliti.src.collector_trends import collect_trends_fr
from suivipoliti.src.collector_wikipedia import collect_wikipedia
from suivipoliti.src.collector_youtube import collect_youtube_fr
from suivipoliti.src.config import (
    DATA_DIR,
    DB_PATH,
    ENTITIES_BASE100_EXPORT_PATH,
    ENTITIES_CSV_PATH,
    HTML_REPORT_PATH,
    PRESS_ARTICLES_EXPORT_PATH,
    PRESS_BREAKDOWN_EXPORT_PATH,
    PRESS_FEEDS_CSV_PATH,
    WEEKLY_EXPORT_PATH,
    WEEKLY_REPORT_PATH,
    load_environment,
    setup_logging,
)
from suivipoliti.src.db import (
    get_active_entities,
    init_db,
    insert_attention_snapshots_bulk,
    insert_press_articles_and_mentions,
    sync_entities_from_csv,
    url_to_hash,
)
from suivipoliti.src.notifier import write_digest_and_notify

ALL_SOURCES = ("press_rss", "gnews", "wikipedia", "trends", "youtube", "bluesky")


def seed_demo_database(demo_db_path: Path, weeks: int = 8) -> None:
    """Génère une base SQLite de démonstration sur N semaines pour SuiviPoliti."""
    if demo_db_path.exists():
        demo_db_path.unlink()

    init_db(demo_db_path)
    sync_entities_from_csv(ENTITIES_CSV_PATH, demo_db_path)
    entities = get_active_entities(demo_db_path)

    rng = random.Random(2027)
    today = date.today()
    demo_sources = [
        ("lemonde", "Le Monde"),
        ("lefigaro", "Le Figaro"),
        ("liberation", "Libération"),
        ("franceinfo", "Franceinfo"),
        ("lesechos", "Les Échos"),
    ]

    articles: list[tuple[str, str, str, str, str, str, str]] = []
    mentions: list[tuple[str, str]] = []

    for ent in entities:
        base_press = rng.uniform(4.0, 28.0)
        base_wiki = rng.uniform(2500.0, 45000.0)
        base_trends = rng.uniform(12.0, 85.0)
        base_yt = rng.uniform(8000.0, 220000.0)
        drift = rng.uniform(-0.25, 0.45)

        for w in range(weeks):
            snap_date = (today - timedelta(days=(weeks - 1 - w) * 7)).isoformat()
            progress = w / max(1, weeks - 1)
            mult = max(0.3, 1.0 + drift * progress)
            spike = 2.8 if (w == weeks - 1 and ent.entity_id in {"cand_bardella", "cand_melenchon"}) else 1.0

            press_m = round(max(1.0, base_press * mult * spike * rng.uniform(0.8, 1.2)), 0)
            press_s = min(len(demo_sources), max(1, int(press_m // 3) + 1))
            gnews_a = round(press_m * rng.uniform(1.8, 3.2), 0)
            wiki_v = round(max(200.0, base_wiki * mult * spike * rng.uniform(0.85, 1.15)), 0)
            wiki_peak = round((wiki_v / 7.0) * (3.1 if spike > 1.0 else rng.uniform(1.1, 1.8)), 0)
            trends_s = round(max(1.0, min(100.0, base_trends * mult * rng.uniform(0.85, 1.15))), 2)
            yt_v = round(max(500.0, base_yt * mult * rng.uniform(0.8, 1.2)), 0)
            yt_n = round(max(1.0, yt_v / 7000.0), 0)

            insert_attention_snapshots_bulk(
                [
                    (snap_date, ent.entity_id, "press_rss", "mentions_7d", press_m),
                    (snap_date, ent.entity_id, "press_rss", "sources_7d", float(press_s)),
                    (snap_date, ent.entity_id, "gnews", "articles_7d", gnews_a),
                    (snap_date, ent.entity_id, "gnews", "sources_7d", float(min(15, press_s + 3))),
                    (snap_date, ent.entity_id, "wikipedia", "views_7d", wiki_v),
                    (snap_date, ent.entity_id, "wikipedia", "peak_day_views_7d", wiki_peak),
                    (snap_date, ent.entity_id, "google_trends", "score_normalized_fr", trends_s),
                    (snap_date, ent.entity_id, "youtube", "new_videos_7d", yt_n),
                    (snap_date, ent.entity_id, "youtube", "views_7d", yt_v),
                ],
                db_path=demo_db_path,
            )

        # Quelques articles simulés sur la dernière semaine pour le breakdown par journal
        for idx in range(int(rng.uniform(2, 9))):
            sid, sname = rng.choice(demo_sources)
            url = f"https://example.org/{sid}/{ent.entity_id}/{idx}"
            uhash = url_to_hash(url)
            pub = (today - timedelta(days=rng.randint(0, 5))).isoformat()
            articles.append((uhash, url, sid, sname, f"Article démo {ent.name} #{idx}", pub, today.isoformat()))
            mentions.append((uhash, ent.entity_id))

    insert_press_articles_and_mentions(articles, mentions, db_path=demo_db_path)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="SuiviPoliti — Observatoire politique français (Presse RSS, Wikipédia, Trends FR, YouTube FR)."
    )
    parser.add_argument(
        "--sources",
        nargs="+",
        choices=[*ALL_SOURCES, "all", "none"],
        default=["all"],
        help="Collecteurs à exécuter (défaut : all).",
    )
    parser.add_argument(
        "--categories",
        nargs="+",
        choices=["parti", "candidat"],
        default=None,
        help="Filtrer sur parti et/ou candidat.",
    )
    parser.add_argument("--db", type=Path, default=DB_PATH)
    parser.add_argument("--entities-csv", type=Path, default=ENTITIES_CSV_PATH)
    parser.add_argument("--feeds-csv", type=Path, default=PRESS_FEEDS_CSV_PATH)
    parser.add_argument("--force", action="store_true", help="Force la re-collecte aujourd'hui.")
    parser.add_argument("--dry-run", action="store_true", help="Exécute sans écrire en base.")
    parser.add_argument("--skip-analyze", action="store_true", help="N'exécute pas l'analyse ni le digest.")
    parser.add_argument("--skip-notify", action="store_true", help="Génère CSV + HTML sans envoyer de digest Telegram.")
    parser.add_argument("--seed-demo", action="store_true", help="Génère une base de démonstration + HTML démo.")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    load_environment()
    logger = setup_logging()
    args = parse_args(argv)

    if args.seed_demo:
        demo_db = DATA_DIR / "demo_politi_tracker.db"
        logger.info("Génération de la base démo SuiviPoliti : %s", demo_db)
        seed_demo_database(demo_db, weeks=8)
        analysis = run_analysis(
            db_path=demo_db,
            weekly_export_path=DATA_DIR / "demo_dashboard_weekly.csv",
            base100_export_path=DATA_DIR / "demo_dashboard_entities_base100.csv",
            press_breakdown_export_path=DATA_DIR / "demo_dashboard_press_breakdown.csv",
            press_articles_export_path=DATA_DIR / "demo_dashboard_press_articles.csv",
            html_export_path=DATA_DIR / "demo_dashboard.html",
        )
        write_digest_and_notify(
            weekly_df=analysis.weekly_df,
            results=[],
            report_path=DATA_DIR / "demo_weekly_report.md",
        )
        logger.info("Base démo prête : suivipoliti/data/demo_dashboard.html")
        return 0

    logger.info("=== Démarrage SuiviPoliti ===")
    init_db(args.db)
    sync_entities_from_csv(args.entities_csv, args.db)
    entities = get_active_entities(args.db, categories=args.categories)
    logger.info("%d entités actives chargées.", len(entities))

    if "none" in args.sources:
        selected: list[str] = []
    elif "all" in args.sources:
        selected = list(ALL_SOURCES)
    else:
        selected = list(dict.fromkeys(args.sources))

    skip_existing = not args.force
    results: list[CollectionResult] = []

    collectors = {
        "press_rss": lambda: collect_press_rss(
            db_path=args.db,
            entities=entities,
            feeds_csv_path=args.feeds_csv,
            dry_run=args.dry_run,
            skip_existing=skip_existing,
        ),
        "gnews": lambda: collect_gnews_rss(
            db_path=args.db,
            entities=entities,
            dry_run=args.dry_run,
            skip_existing=skip_existing,
        ),
        "wikipedia": lambda: collect_wikipedia(
            db_path=args.db,
            entities=entities,
            dry_run=args.dry_run,
            skip_existing=skip_existing,
        ),
        "trends": lambda: collect_trends_fr(
            db_path=args.db,
            entities=entities,
            dry_run=args.dry_run,
            skip_existing=skip_existing,
        ),
        "youtube": lambda: collect_youtube_fr(
            db_path=args.db,
            entities=entities,
            dry_run=args.dry_run,
            skip_existing=skip_existing,
        ),
        "bluesky": lambda: collect_bluesky_fr(
            db_path=args.db,
            entities=entities,
            dry_run=args.dry_run,
            skip_existing=skip_existing,
        ),
    }

    for source_name in selected:
        logger.info("--- Collecte : %s ---", source_name)
        try:
            results.append(collectors[source_name]())
        except Exception as exc:  # noqa: BLE001
            logger.exception("Échec critique du module '%s' (isolé) : %s", source_name, exc)
            results.append(CollectionResult(source=source_name, failed=len(entities), notes=str(exc)))

    logger.info("=== Résumé collecte SuiviPoliti ===")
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
            analysis = run_analysis(
                db_path=args.db,
                weekly_export_path=WEEKLY_EXPORT_PATH,
                base100_export_path=ENTITIES_BASE100_EXPORT_PATH,
                press_breakdown_export_path=PRESS_BREAKDOWN_EXPORT_PATH,
                press_articles_export_path=PRESS_ARTICLES_EXPORT_PATH,
                html_export_path=HTML_REPORT_PATH,
            )
            if not args.skip_notify:
                write_digest_and_notify(
                    weekly_df=analysis.weekly_df,
                    results=results,
                    report_path=WEEKLY_REPORT_PATH,
                )
        except Exception as exc:  # noqa: BLE001
            logger.exception("Échec du module analyzer/notifier : %s", exc)
            return 1

    logger.info("=== SuiviPoliti terminé ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
