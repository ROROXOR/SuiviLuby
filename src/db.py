"""Couche SQLite (mode append-only) pour SuiviLuby."""

from __future__ import annotations

import csv
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from src.config import DB_PATH, ITEMS_CSV_PATH, today_iso

logger = logging.getLogger("suiviluby.db")

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

-- 1. Référentiel des objets suivis (panier baromètre)
CREATE TABLE IF NOT EXISTS items (
    item_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    name TEXT NOT NULL,
    tier TEXT,
    trend_query_culture TEXT,
    trend_query_finance TEXT,
    youtube_query TEXT,
    reddit_subreddit TEXT,
    price_source_url_or_id TEXT,
    active INTEGER DEFAULT 1
);

-- 2. Historique des prix et de la liquidité (append-only)
CREATE TABLE IF NOT EXISTS price_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collected_at TEXT NOT NULL,
    item_id TEXT NOT NULL,
    source TEXT NOT NULL,
    currency TEXT DEFAULT 'EUR',
    price_type TEXT NOT NULL,
    price_value REAL,
    active_listings_count INTEGER,
    sold_30d_count INTEGER,
    FOREIGN KEY(item_id) REFERENCES items(item_id)
);

-- 3. Historique de l'attention (Google Trends, YouTube, Reddit, TikTok) (append-only)
CREATE TABLE IF NOT EXISTS attention_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collected_at TEXT NOT NULL,
    item_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    metric_value REAL,
    FOREIGN KEY(item_id) REFERENCES items(item_id)
);

CREATE INDEX IF NOT EXISTS idx_price_item_date
    ON price_snapshots(item_id, collected_at);

CREATE INDEX IF NOT EXISTS idx_attention_item_platform_date
    ON attention_snapshots(item_id, platform, metric_name, collected_at);
