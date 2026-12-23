"""Couche SQLite (mode append-only + déduplication presse) pour SuiviPoliti."""

from __future__ import annotations

import csv
import hashlib
import logging
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

from suivipoliti.src.config import DB_PATH, ENTITIES_CSV_PATH, today_iso

logger = logging.getLogger("suivipoliti.db")

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

-- 1. Référentiel des partis politiques et personnalités suivis
CREATE TABLE IF NOT EXISTS entities (
    entity_id TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    name TEXT NOT NULL,
    political_family TEXT,
    aliases TEXT,
    wikipedia_title TEXT,
    trends_query TEXT,
    youtube_query TEXT,
    gnews_query TEXT,
    active INTEGER DEFAULT 1
);

-- 2. Articles de presse collectés (dédupliqués par hash d'URL)
CREATE TABLE IF NOT EXISTS press_articles (
    url_hash TEXT PRIMARY KEY,
    url TEXT NOT NULL,
    source_id TEXT NOT NULL,
    source_name TEXT NOT NULL,
    title TEXT NOT NULL,
    published_at TEXT NOT NULL,
    collected_at TEXT NOT NULL
);

-- 3. Mentions d'entités par article de presse
CREATE TABLE IF NOT EXISTS press_mentions (
    url_hash TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    PRIMARY KEY (url_hash, entity_id),
    FOREIGN KEY(url_hash) REFERENCES press_articles(url_hash),
    FOREIGN KEY(entity_id) REFERENCES entities(entity_id)
);

-- 4. Historique de l'attention (press_rss, gnews, wikipedia, google_trends, youtube)
CREATE TABLE IF NOT EXISTS attention_snapshots (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    collected_at TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    platform TEXT NOT NULL,
    metric_name TEXT NOT NULL,
    metric_value REAL,
    FOREIGN KEY(entity_id) REFERENCES entities(entity_id)
);

CREATE INDEX IF NOT EXISTS idx_press_articles_pub
    ON press_articles(published_at, source_id);

CREATE INDEX IF NOT EXISTS idx_press_mentions_entity
    ON press_mentions(entity_id, url_hash);

CREATE INDEX IF NOT EXISTS idx_politi_attention_entity_platform_date
    ON attention_snapshots(entity_id, platform, metric_name, collected_at);
"""


@dataclass(frozen=True)
class Entity:
    entity_id: str
    category: str
    name: str
    political_family: str | None = None
    aliases: str | None = None
    wikipedia_title: str | None = None
    trends_query: str | None = None
    youtube_query: str | None = None
    gnews_query: str | None = None
    active: int = 1


def url_to_hash(url: str) -> str:
    return hashlib.sha256(url.strip().encode("utf-8")).hexdigest()[:24]


def get_connection(db_path: Path | str = DB_PATH) -> sqlite3.Connection:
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
    logger.info("Base SQLite SuiviPoliti initialisée : %s", db_path)


def sync_entities_from_csv(
    csv_path: Path | str = ENTITIES_CSV_PATH,
    db_path: Path | str = DB_PATH,
) -> int:
    """Synchronise suivipoliti/config/entities.csv vers la table entities."""
    csv_file = Path(csv_path)
    if not csv_file.exists():
        raise FileNotFoundError(f"Fichier référentiel introuvable : {csv_file}")

    rows_to_upsert: list[tuple] = []
    with csv_file.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        required = {"entity_id", "category", "name"}
        if not reader.fieldnames or not required.issubset(set(reader.fieldnames)):
            raise ValueError(
                f"Colonnes obligatoires manquantes dans {csv_file}. Attendu au moins : {sorted(required)}"
            )

        for idx, row in enumerate(reader, start=2):
            entity_id = (row.get("entity_id") or "").strip()
            if not entity_id or entity_id.startswith("#"):
                continue
            category = (row.get("category") or "").strip()
            name = (row.get("name") or "").strip()
            if not category or not name:
                logger.warning("Ligne %d ignorée (category ou name vide) : %s", idx, entity_id)
                continue

            active_raw = (row.get("active") or "1").strip()
            active = 1 if active_raw in {"1", "true", "True", "yes", "oui"} else 0

            rows_to_upsert.append(
                (
                    entity_id,
                    category,
                    name,
                    (row.get("political_family") or "").strip() or None,
                    (row.get("aliases") or "").strip() or None,
                    (row.get("wikipedia_title") or "").strip() or None,
                    (row.get("trends_query") or "").strip() or None,
                    (row.get("youtube_query") or "").strip() or None,
                    (row.get("gnews_query") or "").strip() or None,
                    active,
                )
            )

    upsert_sql = """
    INSERT INTO entities (
        entity_id, category, name, political_family, aliases,
        wikipedia_title, trends_query, youtube_query, gnews_query, active
    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    ON CONFLICT(entity_id) DO UPDATE SET
        category = excluded.category,
        name = excluded.name,
        political_family = excluded.political_family,
        aliases = excluded.aliases,
        wikipedia_title = excluded.wikipedia_title,
        trends_query = excluded.trends_query,
        youtube_query = excluded.youtube_query,
        gnews_query = excluded.gnews_query,
        active = excluded.active;
    """
    with get_connection(db_path) as conn:
        conn.executemany(upsert_sql, rows_to_upsert)

    logger.info("Synchronisation entities.csv terminée : %d entités traitées.", len(rows_to_upsert))
    return len(rows_to_upsert)


def get_active_entities(
    db_path: Path | str = DB_PATH,
    categories: Sequence[str] | None = None,
) -> list[Entity]:
    """Retourne les entités actives (filtrables par catégorie : parti, candidat)."""
    query = "SELECT * FROM entities WHERE active = 1"
    params: list[str] = []
    if categories:
        placeholders = ",".join("?" for _ in categories)
        query += f" AND category IN ({placeholders})"
        params.extend(categories)
    query += " ORDER BY category, entity_id"

    with get_connection(db_path) as conn:
        rows = conn.execute(query, params).fetchall()

    return [
        Entity(
            entity_id=r["entity_id"],
            category=r["category"],
            name=r["name"],
            political_family=r["political_family"],
            aliases=r["aliases"],
            wikipedia_title=r["wikipedia_title"],
            trends_query=r["trends_query"],
            youtube_query=r["youtube_query"],
            gnews_query=r["gnews_query"],
            active=r["active"],
        )
        for r in rows
    ]


def insert_press_articles_and_mentions(
    articles: Iterable[tuple[str, str, str, str, str, str, str]],
    mentions: Iterable[tuple[str, str]],
    db_path: Path | str = DB_PATH,
) -> tuple[int, int]:
    """Insère les articles RSS et leurs mentions (INSERT OR IGNORE pour dédupliquer)."""
    article_list = list(articles)
    mention_list = list(mentions)
    if not article_list and not mention_list:
        return 0, 0

    with get_connection(db_path) as conn:
        before_a = conn.total_changes
        if article_list:
            conn.executemany(
                """
                INSERT OR IGNORE INTO press_articles (
                    url_hash, url, source_id, source_name, title, published_at, collected_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                article_list,
            )
        inserted_articles = conn.total_changes - before_a

        before_m = conn.total_changes
        if mention_list:
            conn.executemany(
                "INSERT OR IGNORE INTO press_mentions (url_hash, entity_id) VALUES (?, ?)",
                mention_list,
            )
        inserted_mentions = conn.total_changes - before_m

    return inserted_articles, inserted_mentions


def get_press_counts_since(
    since_iso: str,
    db_path: Path | str = DB_PATH,
) -> dict[str, tuple[int, int]]:
    """Retourne {entity_id: (mentions_count, distinct_sources_count)} depuis since_iso."""
    sql = """
    SELECT m.entity_id,
           COUNT(DISTINCT m.url_hash) AS mentions_count,
           COUNT(DISTINCT a.source_id) AS sources_count
    FROM press_mentions m
    INNER JOIN press_articles a ON a.url_hash = m.url_hash
    WHERE a.published_at >= ?
    GROUP BY m.entity_id
    """
    with get_connection(db_path) as conn:
        rows = conn.execute(sql, (since_iso,)).fetchall()
    return {
        str(r["entity_id"]): (int(r["mentions_count"]), int(r["sources_count"]))
        for r in rows
    }


def attention_snapshot_exists(
    *,
    collected_at: str,
    entity_id: str,
    platform: str,
    metric_name: str | None = None,
    db_path: Path | str = DB_PATH,
) -> bool:
    if metric_name is not None:
        sql = """
        SELECT 1 FROM attention_snapshots
        WHERE collected_at = ? AND entity_id = ? AND platform = ? AND metric_name = ?
        LIMIT 1
        """
        params = (collected_at, entity_id, platform, metric_name)
    else:
        sql = """
        SELECT 1 FROM attention_snapshots
        WHERE collected_at = ? AND entity_id = ? AND platform = ?
        LIMIT 1
        """
        params = (collected_at, entity_id, platform)
    with get_connection(db_path) as conn:
        return conn.execute(sql, params).fetchone() is not None


def get_existing_metric_dates(
    *,
    entity_id: str,
    platform: str,
    metric_name: str,
    db_path: Path | str = DB_PATH,
) -> set[str]:
    """Retourne l'ensemble des dates déjà enregistrées pour une métrique donnée."""
    sql = """
    SELECT DISTINCT collected_at
    FROM attention_snapshots
    WHERE entity_id = ? AND platform = ? AND metric_name = ?
    """
    with get_connection(db_path) as conn:
        rows = conn.execute(sql, (entity_id, platform, metric_name)).fetchall()
    return {str(r["collected_at"]) for r in rows}


def insert_attention_snapshots_bulk(
    rows: Iterable[tuple[str, str, str, str, float | None]],
    db_path: Path | str = DB_PATH,
) -> int:
    """Insertion groupée : (collected_at, entity_id, platform, metric_name, metric_value)."""
    payload = list(rows)
    if not payload:
        return 0
    sql = """
    INSERT INTO attention_snapshots (
        collected_at, entity_id, platform, metric_name, metric_value
    ) VALUES (?, ?, ?, ?, ?)
    """
    with get_connection(db_path) as conn:
        conn.executemany(sql, payload)
    return len(payload)


def today_or(collected_at: str | None) -> str:
    return collected_at or today_iso()