"""


@dataclass(frozen=True)
class Item:
    item_id: str
    category: str
    name: str
    tier: str | None = None
    trend_query_culture: str | None = None
    trend_query_finance: str | None = None
    youtube_query: str | None = None
    reddit_subreddit: str | None = None
    price_source_url_or_id: str | None = None
    active: int = 1


def get_connection(db_path: Path | str = DB_PATH) -> sqlite3.Connection:
    """Ouvre une connexion SQLite avec row_factory et clés étrangères activées."""
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db(db_path: Path | str = DB_PATH) -> None:
    """Initialise le schéma SQLite (idempotent)."""
    with get_connection(db_path) as conn:
        conn.executescript(SCHEMA_SQL)
    logger.info("Base SQLite initialisée : %s", db_path)


def sync_items_from_csv(
    csv_path: Path | str = ITEMS_CSV_PATH,
    db_path: Path | str = DB_PATH,
) -> int:
    """Synchronise config/items.csv vers la table items sans perdre l'historique.

    Les items existants sont mis à jour (métadonnées/requêtes/statut actif) via UPSERT ;
    aucun item n'est supprimé pour préserver l'intégrité des snapshots historiques.
    """
    csv_file = Path(csv_path)
    if not csv_file.exists():
        raise FileNotFoundError(f"Fichier référentiel introuvable : {csv_file}")

    rows_to_upsert: list[tuple] = []
    with csv_file.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"item_id", "category", "name"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(
                f"Colonnes obligatoires manquantes dans {csv_file}. Attendu au moins : {sorted(required)}"
            )

        for idx, row in enumerate(reader, start=2):
            item_id = (row.get("item_id") or "").strip()
            if not item_id or item_id.startswith("#"):
                continue
            category = (row.get("category") or "").strip()
            name = (row.get("name") or "").strip()
            if not category or not name:
                logger.warning("Ligne %d ignorée (category ou name vide) : %s", idx, item_id)
                continue

            active_raw = (row.get("active") or "1").strip()
            active = 1 if active_raw in {"1", "true", "True", "yes", "oui"} else 0

            rows_to_upsert.append(
                (
                    item_id,
                    category,
                    name,
                    (row.get("tier") or "").strip() or None,
                    (row.get("trend_query_culture") or "").strip() or None,
                    (row.get("trend_query_finance") or "").strip() or None,
                    (row.get("youtube_query") or "").strip() or None,
                    (row.get("reddit_subreddit") or "").strip() or None,
                    (row.get("price_source_url_or_id") or "").strip() or None,
                    active,
                )
            )

    upsert_sql = """
    INSERT INTO items (
        item_id, category, name, tier,
        trend_query_culture, trend_query_finance,
        youtube_query, reddit_subreddit, price_source_url_or_id, active
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(item_id) DO UPDATE SET
        category = excluded.category,
        name = excluded.name,
        tier = excluded.tier,
        trend_query_culture = excluded.trend_query_culture,
        trend_query_finance = excluded.trend_query_finance,
        youtube_query = excluded.youtube_query,
        reddit_subreddit = excluded.reddit_subreddit,
        price_source_url_or_id = excluded.price_source_url_or_id,
        active = excluded.active;
    """
    with get_connection(db_path) as conn:
        conn.executemany(upsert_sql, rows_to_upsert)

    logger.info("Synchronisation items.csv terminée : %d références traitées.", len(rows_to_upsert))
    return len(rows_to_upsert)


def get_active_items(
    db_path: Path | str = DB_PATH,
    categories: Sequence[str] | None = None,
) -> list[Item]:
    """Retourne les références actives (filtrables par catégorie)."""
    query = "SELECT * FROM items WHERE active = 1"
    params: list[str] = []
    if categories:
        placeholders = ",".join("?" for _ in categories)
        query += f" AND category IN ({placeholders})"
        params.extend(categories)
    query += " ORDER BY category, item_id"

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()

    return [
        Item(
            item_id=r["item_id"],
            category=r["category"],
            name=r["name"],
            tier=r["tier"],
            trend_query_culture=r["trend_query_culture"],
            trend_query_finance=r["trend_query_finance"],
            youtube_query=r["youtube_query"],
            reddit_subreddit=r["reddit_subreddit"],
            price_source_url_or_id=r["price_source_url_or_id"],
            active=r["active"],
        )
        for r in rows
    ]


def insert_price_snapshot(
    *,
    item_id: str,
    source: str,
    price_type: str,
    price_value: float | None,
    currency: str = "EUR",
    active_listings_count: int | None = None,
    sold_30d_count: int | None = None,
    collected_at: str | None = None,
    db_path: Path | str = DB_PATH,
) -> int:
    """Insère un relevé de prix en mode append-only."""
    ts = collected_at or today_iso()
    sql = """
    INSERT INTO price_snapshots (
        collected_at, item_id, source, currency, price_type,
        price_value, active_listings_count, sold_30d_count
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """
    with get_connection(db_path) as conn:
        cur = conn.execute(
            sql,
            (
                ts,
                item_id,
                source,
                currency,
                price_type,
                price_value,
                active_listings_count,
                sold_30d_count,
            ),
        )
        return int(cur.lastrowid)


def price_snapshot_exists(
    *,
    collected_at: str,
    item_id: str,
    source: str,
    price_type: str,
    db_path: Path | str = DB_PATH,
) -> bool:
    """Vérifie si un relevé manuel identique a déjà été importé pour éviter les doublons CSV."""
    sql = """
    SELECT 1 FROM price_snapshots
    WHERE collected_at = ? AND item_id = ? AND source = ? AND price_type = ?
    LIMIT 1
    """
    with get_connection(db_path) as conn:
        return conn.execute(sql, (collected_at, item_id, source, price_type)).fetchone() is not None


def insert_attention_snapshot(
    *,
    item_id: str,
    platform: str,
    metric_name: str,
    metric_value: float | None,
    collected_at: str | None = None,
    db_path: Path | str = DB_PATH,
) -> int:
    """Insère un relevé d'attention en mode append-only."""
    ts = collected_at or today_iso()
    sql = """
    INSERT INTO attention_snapshots (
        collected_at, item_id, platform, metric_name, metric_value
    ) VALUES (?, ?, ?, ?, ?)
    """
    with get_connection(db_path) as conn:
        cur = conn.execute(sql, (ts, item_id, platform, metric_name, metric_value))
        return int(cur.lastrowid)


def insert_attention_snapshots_bulk(
    rows: Iterable[tuple[str, str, str, str, float | None]],
    db_path: Path | str = DB_PATH,
) -> int:
    """Insertion groupée de relevés d'attention : (collected_at, item_id, platform, metric_name, metric_value)."""
    payload = list(rows)
    if not payload:
        return 0
    sql = """
    INSERT INTO attention_snapshots (
        collected_at, item_id, platform, metric_name, metric_value
    ) VALUES (?, ?, ?, ?, ?)
    """
    with get_connection(db_path) as conn:
        conn.executemany(sql, payload)
    return len(payload)
